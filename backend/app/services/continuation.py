"""v10.1 (G-D02-1): a script is complete before it is confirmed.

Completeness rests on issued sheet identities, never on an empty queue, a name match alone
or a timeout:

* every issued face of the student is received (``answer_sheets.readiness``);
* no answer of the script says it continues elsewhere without a linked continuation sheet
  (an *open link*, from the structured ``continues`` field of the blind reads);
* no received face of the exam that could carry a continuation is still unresolved
  (an unidentified spare, or a face without a code from a batch holding this exam).

While evidence may be pending, the affected questions are held: never zero, never prepared
by the verified-point carry, never confirmed. A spare sheet is linked automatically only when
its code gives the exam, its name read matches exactly one student of the register, and that
student's own answer says it continues; anything else stays one scoped exception for the
exam's teacher. A face arriving after confirmation never edits the confirmed result: it
blocks output for that student until a teacher follows it up.
"""

from collections.abc import Iterable
from dataclasses import dataclass

import segno
import zxingcpp
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    AnswerSheet,
    AuditEvent,
    ErrorCategory,
    Exam,
    IntakePage,
    Job,
    JobStatus,
    JobType,
    MarkDecision,
    Page,
    PageState,
    PaperBox,
    ScanBatch,
    Script,
    ScriptStatus,
    Student,
    User,
)
from app.services import audit, guide, jobs
from app.sheets.cover_pdf import QR_QUIET_ZONE_MODULES
from app.sheets.tokens import parse_payload, payload_for

TRACE_KEY = "continued"
LINK_ACTION = "continuation_linked"
PENDING = "continuation_pending"  # an answer says it continues; no sheet linked yet
EVIDENCE = "evidence_pending"  # a received face of this exam is still unresolved

# Where an issued spare's code sits (answer_sheets.document): 28 mm square, quiet zone
# inside, top-left corner 170 mm from the left and 10 mm from the top of an A4 page.
_QR_X_MM, _QR_Y_MM, _QR_MM = 170.0, 10.0, 28.0
# The body read for a continuation: below the named header and the code, inside the page.
_BODY = (12.0, 44.0, 186.0, 239.0)  # answer-layout spare: x, y, width, height in mm
# A question-paper continuation page (app.papers.layout): between header and footer codes.
_PAPER_BODY = (12.0, 45.0, 186.0, 224.0)


def is_continuation_sheet(sheet: AnswerSheet) -> bool:
    """An unowned sheet that can continue any student's answer: an issued answer-layout
    spare, or a question paper's shared continuation master (page number 0)."""
    return sheet.student_id is None and (
        sheet.spare and (sheet.layout != "master" or sheet.page_number == 0)
    )


@dataclass(frozen=True)
class _Box:
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float


def linked(db: Session, script: Script) -> dict[int, list[Page]]:
    """Continuation pages placed in this script, by the question each continues."""
    out: dict[int, list[Page]] = {}
    for page in script.pages:
        if page.state != PageState.ASSIGNED or not page.answer_sheet_id:
            continue
        sheet = db.get(AnswerSheet, page.answer_sheet_id)
        if (
            sheet is None
            or not sheet.continues
            or not sheet.active
            or sheet.exam_id != script.exam_id
            or sheet.student_id != script.student_id
        ):
            continue
        for qid in sheet.continues or []:
            out.setdefault(int(qid), []).append(page)
    return out


def open_links(
    db: Session, exam: Exam, script: Script, rows: dict[tuple[int, int], MarkDecision]
) -> set[int]:
    have = linked(db, script)
    out = set()
    for q in exam.questions:
        if q.id in have:
            continue
        if any(
            (d := rows.get((script.id, p.id))) is not None
            and bool((d.verification or {}).get(TRACE_KEY))
            for p in q.points
        ):
            out.add(q.id)
    return out


def _exam_batches(db: Session, exam_id: int) -> set[int]:
    return set(
        db.scalars(select(IntakePage.batch_id).where(IntakePage.exam_id == exam_id).distinct())
    )


