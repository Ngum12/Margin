"""Question papers (D-077): settings, preview, issuing, printing, figures and typed codes.

A paper is built from the exam's questions (the mark scheme's questions, with their layout
fields). It can be previewed at any time; a preview carries no code and a watermark, so it can
never be scanned in by mistake. Issuing an exam that is ready creates the codes:

- photocopy master (default): one code per page, shared by every copy, plus one continuation
  sheet. Students write their candidate number on every page; ``services.candidates`` reads it.
  Each student also gets a private, never-printed "copy" sheet per page so the existing
  missing-page, duplicate and readiness checks apply unchanged.
- named papers: one code per student per page, printed with the student's name and number.

Answer boxes are recorded per page for box-by-box reading.
"""

import hashlib
import io
import uuid
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    AnswerSheet,
    Exam,
    ExamStatus,
    Page,
    PaperBox,
    School,
    Student,
    User,
)
from app.errors import ConflictError, NotFoundError, ValidationFailedError
from app.marks import from_half_marks
from app.papers.layout import (
    PageIdentity,
    PaperInfo,
    PaperPlan,
    QuestionLayout,
    plan_paper,
    render,
)
from app.schemas.paper import PaperOut, PaperSettings
from app.services import audit
from app.services.access import get_visible_exam
from app.sheets.candidate import format_number
from app.sheets.tokens import new_token, parse_payload
from app.subjects.registry import get_registry

PAPER_LAYOUTS = ("paper", "master")
MAX_FIGURE_BYTES = 10 * 1024 * 1024
MAX_FIGURE_PX = 2400


def settings_of(exam: Exam) -> PaperSettings:
    stored = {k: v for k, v in (exam.paper or {}).items() if k in PaperSettings.model_fields}
    return PaperSettings.model_validate(stored)


def _issued(exam: Exam) -> dict[str, object]:
    issued = (exam.paper or {}).get("issued")
    return issued if isinstance(issued, dict) else {}


def _language(actor: User) -> str:
    return "fr" if actor.preferred_language.value == "fr" else "en"


def _info(db: Session, exam: Exam, language: str) -> PaperInfo:
    settings = settings_of(exam)
    school = db.get(School, exam.school_class.school_id)
    subject = get_registry().get(school.curriculum if school else "", exam.subject_code)
    subject_name = ""
    if subject is not None:
        subject_name = getattr(subject.names, language, "") or subject.names.en
    return PaperInfo(
        title=exam.title,
        subtitle=" · ".join(p for p in (exam.school_class.name, subject_name) if p),
        heading=settings.heading,
        instructions=settings.instructions,
        duration_minutes=settings.duration_minutes,
        exam_date=exam.exam_date.isoformat() if exam.exam_date else "",
        show_marks=settings.show_marks,
        language=language,
    )


def _questions(exam: Exam, app_settings: Settings) -> list[QuestionLayout]:
    return [
        QuestionLayout(
            id=q.id,
            label=q.label,
            prompt=q.prompt_text,
            marks=int(from_half_marks(q.max_half_marks)),
            section=q.section,
            answer_space=q.answer_space,
            answer_lines=q.answer_lines,
            figure=app_settings.data_dir / q.figure_path if q.figure_path else None,
        )
        for q in exam.questions
    ]


def plan_for(
    db: Session, exam: Exam, app_settings: Settings, language: str
) -> tuple[PaperInfo, PaperPlan]:
    info = _info(db, exam, language)
    return info, plan_paper(info, _questions(exam, app_settings))


def describe(db: Session, actor: User, exam_id: int, app_settings: Settings) -> PaperOut:
    exam = get_visible_exam(db, actor, exam_id)
    _, plan = plan_for(db, exam, app_settings, _language(actor))
    issued = _issued(exam)
    mode = issued.get("mode")
    return PaperOut(
        settings=settings_of(exam),
        pages=plan.page_count,
        issued=bool(issued),
        issued_mode=mode if mode in ("master", "named") else None,
        editable=exam.status != ExamStatus.COMPLETED,
        boxes=len(plan.boxes),
    )


