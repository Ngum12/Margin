"""Exception-based processing for an explicitly approved exam. Never releases portal results."""

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, update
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
from app.services import (
    answer_notation,
    audit,
    continuation,
    evidence_rules,
    jobs,
    transcripts,
    verification,
    vision,
)
from app.services.access import get_visible_exam, visible_exams
from app.services.ai_marking import mark_key, transcribe_key
from app.services.answer_sheets import readiness
from app.services.decisions import current_decisions
from app.services.pen_position import POSITION_VERSION
from app.services.provenance import simulated_scripts, test_model_scripts
from app.services.roster import eligible_student
from app.services.scoring import score_question

LOG = logging.getLogger(__name__)
CUTOFF = verification.CUTOFF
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
            "direct_named": vision.direct_named(settings, exam),
            "verification": vision.CLOUD_VERSION if settings.cloud_marking else None,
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


def verified(d: MarkDecision, *, extra: bool = False, spatial: bool = False) -> bool:
    trace = d.verification or {}
    checks = trace.get("checks", [])
    focused = spatial and verification.corroborated(trace)
    return bool(
        d.prompt_version == vision.CLOUD_VERSION
        and trace.get("status") == "verified"
        and d.proposed_half_marks is not None
        and d.error_category is not None
        and d.error_category != ErrorCategory.TRANSCRIPTION_UNCERTAIN
        and CUTOFF <= (d.confidence or 0) <= 1
        and d.evidence.strip()
        and d.model_name
        and d.model_version
        and d.model_version.startswith("openai:")
        and (len(checks) in (2, 3) or focused)
        and (
            not spatial
            or (
                trace.get("visual_audit") is True
                and trace.get("risk") == "clear"
                and (len(checks) == 3 or focused)
            )
        )
        and (len(checks) == 3 or not (extra or d.error_category == ErrorCategory.OMITTED))
        and all(
            c["marks"] is not None
            and c["marks"] * 2 == d.proposed_half_marks
            and (CUTOFF <= c["confidence"] <= 1 or focused)
            and c["category"] != "transcription_uncertain"
            for c in checks
        )
        and sum(c["category"] == d.error_category for c in checks) >= 2
    )


def _carry_verified(
    db: Session, exam: Exam, script: Script, rows: Decisions, skip: set[int] | None = None
) -> None:
    """Only prepare clear, independent points. No confirmation, output or release.
    ``skip``: questions whose evidence may still be incomplete are never prepared."""
    saved = []
    for q in exam.questions:
        if (
            (skip and q.id in skip)
            or q.groups
            or "[?]" in q.prompt_text
            or any((p.rules or {}).get("depends_on") or "[?]" in p.description for p in q.points)
        ):
            continue
        scores = {
            p.id: d.proposed_half_marks for p in q.points if (d := rows.get((script.id, p.id)))
        }
        total = score_question(q, scores)
        if total is None or total != sum(v or 0 for v in scores.values()):
            continue
        for p in q.points:
            d = rows.get((script.id, p.id))
            if (
                d
                and verified(
                    d, extra=total == 0, spatial=q.answer_space == "drawing" or bool(q.figure_path)
                )
                and not (p.rules or {}).get("teacher_only")
                and not d.decided_at
                and d.final_half_marks is None
                and not d.final_category
                and (d.error_category == ErrorCategory.CORRECT)
                == (d.proposed_half_marks == p.half_marks)
            ):
                d.final_half_marks = d.proposed_half_marks
                d.final_category = d.error_category
                d.decided_at = utcnow()
                saved.append(p.id)
    if saved:
        audit.record(
            db,
            actor=None,
            entity_type="script",
            entity_id=script.id,
            action="stack_verified_points",
            new_value={"points": saved, "policy": exam.stack_policy},
        )


