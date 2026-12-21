"""Exception-based processing for an explicitly approved exam. Never releases portal results."""

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.validation import evidence_is_quoted
from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    AnswerSheet,
    ErrorCategory,
    Exam,
    ExamAbsence,
    ExamStatus,
    Hardware,
    IntakePage,
    Job,
    JobStatus,
    JobType,
    MarkDecision,
    Page,
    PageState,
    PaperBox,
    PrintJob,
    Script,
    ScriptStatus,
    TranscriptionSource,
    Upload,
    User,
)
from app.db.models.hardware import PenRun
from app.errors import ConflictError
from app.services import audit, jobs, transcripts, vision
from app.services.access import get_visible_exam, visible_exams
from app.services.ai_marking import mark_key, transcribe_key
from app.services.answer_sheets import readiness
from app.services.decisions import current_decisions
from app.services.provenance import test_model_scripts
from app.services.roster import eligible_student
from app.services.scoring import score_question

LOG = logging.getLogger(__name__)
CUTOFF = 0.95
Decisions = dict[tuple[int, int], MarkDecision]


def configure(db: Session, user: User, exam_id: int, mode: str, settings: Settings) -> None:
    exam = get_visible_exam(db, user, exam_id)
    if mode != "review":
        if (
            mode not in ("pdf", "full", "feedback", "f100c1")
            or settings.ai_backend != "ollama"
            or exam.status in (ExamStatus.DRAFT, ExamStatus.COMPLETED)
            or exam.released_at
            or not exam.questions
        ):
            raise ConflictError("Approve a live exam with local AI first", code="exam.not_ready")
        if mode in ("full", "feedback") and not db.scalar(
            select(Hardware.printer_uri).where(Hardware.school_id == user.school_id)
        ):
            raise ConflictError("Configure a printer first", code="hardware.no_printer")
        exam.auto_start_marking = True
    exam.stack_policy = (
        None
        if mode == "review"
        else {
            "mode": mode,
            "by": user.id,
            "since": utcnow().isoformat(),
            "threshold": CUTOFF,
            "cloud_model": settings.openai_model if settings.cloud_marking else None,
        }
    )
    audit.record(
        db,
        actor=user,
        entity_type="exam",
        entity_id=exam.id,
        action="stack_policy",
        new_value={"mode": mode, "threshold": CUTOFF, "marker": settings.active_marker},
    )


def _operator(db: Session, exam: Exam, script: Script) -> User | None:
    policy = exam.stack_policy
    if (
        not policy
        or not exam.auto_start_marking
        or exam.released_at
        or not script.ai_started_at
        or script.ai_started_at < datetime.fromisoformat(policy["since"])
        or exam.status in (ExamStatus.DRAFT, ExamStatus.COMPLETED)
    ):
        return None
    actor = db.get(User, policy["by"])
    if (
        not actor
        or not actor.is_active
        or not db.scalar(visible_exams(actor).where(Exam.id == exam.id))
    ):
        return None
    return actor


def concern(exam: Exam, script: Script, rows: Decisions) -> tuple[str, str] | None:
    """The same reasons drive the live board and the worker."""
    if script.manual_reason:
        return "manual", ""
    if not exam.questions:
        return "missing", ""
    for q in exam.questions:
        if "[?]" in q.prompt_text or any("[?]" in point.description for point in q.points):
            return "rules", q.label
        scores: dict[int, int | None] = {}
        for point in q.points:
            d = rows.get((script.id, point.id))
            if (point.rules or {}).get("teacher_only"):
                return "teacher", q.label
            if not d or d.proposed_half_marks is None or d.error_category is None:
                return ("visual" if vision.needs_image(q) else "missing"), q.label
            scores[point.id] = d.proposed_half_marks
        total = score_question(q, scores)
        if total is None or total == 0:
            return "zero", q.label
        if total != sum(v or 0 for v in scores.values()):
            return "rules", q.label
        for p in q.points:
            d = rows[script.id, p.id]
            if d.final_half_marks is not None or d.decided_by_id or d.final_category is not None:
                return "review", q.label
            if (
                d.confidence is None
                or not CUTOFF <= d.confidence <= 1
                or d.error_category
                in (ErrorCategory.TRANSCRIPTION_UNCERTAIN, ErrorCategory.OMITTED)
            ):
                return "uncertain", q.label
            if (
                not d.evidence.strip()
                or not d.model_version
                or not d.model_name
                or not d.prompt_version
                or (
                    (d.error_category == ErrorCategory.CORRECT)
                    != (d.proposed_half_marks == p.half_marks)
                )
            ):
                return "evidence", q.label
            if d.prompt_version != vision.CLOUD_VERSION and vision.needs_image(q) != (
                d.prompt_version == vision.VERSION
            ):
                return "visual", q.label
    return None