def update_settings(
    db: Session, actor: User, exam_id: int, settings: PaperSettings
) -> PaperSettings:
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status == ExamStatus.COMPLETED:
        raise ConflictError("The exam is completed", code="paper.locked")
    before = settings_of(exam)
    if _issued(exam) and settings.mode != _issued(exam).get("mode") and _received(db, exam):
        raise ConflictError("Pages were already scanned", code="paper.mode_locked")
    exam.paper = {**(exam.paper or {}), **settings.model_dump()}
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="paper_settings",
        old_value=before.model_dump(),
        new_value=settings.model_dump(),
    )
    return settings


def preview_pdf(db: Session, actor: User, exam_id: int, app_settings: Settings) -> bytes:
    """Every page of the paper with a watermark and no code (any status)."""
    exam = get_visible_exam(db, actor, exam_id)
    info, plan = plan_for(db, exam, app_settings, _language(actor))
    pages = [PageIdentity(n, None) for n in range(1, plan.page_count + 1)]
    return render(plan, info, [*pages, PageIdentity(0, None)])


def preview_images(
    db: Session, actor: User, exam_id: int, app_settings: Settings
) -> tuple[Path, list[str]]:
    """Render the preview PDF in the isolated render worker; returns the folder and the page
    image names. The folder is keyed by the PDF's hash, so an unchanged paper is not redrawn."""
    from app.pdf.runner import render_pdf

    content = preview_pdf(db, actor, exam_id, app_settings)
    digest = hashlib.sha256(content).hexdigest()[:24]
    folder = app_settings.data_dir / "paper-previews" / str(exam_id) / digest
    index = folder / "pages.txt"
    if index.is_file():
        return folder / "pages", index.read_text(encoding="utf-8").split()
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "preview.pdf"
    source.write_bytes(content)
    result = render_pdf(source, folder / "pages", app_settings)
    names = [page.image for page in result.pages]
    index.write_text("\n".join(names), encoding="utf-8")
    return folder / "pages", names


def _received(db: Session, exam: Exam) -> bool:
    return (
        db.scalar(
            select(Page.id)
            .join(AnswerSheet, Page.answer_sheet_id == AnswerSheet.id)
            .where(AnswerSheet.exam_id == exam.id, AnswerSheet.layout.in_(PAPER_LAYOUTS))
            .limit(1)
        )
        is not None
    )