def concern(
    exam: Exam, script: Script, rows: Decisions, waiting: dict[int, str] | None = None
) -> tuple[str, str] | None:
    """The same reasons drive the live board and the worker. ``waiting``: questions whose
    evidence may be incomplete (continuation.pending); they are held, never scored as zero."""
    if script.manual_reason:
        return "manual", ""
    if not exam.questions:
        return "missing", ""
    for q in exam.questions:
        if waiting and q.id in waiting:
            return "continuation", q.label
    for q in exam.questions:
        if "[?]" in q.prompt_text or any("[?]" in point.description for point in q.points):
            return "rules", q.label
        scores: dict[int, int | None] = {}
        for point in q.points:
            d = rows.get((script.id, point.id))
            if (point.rules or {}).get("teacher_only"):
                return "teacher", q.label
            if (
                d
                and d.prompt_version in vision.CLOUD_VERSIONS
                and not verified(d, spatial=q.answer_space == "drawing" or bool(q.figure_path))
            ):
                return "uncertain", q.label
            if not d or d.proposed_half_marks is None or d.error_category is None:
                return ("visual" if vision.needs_image(q) else "missing"), q.label
            scores[point.id] = d.proposed_half_marks
        total = score_question(q, scores)
        if total is None or (
            total == 0 and not all(verified(rows[script.id, p.id], extra=True) for p in q.points)
        ):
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
                or d.error_category == ErrorCategory.TRANSCRIPTION_UNCERTAIN
                or (d.error_category == ErrorCategory.OMITTED and not verified(d, extra=True))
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
            if d.prompt_version not in vision.CLOUD_VERSIONS and vision.needs_image(q) != (
                d.prompt_version == vision.VERSION
            ):
                return "visual", q.label
            # v10: a reading that could change this criterion's mark (a decimal sign, a digit,
            # a unit operator...) is the teacher's call, however confident the model is.
            # v10.1 (G-D02-4): judged on the student's own words, never on the guide's.
            if evidence_rules.critical(
                d.verification, d.evidence, p.description, list(p.alternatives)
            ):
                return "notation", q.label
            # v10.1 (G-D02-4): a different method is the guide's to settle, never Margin's.
            if evidence_rules.out_of_guide(d.verification):
                return "clarification", q.label
            if (d.proposed_half_marks or 0) < p.half_marks:
                # v10: the guide, not the model, decides whether a missing unit costs a mark.
                if answer_notation.unit_rule(d.evidence, p.description, list(p.alternatives)):
                    return "unit", q.label
                # v10.1: a penalty needs direct evidence and an explicit approved criterion.
                issue = evidence_rules.deduction_issue(
                    d.verification,
                    d.evidence,
                    d.error_category.value if d.error_category else None,
                    p.description,
                    list(p.alternatives),
                )
                if issue:
                    return issue, q.label
    return None