def grounded(db: Session, exam: Exam, script: Script, rows: Decisions) -> bool:
    if (
        script.status != ScriptStatus.AI_MARKED
        or script.reviewed_at
        or script.reopen_reason
        or script.ai_run
        or not eligible_student(exam, script.student)
        or test_model_scripts(db, [script.id])
        or readiness(db, exam.id, script.student_id) != ([], False)
        or db.scalar(
            select(ExamAbsence.id).where(
                ExamAbsence.exam_id == exam.id, ExamAbsence.student_id == script.student_id
            )
        )
    ):
        return False
    mapping: dict[int, set[int]] = {}
    for box in db.scalars(select(PaperBox).where(PaperBox.exam_id == exam.id)):
        mapping.setdefault(box.question_id, set()).add(box.page_number)
    seen: set[int] = set()
    texts: dict[int, tuple[int, list[str]]] = {}
    for page in script.pages:
        if page.state != PageState.ASSIGNED:
            continue
        sheet = db.get(AnswerSheet, page.answer_sheet_id) if page.answer_sheet_id else None
        if (
            not sheet
            or not sheet.active
            or sheet.spare
            or sheet.layout != "paper"
            or sheet.exam_id != exam.id
            or sheet.student_id != script.student_id
            or sheet.page_number in seen
            or page.is_cover
            or page.rotated_after_transcription
            or page.suggested_student_id not in (None, script.student_id)
        ):
            return False
        read = transcripts.current(transcripts.page_versions(db, page.id))
        if (
            not read
            or read.source != TranscriptionSource.MODEL
            or read.rotation != page.effective_rotation
            or read.script_id != script.id
        ):
            return False
        seen.add(sheet.page_number)
        texts[page.id] = (sheet.page_number, read.text.split("\n"))
    if not seen or seen != {n for group in mapping.values() for n in group}:
        return False
    for q in exam.questions:
        if not mapping.get(q.id):
            return False
        for point in q.points:
            d = rows[script.id, point.id]
            if d.prompt_version in vision.IMAGE_VERSIONS:
                continue
            cited = []
            for page_id, line in d.evidence_refs or []:
                if page_id not in texts:
                    return False
                page_no, lines = texts[page_id]
                if page_no not in mapping[q.id] or not 0 <= line < len(lines):
                    return False
                cited.append(lines[line])
            if (
                not cited
                or not evidence_is_quoted(d.evidence, " ".join(cited))
                or "[?]" in d.evidence
                or "[DIAGRAM]" in d.evidence
                or d.evidence.strip().casefold()
                in {
                    q.label.casefold(),
                    q.prompt_text.strip().casefold(),
                    "question " + q.label.casefold(),
                }
            ):
                return False
    return True


def queue_return(db: Session, exam: Exam, script: Script) -> None:
    """Enqueue only. IPP submission happens after the transaction, in the print worker."""
    from app.services.printing import request_print

    policy = exam.stack_policy
    if (
        not policy
        or policy["mode"] not in ("full", "feedback")
        or not script.confirmed_at
        or script.reopen_reason
        or script.ai_run
    ):
        return
    actor = _operator(db, exam, script)
    if not actor or test_model_scripts(db, [script.id]):
        return
    key = f"stack-{script.id}-{script.confirmed_at.isoformat()}"
    try:
        with db.begin_nested():
            request_print(db, actor, exam.id, [script.id], key, policy["mode"], unprinted=True)
    except ConflictError:
        LOG.warning("Print held for script %s", script.id)
        audit.record(
            db, actor=None, entity_type="script", entity_id=script.id, action="stack_print_held"
        )