def issue(db: Session, actor: User, exam_id: int, app_settings: Settings) -> PaperOut:
    """Create (or refresh) the paper's codes and answer boxes. Safe to repeat: existing codes
    are kept, so a reprint is identical to the first print."""
    from app.services.roster import exam_students

    exam = get_visible_exam(db, actor, exam_id)
    if exam.status == ExamStatus.DRAFT:
        raise ConflictError("Mark the exam as ready first", code="exam.sheets_need_ready")
    if exam.status == ExamStatus.COMPLETED:
        raise ConflictError("The exam is completed", code="paper.locked")
    if not exam.questions:
        raise ConflictError("Add questions first", code="paper.no_questions")
    settings = settings_of(exam)
    _, plan = plan_for(db, exam, app_settings, _language(actor))
    pages = plan.page_count
    existing = list(
        db.scalars(
            select(AnswerSheet).where(
                AnswerSheet.exam_id == exam.id, AnswerSheet.layout.in_(PAPER_LAYOUTS)
            )
        )
    )
    received = _received(db, exam)
    issued_pages = _issued(exam).get("pages")
    if received and isinstance(issued_pages, int) and issued_pages != pages:
        raise ConflictError("Cannot change the paper after scanning", code="paper.pages_locked")

    masters = {s.page_number: s for s in existing if s.layout == "master" and not s.spare}
    for number in range(1, pages + 1):
        sheet = masters.get(number)
        if sheet is None:
            sheet = AnswerSheet(
                exam_id=exam.id, page_number=number, token=new_token(), layout="master"
            )
            db.add(sheet)
        sheet.active = True
    for number, sheet in masters.items():
        if number > pages:
            sheet.active = False
    if not any(s.layout == "master" and s.spare for s in existing):
        db.add(
            AnswerSheet(
                exam_id=exam.id, page_number=0, token=new_token(), layout="master", spare=True
            )
        )
    copies = {
        (s.student_id, s.page_number): s
        for s in existing
        if s.layout == "paper" and s.student_id is not None
    }
    students = exam_students(db, exam, refresh=True)
    for student in students:
        for number in range(1, pages + 1):
            sheet = copies.get((student.id, number))
            if sheet is None:
                sheet = AnswerSheet(
                    exam_id=exam.id,
                    student_id=student.id,
                    page_number=number,
                    token=new_token(),
                    layout="paper",
                )
                db.add(sheet)
            sheet.active = True
    # Blank answer sheets printed before for this exam would expect pages that never come:
    # retire those nobody has scanned yet.
    for sheet in db.scalars(
        select(AnswerSheet).where(
            AnswerSheet.exam_id == exam.id,
            AnswerSheet.layout.in_(("answer", "labels")),
            AnswerSheet.active.is_(True),
            AnswerSheet.spare.is_(False),
        )
    ):
        if db.scalar(select(Page.id).where(Page.answer_sheet_id == sheet.id).limit(1)) is None:
            sheet.active = False

    db.execute(delete(PaperBox).where(PaperBox.exam_id == exam.id))
    for box in plan.boxes:
        db.add(
            PaperBox(
                exam_id=exam.id,
                question_id=box.question_id,
                page_number=box.page_number,
                kind=box.kind,
                x_mm=box.x_mm,
                y_mm=box.y_mm,
                width_mm=box.width_mm,
                height_mm=box.height_mm,
            )
        )
    exam.paper = {
        **(exam.paper or {}),
        "issued": {
            "mode": settings.mode,
            "pages": pages,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        },
    }
    db.flush()
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="issue_paper",
        new_value={"mode": settings.mode, "pages": pages, "students": len(students)},
    )
    return describe(db, actor, exam.id, app_settings)


def issued_pdf(db: Session, actor: User, exam_id: int, app_settings: Settings) -> bytes:
    """The paper to print: the photocopy master, or one named copy per student in register
    order; either way followed by continuation sheets."""
    from app.services.roster import exam_students

    exam = get_visible_exam(db, actor, exam_id)
    issued = _issued(exam)
    if not issued:
        raise ConflictError("Issue the paper first", code="paper.not_issued")
    info, plan = plan_for(db, exam, app_settings, _language(actor))
    if plan.page_count != issued.get("pages"):
        raise ConflictError("Issue the paper again", code="paper.changed")
    sheets = list(
        db.scalars(
            select(AnswerSheet).where(
                AnswerSheet.exam_id == exam.id,
                AnswerSheet.layout.in_(PAPER_LAYOUTS),
                AnswerSheet.active.is_(True),
            )
        )
    )
    masters = {s.page_number: s for s in sheets if s.layout == "master" and not s.spare}
    continuation = next(s for s in sheets if s.layout == "master" and s.spare)
    identities: list[PageIdentity] = []
    if issued.get("mode") == "named":
        copies = {(s.student_id, s.page_number): s for s in sheets if s.layout == "paper"}
        for student in exam_students(db, exam):
            for number in range(1, plan.page_count + 1):
                sheet = copies.get((student.id, number))
                if sheet is None:
                    raise ConflictError("Issue the paper again", code="paper.changed")
                identities.append(
                    PageIdentity(
                        number,
                        sheet.token,
                        name=student.display_name or student.code,
                        candidate=format_number(student.candidate_number),
                    )
                )
        spares = settings_of(exam).continuation_sheets
    else:
        identities = [PageIdentity(n, masters[n].token) for n in range(1, plan.page_count + 1)]
        spares = 1
    identities.extend(PageIdentity(0, continuation.token) for _ in range(spares))
    return render(plan, info, identities)