def grounded(
    db: Session, exam: Exam, script: Script, rows: Decisions, *, direct: bool = False
) -> bool:
    if (
        script.status != ScriptStatus.AI_MARKED
        or script.reviewed_at
        or script.reopen_reason
        or not continuation.system_runs_only(db, script, identity_links=True)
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
            sheet
            and sheet.continues
            and sheet.active
            and sheet.exam_id == exam.id
            and sheet.student_id == script.student_id
            and not page.is_cover
            and not page.rotated_after_transcription
        ):
            continue  # v10.1: a linked continuation, read with its own questions only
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
        if direct and not read:
            seen.add(sheet.page_number)
            continue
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
            d = rows.get((script.id, point.id))
            if not d:
                continue  # Missing proposals can never pass concern or be auto-filled.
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
        or not continuation.system_runs_only(db, script)
    ):
        return
    actor = _operator(db, exam, script)
    if not actor or test_model_scripts(db, [script.id]):
        return
    from app.services.guide import script_is_current

    if not script_is_current(db, exam, script):
        audit.record(
            db, actor=None, entity_type="script", entity_id=script.id, action="return_held_guide"
        )
        return
    # v10.1: a simulated result stays in the simulated store, visibly labelled.
    if simulated_scripts(db, [script.id]):
        audit.record(
            db,
            actor=None,
            entity_type="script",
            entity_id=script.id,
            action="return_held_simulated",
        )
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
    from app.services.guide import script_is_current

    # Automatic confirmation only under the approved guide, never on mixed revisions.
    if not script_is_current(db, exam, script):
        return
    rows = current_decisions(db, [script.id])
    if settings.cloud_marking and (
        (exam.stack_policy or {}).get("verification") != vision.CLOUD_VERSION
        or (exam.stack_policy or {}).get("direct_named") != vision.direct_named(settings, exam)
        or any(
            d.prompt_version != vision.CLOUD_VERSION or d.model_name != settings.openai_model
            for d in rows.values()
        )
        or len({d.model_version for d in rows.values()}) != 1
    ):
        return
    # v10.1 (G-D02-1): an answer that continues elsewhere first gets its sheet, if identified.
    if continuation.reconcile(db, exam, script, rows, settings):
        return
    if not grounded(db, exam, script, rows, direct=vision.direct_named(settings, exam)):
        return
    waiting = continuation.pending(db, exam, script, rows)
    other = concern(exam, script, rows)
    # v10.2: a continuation the teacher placed sends the script to the teacher (v10.1 rule);
    # its clear, verified points are prepared so only open points need a decision.
    teacher = continuation.teacher_linked(db, script)
    if waiting and not continuation.held_for_evidence(db, script):
        audit.record(
            db,
            actor=None,
            entity_type="script",
            entity_id=script.id,
            action="stack_pending_evidence",
            new_value={
                "ai_run": script.ai_run,
                "questions": {str(k): v for k, v in sorted(waiting.items())},
            },
        )
    if other or waiting or teacher:
        # A script held only for pending evidence keeps its proposals untouched so that it
        # can still be confirmed once the evidence is complete (revisit).
        if (other or teacher) and settings.cloud_marking and not script.manual_reason:
            _carry_verified(db, exam, script, rows, skip=set(waiting))
        return
    now = utcnow()
    # Compare-and-set: of two finalisers (or a finaliser and a teacher), exactly one wins.
    won = db.execute(
        update(Script)
        .where(
            Script.id == script.id,
            Script.status == ScriptStatus.AI_MARKED,
            Script.ai_run == script.ai_run,
            Script.confirmed_at.is_(None),
            Script.reviewed_at.is_(None),
        )
        .values(status=ScriptStatus.CONFIRMED, confirmed_at=now, automatic=True)
        .execution_options(synchronize_session=False)
    )
    if won.rowcount != 1:  # type: ignore[attr-defined]
        db.refresh(script)
        return
    db.refresh(script)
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
    rows = current_decisions(
        db,
        [
            s.id
            for s in scripts
            if s.status in (ScriptStatus.AI_MARKED, ScriptStatus.IN_REVIEW, ScriptStatus.CONFIRMED)
            or s.manual_reason
        ],
    )
    checks = {"verified": 0, "rechecked": 0, "pending": 0}
    attention = []
    for s in scripts:
        if not (
            s.status in (ScriptStatus.AI_MARKED, ScriptStatus.IN_REVIEW, ScriptStatus.CONFIRMED)
            or s.manual_reason
        ):
            continue
        for question in exam.questions:
            for point in question.points:
                row = rows.get((s.id, point.id))
                if not row or row.prompt_version != vision.CLOUD_VERSION or not row.verification:
                    continue
                checks["rechecked"] += int(len(row.verification.get("checks", [])) >= 3)
                if verified(
                    row, spatial=question.answer_space == "drawing" or bool(question.figure_path)
                ):
                    checks["verified"] += 1
                elif s.status != ScriptStatus.CONFIRMED and (
                    row.final_half_marks is None or row.final_category is None
                ):
                    checks["pending"] += 1
                    attention.append(
                        {
                            "id": s.id,
                            "code": s.student.code,
                            "question": question.id,
                            "label": question.label,
                            "point": point.id,
                            "position": point.position,
                            "reason": row.verification.get("status", "unreadable"),
                            # v9: the real cause, in the teacher's terms.
                            "cause": verification.hold_reason(row.verification),
                        }
                    )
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

    from app.services import guide as guide_contract

    guide_state = guide_contract.state_of(db, exam)
    paused = guide_state.state != "approved"
    follow_up = set(guide_state.follow_up)
    waiting_on_guide: list[int] = []

    pen = []
    runs = (
        {
            sid: (stamp, problem)
            for sid, stamp, problem in db.execute(
                select(PenRun.script_id, PenRun.confirmed_at, PenRun.reason)
                .where(
                    or_(
                        PenRun.reason != "",
                        PenRun.plan["positioning"].as_integer() == POSITION_VERSION,
                    )
                )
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
        if s.id in follow_up or (paused and s.status != ScriptStatus.CONFIRMED):
            # One teacher decision on the guide covers every affected script (v10). They are
            # held in a single group, not as separate per-script problems.
            waiting_on_guide.append(s.id)
            if s.status == ScriptStatus.CONFIRMED and s.confirmed_at:
                counts["ready"] += 1
            continue
        if s.status == ScriptStatus.CONFIRMED and s.confirmed_at:
            counts["ready"] += 1
            counts["automatic"] += int(s.automatic)
            if readiness(db, exam.id, s.student_id) != ([], False):
                # v10.1: a sheet for this student arrived after confirmation. Output is
                # blocked (readiness) until the teacher follows it up.
                reason = "late_continuation"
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
            issue = (
                concern(exam, s, rows, continuation.pending(db, exam, s, rows))
                if s.status == ScriptStatus.AI_MARKED
                else None
            )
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
    # v9: return stages for confirmed scripts. Confirmation, return and release stay separate.
    counts["returned"] = counts["printed"]
    counts["ready_to_return"] = max(0, counts["ready"] - counts["printed"] - counts["printing"])
    counts["points_pending"] = checks["pending"]
    # v10 single queue: the five plain counts, with the guide group inside "held".
    counts["active"] = counts["processing"]
    counts["completed"] = counts["ready"]
    counts["held"] = counts["review"] + len(waiting_on_guide)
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
    # v10.1 (G-D02-2): backs held for this exam's teacher (verified blanks are not work).
    reverse_checks = (
        db.scalar(
            select(func.count())
            .select_from(IntakePage)
            .where(
                IntakePage.exam_id == exam.id,
                IntakePage.reverse_of_id.is_not(None),
                IntakePage.disposition.is_(None),
                IntakePage.page_id.is_(None),
                IntakePage.discarded.is_(False),
            )
        )
        or 0
    )
    hardware = db.scalar(select(Hardware).where(Hardware.school_id == user.school_id))
    return {
        "reverse_checks": reverse_checks,
        # v10.2: papers waiting for an administrator (cloud amount, pause). Marks are kept.
        "cloud_held": len(
            jobs.held(db, [key(s.id) for s in scripts for key in (transcribe_key, mark_key)])
        ),
        "direct_named": vision.direct_named(settings, exam),
        "parallel_questions": settings.openai_parallel_questions if settings.cloud_marking else 1,
        "verification": checks,
        "attention": attention,
        "pen": pen,
        "counts": counts,
        "flags": flags,
        # v10.1: scripts whose current marks came from simulated model replies.
        "simulated": len(simulated_scripts(db, [s.id for s in scripts])),
        # v10.1 (G-D02-4): one shared clarification per question, never one per script.
        "clarify": [
            {
                "question": label,
                "scripts": [
                    f["id"] for f in flags if f["label"] == label and f["reason"] == "clarification"
                ],
            }
            for label in dict.fromkeys(f["label"] for f in flags if f["reason"] == "clarification")
        ],
        "guide": {
            "state": guide_state.state,
            "next_action": guide_state.next_action,
            "scripts": waiting_on_guide,
            "follow_up": sorted(follow_up),
        },
        "mode": mode,
        "unplaced": unplaced,
        "inbox": inbox,
        "local": settings.ai_backend == "ollama",
        "cloud_model": settings.openai_model if settings.cloud_marking else None,
        "policy_changed": bool(
            exam.stack_policy
            and (
                exam.stack_policy.get("cloud_model")
                != (settings.openai_model if settings.cloud_marking else None)
                or (
                    settings.cloud_marking
                    and (
                        exam.stack_policy.get("verification") != vision.CLOUD_VERSION
                        or exam.stack_policy.get("direct_named")
                        != vision.direct_named(settings, exam)
                    )
                )
            )
        ),
        "printer": bool(hardware and hardware.printer_uri),
        "watching": bool(hardware and hardware.inbox_enabled),
        "threshold": CUTOFF,
    }