def finish(db: Session, exam: Exam, script: Script, settings: Settings) -> None:
    """Run inside the last marking transaction before the script is editable."""
    if settings.ai_backend != "ollama":
        return
    db.refresh(exam)
    if not _operator(db, exam, script):
        return
    # Existing automatic policies never authorise a new cloud model.
    if (exam.stack_policy or {}).get("cloud_model") != (
        settings.openai_model if settings.cloud_marking else None
    ):
        return
    rows = current_decisions(db, [script.id])
    if concern(exam, script, rows) or not grounded(db, exam, script, rows):
        return
    now = utcnow()
    for q in exam.questions:
        for point in q.points:
            decision = rows[script.id, point.id]
            decision.final_half_marks = decision.proposed_half_marks
            decision.final_category = decision.error_category
            decision.decided_at = now
    script.automatic = True
    script.status = ScriptStatus.CONFIRMED
    script.confirmed_at = now
    script.confirmed_by_id = None
    audit.record(
        db,
        actor=None,
        entity_type="script",
        entity_id=script.id,
        action="stack_auto_confirm",
        new_value={"policy": exam.stack_policy, "points": len(rows)},
    )
    db.flush()
    queue_return(db, exam, script)


def _failed(db: Session, exam_id: int) -> list[Job]:
    keys = [
        key
        for sid in db.scalars(select(Script.id).where(Script.exam_id == exam_id))
        for key in (transcribe_key(sid), mark_key(sid))
    ]
    return list(
        db.scalars(
            select(Job).where(
                Job.idempotency_key.in_(keys),
                Job.status == JobStatus.FAILED,
                Job.type.in_([JobType.TRANSCRIBE_SCRIPT, JobType.MARK_SCRIPT]),
            )
        )
    )


def retry(db: Session, user: User, exam_id: int, settings: Settings) -> int:
    exam = get_visible_exam(db, user, exam_id)
    count = 0
    if (exam.stack_policy or {}).get("mode") == "f100c1":
        # Transient file and service errors may be retried without a new grade.
        # A placement or evidence hold always needs a fresh confirmation.
        for run in db.scalars(
            select(PenRun)
            .join(Script)
            .where(
                Script.exam_id == exam.id,
                Script.status == ScriptStatus.CONFIRMED,
                Script.confirmed_at == PenRun.confirmed_at,
                PenRun.reason == "penFailed",
            )
        ):
            db.delete(run)
            count += 1
    for job in _failed(db, exam.id):
        script = db.get(Script, job.payload.get("script_id"))
        if (
            not script
            or script.exam_id != exam.id
            or script.manual_reason
            or script.status not in (ScriptStatus.WAITING, ScriptStatus.TRANSCRIBED)
            or readiness(db, exam.id, script.student_id) != ([], False)
        ):
            continue
        jobs.enqueue(
            db,
            job.type,
            job.payload,
            job.idempotency_key,
            max_attempts=settings.job_max_attempts,
            requeue=True,
        )
        count += 1
    audit.record(
        db,
        actor=user,
        entity_type="exam",
        entity_id=exam_id,
        action="retry_failed_stack",
        new_value={"count": count},
    )
    return count


