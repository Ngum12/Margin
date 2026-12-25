"""Seed a separate local Chemistry practice installation. Never modify a school database."""

import csv
from itertools import groupby
from pathlib import Path

import pypdfium2 as pdfium
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cli import migrate
from app.config import Settings, get_settings
from app.db.models import Exam, PaperBox, Role, School, User
from app.db.session import make_engine, make_sessionmaker
from app.schemas.accounts import UserCreateIn
from app.schemas.classes import ClassIn
from app.schemas.mark_scheme import MarkSchemeIn, PointIn, QuestionIn
from app.schemas.paper import PaperSettings
from app.services import classes, exams, papers, roster, students
from app.services import guide as guide_contract
from app.services.users import create_user_unchecked

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "practice"
IDS = "CDEFGH"
LABELS = ["1(a)", "1(b)", "1(c)", "2(a)", "2(b)", "3(a)", "3(b)", "3(c)"]


def guide() -> MarkSchemeIn:
    questions = []
    with (FILES / "Approved-guide.csv").open(encoding="utf-8-sig", newline="") as f:
        for i, (label, group) in enumerate(
            groupby(csv.DictReader(f), lambda r: r["question_label"])
        ):
            rows = list(group)
            questions.append(
                QuestionIn(
                    label=label,
                    prompt_text=rows[0]["question_prompt"],
                    max_marks=int(rows[0]["question_max_marks"]),
                    answer_space="drawing" if i == 5 else "working",
                    answer_lines=[4, 3, 5, 4, 8, 12, 5, 4][i],
                    points=[
                        PointIn(
                            marks=int(r["point_marks"]),
                            description=r["point_description"],
                            alternatives=[s for s in r["point_alternatives"].split("|") if s],
                        )
                        for r in rows
                    ],
                )
            )
    if [q.label for q in questions] != LABELS or sum(q.max_marks for q in questions) != 20:
        raise ValueError("Unexpected guide")
    return MarkSchemeIn(questions=questions)


def stack(db: Session, exam: Exam, teacher: User, settings: Settings, target: Path) -> None:
    pdf = papers.issued_pdf(db, teacher, exam.id, settings)
    names = [s.display_name for s in roster.exam_students(db, exam)]
    if names != ["Paper " + ident for ident in IDS]:
        raise ValueError("Unexpected practice roster")
    boxes = list(db.scalars(select(PaperBox).where(PaperBox.exam_id == exam.id)))
    indices = {q.id: LABELS.index(q.label) for q in exam.questions}
    if len(boxes) != 8 or {b.question_id for b in boxes} != set(indices):
        raise ValueError("Check practice layout before placing answers")
    out = Canvas(str(target), pagesize=A4)
    out.setTitle("Margin | Chemistry practice C to H")
    with pdfium.PdfDocument(pdf) as doc:
        count = max(b.page_number for b in boxes)
        if len(doc) != count * len(names):
            raise ValueError("Unexpected page count")
        for i in range(len(doc)):
            page = doc[i]
            bitmap = page.render(scale=2.6)
            out.drawInlineImage(bitmap.to_pil().convert("RGB"), 0, 0, *A4)
            bitmap.close()
            page.close()
            for box in boxes:
                if box.page_number == 1 + i % count:
                    path = FILES / "Answers" / f"{IDS[i // count]}{indices[box.question_id]}.jpg"
                    out.drawImage(
                        str(path),
                        (box.x_mm + 1) * mm,
                        A4[1] - (box.y_mm + box.height_mm - 1) * mm,
                        (box.width_mm - 2) * mm,
                        (box.height_mm - 2) * mm,
                        preserveAspectRatio=True,
                    )
            out.showPage()
    out.save()


def setup(password: str | None = None, approve: bool = False) -> None:
    """v10: the practice teacher approves the guide explicitly, by typing APPROVE after seeing
    its summary and digest (or by passing ``approve=True``). Running the setup never counts as
    approval on its own."""
    settings = get_settings()
    directory = ROOT / "practice-data"
    if directory.is_symlink() or settings.data_dir != directory or settings.database_url:
        raise SystemExit("Practice requires its own local data directory.")
    directory.mkdir(exist_ok=True)
    migrate()
    factory = make_sessionmaker(make_engine(settings))
    with factory() as db:
        if db.scalar(select(School.id)) is not None:
            print("Reusing practice data. Your sign-in has not changed.")
            return
        if password is None:
            from getpass import getpass

            password = getpass("Choose a new practice login password (8 to 128 characters): ")
            if not 8 <= len(password) <= 128 or password != getpass("Repeat login password: "):
                raise SystemExit("Check password length and spelling, then restart.")
        school = School(name="Margin practice", country="CM", curriculum="cm_gce_ol")
        db.add(school)
        db.flush()
        teacher = create_user_unchecked(
            db,
            None,
            school.id,
            UserCreateIn(
                username="teacher",
                display_name="Practice teacher",
                role=Role.ADMIN,
                password=password,
            ),
        )
        db.flush()
        klass = classes.create_class(
            db,
            teacher,
            ClassIn(name="Chemistry practice", academic_year="2026/2027", teacher_id=teacher.id),
        )
        db.flush()
        students.add_students(db, teacher, klass.id, ["Paper " + ident for ident in IDS])
        exam = exams.create_exam(
            db,
            teacher,
            class_id=klass.id,
            subject_code="chemistry",
            title="Chemistry | Six practice papers",
            exam_date=None,
        )
        db.flush()
        exams.replace_mark_scheme(db, teacher, exam.id, guide(), source="upload")
        db.flush()
        digest = guide_contract.stored_digest(db.get_one(Exam, exam.id))
        if not approve:
            count = sum(len(q.points) for q in guide().questions)
            print(f"Practice guide: {len(guide().questions)} questions, {count} points.")
            print(f"Guide digest: {digest}")
            answer = input("Type APPROVE to approve this exact guide as the practice teacher: ")
            if answer.strip() != "APPROVE":
                raise SystemExit("Guide not approved. Nothing was created; run setup again.")
        guide_contract.approve(db, teacher, exam.id, digest)
        papers.update_settings(
            db, teacher, exam.id, PaperSettings(mode="named", continuation_sheets=0)
        )
        db.flush()
        papers.issue(db, teacher, exam.id, settings)
        db.flush()
        stack(db, exam, teacher, settings, ROOT / "Practice-stack.pdf")
        db.commit()
        print("Created Practice-stack.pdf for this installation only.")


if __name__ == "__main__":
    setup()