def student_sheet(db: Session, master: AnswerSheet, student: Student) -> AnswerSheet:
    """The private copy sheet that a master page becomes once we know whose it is. A
    continuation sheet becomes the student's next page after the paper's own pages."""
    if master.spare:
        highest = max(
            db.scalars(
                select(AnswerSheet.page_number).where(
                    AnswerSheet.exam_id == master.exam_id,
                    AnswerSheet.student_id == student.id,
                    AnswerSheet.layout == "paper",
                )
            ),
            default=0,
        )
        number = highest + 1
    else:
        number = master.page_number
        found = db.scalar(
            select(AnswerSheet).where(
                AnswerSheet.exam_id == master.exam_id,
                AnswerSheet.student_id == student.id,
                AnswerSheet.layout == "paper",
                AnswerSheet.page_number == number,
            )
        )
        if found is not None:
            found.active = True
            return found
    sheet = AnswerSheet(
        exam_id=master.exam_id,
        student_id=student.id,
        page_number=number,
        token=new_token(),
        layout="paper",
    )
    db.add(sheet)
    db.flush()
    return sheet


def master_for(db: Session, copy: AnswerSheet) -> AnswerSheet | None:
    """For a never-printed copy sheet of a photocopy master: the master it came from, so a page
    returned to the tray can go to another student. None for printed (named) sheets."""
    if copy.layout != "paper":
        return None
    exam = db.get_one(Exam, copy.exam_id)
    issued = _issued(exam)
    if issued.get("mode") != "master":
        return None
    pages = issued.get("pages")
    continuation = not isinstance(pages, int) or copy.page_number > pages
    return db.scalar(
        select(AnswerSheet).where(
            AnswerSheet.exam_id == exam.id,
            AnswerSheet.layout == "master",
            AnswerSheet.spare.is_(continuation),
            *(() if continuation else (AnswerSheet.page_number == copy.page_number,)),
        )
    )


# --- figures ----------------------------------------------------------------------------------


def save_figure(db: Session, actor: User, exam_id: int, body: bytes, app_settings: Settings) -> str:
    """Store an uploaded picture (PNG/JPEG) for a question; returns its file name. Re-encoded,
    so nothing from the original file but its pixels is kept."""
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status != ExamStatus.DRAFT:
        raise ConflictError("Edit the draft first", code="exam.not_draft")
    if not body or len(body) > MAX_FIGURE_BYTES:
        raise ValidationFailedError("Picture too large or empty", code="paper.figure_invalid")
    try:
        with Image.open(io.BytesIO(body)) as source:
            if source.format not in {"PNG", "JPEG"}:
                raise ValidationFailedError("Use PNG or JPEG", code="paper.figure_invalid")
            if source.width * source.height > 40_000_000:
                raise ValidationFailedError("Picture too large", code="paper.figure_invalid")
            picture = source.convert("RGB")
    except (UnidentifiedImageError, OSError):
        raise ValidationFailedError("Not a picture", code="paper.figure_invalid") from None
    picture.thumbnail((MAX_FIGURE_PX, MAX_FIGURE_PX))
    name = f"{uuid.uuid4().hex}.png"
    target = app_settings.data_dir / "figures" / str(exam.id) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    picture.save(target, "PNG")
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="add_figure",
        new_value={"figure": name},
    )
    return name


def figure_file(db: Session, actor: User, exam_id: int, name: str, app_settings: Settings) -> Path:
    exam = get_visible_exam(db, actor, exam_id)
    if (
        len(name) != 36
        or not name.endswith(".png")
        or not all(c in "0123456789abcdef" for c in name[:32])
    ):
        raise NotFoundError("Figure")
    path = app_settings.data_dir / "figures" / str(exam.id) / name
    if not path.is_file():
        raise NotFoundError("Figure")
    return path


# --- typed codes ------------------------------------------------------------------------------


def lookup_code(db: Session, actor: User, code: str) -> AnswerSheet:
    """Find a sheet from the code printed under its QR (when both QR codes failed). Accepts the
    whole printed code or just its middle part; only sheets the teacher can see are found."""
    text = code.strip().upper().replace(" ", "")
    parsed = parse_payload(text)
    token = parsed.token
    if token is None and len(text) == 16:
        token = text
    sheet = db.scalar(select(AnswerSheet).where(AnswerSheet.token == token)) if token else None
    if sheet is None:
        raise NotFoundError("Sheet")
    get_visible_exam(db, actor, sheet.exam_id)
    return sheet