def board(db: Session, user: User, exam_id: int, settings: Settings) -> dict[str, Any]:
    exam = get_visible_exam(db, user, exam_id)
    scripts = list(db.scalars(select(Script).where(Script.exam_id == exam.id).order_by(Script.id)))
    failed = {j.payload.get("script_id") for j in _failed(db, exam.id)}
    rows = current_decisions(db, [s.id for s in scripts if s.status == ScriptStatus.AI_MARKED])
    counts = {
        "received": len(scripts),
        "processing": 0,
        "review": 0,
        "ready": 0,
        "automatic": 0,
        "printed": 0,
        "printing": 0,
        "failed": 0,
    }
    flags = []
    mode = (exam.stack_policy or {}).get("mode", "review")
    prints = {
        (sid, j.confirmation_versions.get(str(sid))): j
        for j in db.scalars(
            select(PrintJob)
            .where(PrintJob.exam_id == exam.id, PrintJob.kind.in_(("full", "feedback")))
            .order_by(PrintJob.id)
        )
        for sid in j.script_ids
    }

    pen = []
    runs = (
        {
            sid: (stamp, problem)
            for sid, stamp, problem in db.execute(
                select(PenRun.script_id, PenRun.confirmed_at, PenRun.reason)
                .join(Script)
                .where(Script.exam_id == exam.id)
            )
        }
        if mode == "f100c1"
        else {}
    )
    for s in scripts:
        label = ""
        reason = ""
        if s.status == ScriptStatus.CONFIRMED and s.confirmed_at:
            counts["ready"] += 1
            counts["automatic"] += int(s.automatic)
            if mode == "f100c1":
                run = runs.get(s.id)
                state = run[1] or "done" if run and run[0] == s.confirmed_at else "queued"
                pen.append(
                    {
                        "id": s.id,
                        "code": s.student.code,
                        "state": state,
                        "revision": s.confirmed_at.isoformat(),
                    }
                )
                if state not in ("queued", "done"):
                    reason = state
                    counts["failed"] += int(state == "penFailed")
            job = prints.get((s.id, s.confirmed_at.isoformat()))
            if job:
                if job.status == "printed":
                    counts["printed"] += 1
                elif job.status in ("failed", "unknown") or job.error_code:
                    reason = "printer"
                else:
                    counts["printing"] += 1
            elif mode in ("feedback", "full") and _operator(db, exam, s):
                reason = "printer"
        elif s.id in failed:
            reason = "failed"
            counts["failed"] += 1
        elif s.status in (ScriptStatus.AI_MARKED, ScriptStatus.IN_REVIEW) or s.manual_reason:
            issue = concern(exam, s, rows) if s.status == ScriptStatus.AI_MARKED else None
            reason, label = issue or ("review", "")
            if s.manual_reason:
                reason = "manual"
        else:
            missing, problems = readiness(db, exam.id, s.student_id)
            if missing or problems:
                reason = "pages"
                label = ", ".join(map(str, missing))
            elif not exam.auto_start_marking or (
                not exam.pages_checked_at
                and any(
                    not p.answer_sheet_id
                    for p in s.pages
                    if not p.is_cover and p.state == PageState.ASSIGNED
                )
            ):
                reason = "pages"
            else:
                counts["processing"] += 1
        if reason:
            counts["review"] += 1
            flags.append({"id": s.id, "code": s.student.code, "reason": reason, "label": label})
    unplaced = (
        db.scalar(
            select(func.count())
            .select_from(Page)
            .join(Upload)
            .where(Upload.exam_id == exam.id, Page.state == PageState.UNASSIGNED)
        )
        or 0
    )
    inbox = (
        db.scalar(
            select(func.count())
            .select_from(IntakePage)
            .join(AnswerSheet)
            .where(
                AnswerSheet.exam_id == exam.id,
                IntakePage.page_id.is_(None),
                IntakePage.discarded.is_(False),
            )
        )
        or 0
    )
    hardware = db.scalar(select(Hardware).where(Hardware.school_id == user.school_id))
    return {
        "pen": pen,
        "counts": counts,
        "flags": flags,
        "mode": mode,
        "unplaced": unplaced,
        "inbox": inbox,
        "local": settings.ai_backend == "ollama",
        "cloud_model": settings.openai_model if settings.cloud_marking else None,
        "policy_changed": bool(
            exam.stack_policy
            and exam.stack_policy.get("cloud_model")
            != (settings.openai_model if settings.cloud_marking else None)
        ),
        "printer": bool(hardware and hardware.printer_uri),
        "watching": bool(hardware and hardware.inbox_enabled),
        "threshold": CUTOFF,
    }