def unresolved_faces(db: Session, exam: Exam) -> int:
    """How many received faces could still carry part of an answer in this exam."""
    batches = _exam_batches(db, exam.id)
    faces: list[int] = []
    for item in db.scalars(
        select(IntakePage).where(
            IntakePage.page_id.is_(None),
            IntakePage.discarded.is_(False),
            IntakePage.disposition.is_(None),
        )
    ):
        sheet = db.get(AnswerSheet, item.answer_sheet_id) if item.answer_sheet_id else None
        if sheet is not None:
            if sheet.exam_id == exam.id and sheet.student_id is None:
                faces.append(item.id)  # an unidentified spare, continuation or master page
        elif item.exam_id == exam.id or (item.exam_id is None and item.batch_id in batches):
            faces.append(item.id)
    # A manually uploaded spare page still awaiting assignment.
    manual = db.scalars(
        select(Page.id)
        .join(AnswerSheet, Page.answer_sheet_id == AnswerSheet.id)
        .where(
            AnswerSheet.exam_id == exam.id,
            AnswerSheet.spare.is_(True),
            Page.state == PageState.UNASSIGNED,
        )
    )
    return len(faces) + len(list(manual))


def pending(
    db: Session, exam: Exam, script: Script, rows: dict[tuple[int, int], MarkDecision]
) -> dict[int, str]:
    """Questions whose evidence may not all be here, with the reason. Empty when complete."""
    out = dict.fromkeys(open_links(db, exam, script, rows), PENDING)
    if unresolved_faces(db, exam):
        have = linked(db, script)
        for q in exam.questions:
            if q.id in out or q.id in have:
                continue
            # Only an absent answer can be completed elsewhere; visible work is evidence.
            if any(
                (d := rows.get((script.id, p.id))) is not None
                and (
                    d.error_category == ErrorCategory.OMITTED
                    or (d.verification or {}).get("relation") == "absent"
                )
                for p in q.points
            ):
                out[q.id] = EVIDENCE
    return out


def _identity_only(event: AuditEvent) -> bool:
    return isinstance(event.new_value, dict) and event.new_value.get("identity_only") is True


def teacher_linked(db: Session, script: Script) -> bool:
    """v10.2: a teacher placed a continuation of this script (an identity decision). The
    script then always goes to the teacher (v10.1 rule); points may only be prepared."""
    return any(
        e.actor_id is not None and _identity_only(e)
        for e in db.scalars(
            select(AuditEvent).where(
                AuditEvent.entity_type == "script",
                AuditEvent.entity_id == script.id,
                AuditEvent.action == LINK_ACTION,
            )
        )
    )


def system_runs_only(db: Session, script: Script, *, identity_links: bool = False) -> bool:
    """True when every extra AI run of the script came from an automatic continuation link
    (never from a teacher, a model change or a guide change). v10.2: with ``identity_links``,
    a teacher's identity-only link (``link_by_teacher``) also counts; only the readiness check
    for preparing verified points uses it, and such a script is never confirmed automatically
    (``teacher_linked``)."""
    if not script.ai_run:
        return True
    events = list(
        db.scalars(
            select(AuditEvent).where(
                AuditEvent.entity_type == "script",
                AuditEvent.entity_id == script.id,
                AuditEvent.action.in_(
                    [
                        LINK_ACTION,
                        "add_page_and_remark",
                        "marker_changed",
                        "verification_changed",
                        "guide_revision_changed",
                        "rerun_ai",
                    ]
                ),
            )
        )
    )
    return (
        all(
            e.action == LINK_ACTION
            and (e.actor_id is None or (identity_links and _identity_only(e)))
            for e in events
        )
        and sum(e.action == LINK_ACTION for e in events) == script.ai_run
    )


def _next_page_number(db: Session, exam_id: int, student_id: int) -> int:
    numbers = db.scalars(
        select(AnswerSheet.page_number).where(
            AnswerSheet.exam_id == exam_id,
            AnswerSheet.student_id == student_id,
            AnswerSheet.active.is_(True),
        )
    )
    return max([0, *(int(n) for n in numbers)]) + 1


def place(
    db: Session,
    item: IntakePage,
    exam: Exam,
    student: Student,
    questions: Iterable[int],
    settings: Settings,
    actor: User | None,
) -> Script:
    """Place a spare face as a continuation of ``questions`` and re-read only those.

    Decisions of the other questions are carried into the new run unchanged (their crops
    are identical), so no reply is requested twice. The caller has checked identity."""
    from app.services import papers, scan_inbox, uploads

    sheet = db.get_one(AnswerSheet, item.answer_sheet_id)
    batch = db.get_one(ScanBatch, item.batch_id)
    qids = sorted(set(questions))
    if item.page_id:
        pass  # already in the script (placed by number and name); only the link is new
    elif sheet.layout == "master":
        # A question paper's shared continuation master becomes the student's next page.
        sheet = papers.student_sheet(db, sheet, student)
        item.answer_sheet_id = sheet.id
    else:
        sheet.student_id = student.id
        sheet.page_number = _next_page_number(db, exam.id, student.id)
    sheet.active = True
    sheet.continues = qids or None
    script = uploads._script_for(db, exam.id, student.id)
    old_run = script.ai_run
    marked = script.status in (ScriptStatus.AI_MARKED, ScriptStatus.IN_REVIEW)
    if marked:
        # Compare-and-set: a concurrent finaliser or teacher action wins and this one stops.
        changed = db.execute(
            update(Script)
            .where(
                Script.id == script.id,
                Script.status == script.status,
                Script.ai_run == old_run,
                Script.confirmed_at.is_(None),
            )
            .values(ai_run=old_run + 1, status=ScriptStatus.WAITING, ai_started_at=None)
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:  # type: ignore[attr-defined]
            raise ContinuationRaceError
        db.refresh(script)
        keep = {p.id for q in exam.questions if q.id not in qids for p in q.points}
        for d in list(
            db.scalars(
                select(MarkDecision).where(
                    MarkDecision.script_id == script.id, MarkDecision.ai_run == old_run
                )
            )
        ):
            # Reused only when made under the revision in force now (never a stale guide).
            if (
                d.mark_scheme_point_id in keep
                and d.model_name
                and d.final_half_marks is None
                and d.guide_revision_id is not None
                and d.guide_revision_id == guide.usable_revision_id(db, exam)
            ):
                db.add(
                    MarkDecision(
                        script_id=d.script_id,
                        mark_scheme_point_id=d.mark_scheme_point_id,
                        ai_run=script.ai_run,
                        verification=d.verification,
                        proposed_half_marks=d.proposed_half_marks,
                        evidence=d.evidence,
                        evidence_refs=d.evidence_refs,
                        confidence=d.confidence,
                        error_category=d.error_category,
                        model_name=d.model_name,
                        model_version=d.model_version,
                        prompt_version=d.prompt_version,
                        proposed_at=d.proposed_at,
                        guide_revision_id=d.guide_revision_id,
                        provenance=d.provenance,
                    )
                )
    if not item.page_id:
        scan_inbox.attach(db, batch, item, exam, student)
    audit.record(
        db,
        actor=actor,
        entity_type="script",
        entity_id=script.id,
        action=LINK_ACTION if marked else "continuation_placed",
        new_value={
            "intake_page_id": item.id,
            "questions": qids,
            "ai_run": script.ai_run,
            "page_number": sheet.page_number,
            **({"identity_only": True} if actor is not None else {}),
        },
    )
    if marked:
        jobs.enqueue(
            db,
            JobType.TRANSCRIBE_SCRIPT,
            {"script_id": script.id},
            f"transcribe:{script.id}",
            max_attempts=settings.job_max_attempts,
            requeue=True,
        )
    return script


def link_by_teacher(
    db: Session,
    item: IntakePage,
    exam: Exam,
    student: Student,
    settings: Settings,
    actor: User,
) -> bool:
    """v10.2: a teacher's assignment of a continuation sheet, linked like the automatic path.

    Only when the student's marked script has an open link (an answer says it continues), no
    read is running and no teacher has decided, reviewed or reopened anything in this run.
    Then only the continued questions are re-read, the others are carried under the revision
    in force, and the stack policy still applies. Returns False to leave the caller's general
    path (a full re-mark the teacher reviews) unchanged."""
    from app.services import uploads
    from app.services.decisions import current_decisions

    script = uploads._script_for(db, exam.id, student.id)
    if (
        script.status not in (ScriptStatus.AI_MARKED, ScriptStatus.IN_REVIEW)
        or script.reviewed_at
        or script.reopen_reason
        or script.manual_reason
        or script.confirmed_at
        or _busy(db, script)
    ):
        return False
    rows = current_decisions(db, [script.id])
    if any(d.decided_by_id is not None for d in rows.values()):
        return False  # a teacher has already decided in this run: never discard that work
    wanted = open_links(db, exam, script, rows)
    if not wanted:
        return False
    try:
        with db.begin_nested():
            place(db, item, exam, student, wanted, settings, actor)
    except ContinuationRaceError:
        from app.errors import ConflictError

        raise ConflictError("Wait for running work", code="script.locked") from None
    audit.record(
        db,
        actor=actor,
        entity_type="intake_page",
        entity_id=item.id,
        action="assign",
        new_value={"exam_id": exam.id, "student_id": student.id, "linked": sorted(wanted)},
    )
    return True


class ContinuationRaceError(Exception):
    """Another worker or a teacher changed the script first. Nothing was written."""


def _candidates(db: Session, exam: Exam, student_id: int) -> list[IntakePage]:
    return [
        item
        for item in db.scalars(
            select(IntakePage).where(
                IntakePage.exam_id == exam.id,
                IntakePage.page_id.is_(None),
                IntakePage.discarded.is_(False),
                IntakePage.suggested_student_id == student_id,
            )
        )
        if (sheet := db.get(AnswerSheet, item.answer_sheet_id or 0)) is not None
        and is_continuation_sheet(sheet)
        and sheet.exam_id == exam.id
    ]


def _unlinked(db: Session, exam: Exam, script: Script) -> list[IntakePage]:
    """Continuation pages already placed in the script (a checked candidate number and name
    agreed) whose question is not known yet."""
    boxes = set(db.scalars(select(PaperBox.page_number).where(PaperBox.exam_id == exam.id)))
    out = []
    for page in script.pages:
        sheet = db.get(AnswerSheet, page.answer_sheet_id) if page.answer_sheet_id else None
        if (
            page.state == PageState.ASSIGNED
            and sheet is not None
            and not sheet.continues
            and (sheet.spare or (sheet.layout == "paper" and sheet.page_number not in boxes))
        ):
            item = db.scalar(select(IntakePage).where(IntakePage.page_id == page.id))
            if item is not None:
                out.append(item)
    return out


def _busy(db: Session, script: Script) -> bool:
    return bool(
        db.scalar(
            select(Job.id)
            .where(
                Job.idempotency_key.in_([f"transcribe:{script.id}", f"mark:{script.id}"]),
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
            .limit(1)
        )
    )


def reconcile(
    db: Session,
    exam: Exam,
    script: Script,
    rows: dict[tuple[int, int], MarkDecision],
    settings: Settings,
) -> bool:
    """At the end of marking: link the one identified spare that this script's open link is
    waiting for. True when a link was made (the script is re-read; do not confirm)."""
    if (
        script.status != ScriptStatus.AI_MARKED
        or script.reviewed_at
        or script.reopen_reason
        or _busy(db, script)  # pages are locked while a read runs; revisit links it after
    ):
        return False
    wanted = open_links(db, exam, script, rows)
    if not wanted:
        return False
    found = _candidates(db, exam, script.student_id) + _unlinked(db, exam, script)
    if len(found) != 1:
        return False  # none yet, or two sheets suggested for one student: the teacher's call
    try:
        with db.begin_nested():
            place(db, found[0], exam, script.student, wanted, settings, None)
    except ContinuationRaceError:
        return False
    return True


def identified(db: Session, item: IntakePage, settings: Settings) -> None:
    """After a spare's name read: link it now if its student is already waiting for it,
    or record a late continuation when that student's script is already confirmed."""
    if item.suggested_student_id is None or item.exam_id is None or item.page_id:
        return
    sheet = db.get(AnswerSheet, item.answer_sheet_id) if item.answer_sheet_id else None
    if sheet is None or not is_continuation_sheet(sheet):
        return
    exam = db.get(Exam, item.exam_id)
    script = db.scalar(
        select(Script).where(
            Script.exam_id == item.exam_id, Script.student_id == item.suggested_student_id
        )
    )
    if exam is None or script is None:
        return  # marking will look for it when the script is read (reconcile)
    if script.status == ScriptStatus.CONFIRMED:
        audit.record(
            db,
            actor=None,
            entity_type="script",
            entity_id=script.id,
            action="late_continuation",
            new_value={"intake_page_id": item.id},
        )
        return
    if script.status != ScriptStatus.AI_MARKED or _busy(db, script):
        return
    from app.services.decisions import current_decisions

    rows = current_decisions(db, [script.id])
    if reconcile(db, exam, script, rows, settings):
        return


def crops(db: Session, script: Script, question_id: int, settings: Settings) -> list[bytes] | None:
    """Body crops of the continuation pages linked to one question, in page order.
    None when a linked page cannot be registered safely (the question is not read)."""
    from app.services.vision import _jpeg, crop_box

    out = []
    for page in sorted(linked(db, script).get(question_id, []), key=lambda p: p.position or 0):
        sheet = db.get_one(AnswerSheet, page.answer_sheet_id)
        with Image.open(settings.data_dir / page.image_path) as raw:
            image = raw.convert("RGB").rotate(-page.effective_rotation, expand=True)
        if sheet.layout == "paper":
            from app.services.box_reading import _mapping

            printed = {
                s.token
                for s in db.scalars(
                    select(AnswerSheet).where(
                        AnswerSheet.exam_id == sheet.exam_id,
                        AnswerSheet.layout == "master",
                        AnswerSheet.spare.is_(True),
                    )
                )
            }
            mapping = _mapping(image, printed)
            body = _PAPER_BODY
        else:
            mapping = spare_mapping(image, sheet.token)
            body = _BODY
        if mapping is None:
            return None
        crop = crop_box(image, mapping, _Box(*body))  # type: ignore[arg-type]
        if crop is None or zxingcpp.read_barcodes(crop):
            return None
        out.append(_jpeg(crop, settings.reader_max_image_px))
    return out


def spare_mapping(image: Image.Image, token: str) -> tuple[complex, complex] | None:
    """(a, b) with pixel = a * mm + b, from the spare's single code; None if untrustworthy."""
    found = [
        c
        for c in zxingcpp.read_barcodes(
            image, formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
        )
        if parse_payload(c.text).token == token
    ]
    if len(found) != 1:
        return None
    n = segno.make(payload_for(token), error="h", micro=False, boost_error=False).symbol_size(
        border=0
    )[0]
    cell = _QR_MM / (n + 2 * QR_QUIET_ZONE_MODULES)
    side = n * cell
    x0 = _QR_X_MM + QR_QUIET_ZONE_MODULES * cell
    y0 = _QR_Y_MM + QR_QUIET_ZONE_MODULES * cell
    p = found[0].position
    tl = complex(p.top_left.x, p.top_left.y)
    tr = complex(p.top_right.x, p.top_right.y)
    bl = complex(p.bottom_left.x, p.bottom_left.y)
    a = ((tr - tl) / side + (bl - tl) / (side * 1j)) / 2
    b = tl - a * complex(x0, y0)
    expected = image.width / 210
    if not (0.9 * expected <= abs(a) <= 1.1 * expected) or abs(a.imag) > 0.1 * abs(a):
        return None
    return a, b


def held_for_evidence(db: Session, script: Script) -> bool:
    """The latest automatic decision on this run was a hold for pending evidence only."""
    event = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == "script",
            AuditEvent.entity_id == script.id,
            AuditEvent.action == "stack_pending_evidence",
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ).first()
    return bool(
        event is not None
        and isinstance(event.new_value, dict)
        and event.new_value.get("ai_run") == script.ai_run
    )


def revisit(db: Session, settings: Settings) -> int:
    """Periodic, idempotent: link continuations that marked scripts are waiting for, and
    re-decide scripts held only for pending evidence once that evidence is complete.
    Returns the number of scripts changed. Never runs inside a script's own read."""
    from app.services import stacks
    from app.services.decisions import current_decisions

    changed = 0
    for script in list(
        db.scalars(
            select(Script)
            .join(Exam)
            .where(
                Exam.auto_start_marking.is_(True),
                Exam.stack_policy.is_not(None),
                Script.status == ScriptStatus.AI_MARKED,
                Script.reviewed_at.is_(None),
                Script.reopen_reason.is_(None),
                Script.manual_reason.is_(None),
            )
        )
    ):
        if _busy(db, script):
            continue
        exam = db.get_one(Exam, script.exam_id)
        rows = current_decisions(db, [script.id])
        if reconcile(db, exam, script, rows, settings):
            changed += 1
            continue
        if held_for_evidence(db, script) and not pending(db, exam, script, rows):
            with db.begin_nested():
                stacks.finish(db, exam, script, settings)
            changed += int(script.status == ScriptStatus.CONFIRMED)
    return changed
