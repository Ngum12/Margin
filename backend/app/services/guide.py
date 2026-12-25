"""The teacher-approved marking guide contract (v10, V10-G1 to V10-G5).

A guide revision is an immutable copy of the structured scheme with a SHA-256 digest. Only an
explicit teacher approval of a digest the teacher was shown makes a revision usable. Upload,
generation, parsing, saving, starting a stack and the automatic-return setting never approve.
Every grading, confirmation, ink and release path rechecks the contract when it runs, so a job
queued earlier, a stale page or another exam's guide cannot be used.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.db.models import (
    Exam,
    ExamStatus,
    GuideRevision,
    MarkDecision,
    MarkSchemePoint,
    Role,
    Script,
    ScriptStatus,
    User,
)
from app.errors import ConflictError, Issue, PermissionDeniedError, ValidationFailedError
from app.marks import to_half_marks
from app.schemas.mark_scheme import MarkSchemeIn
from app.services import audit
from app.services.access import get_visible_exam
from app.services.decisions import current_decisions

Source = Literal["editor", "upload", "generated", "clarification", "legacy"]
SOURCES: tuple[str, ...] = ("editor", "upload", "generated", "clarification", "legacy")
APPROVER_ROLES = (Role.TEACHER, Role.HEAD_OF_DEPARTMENT)
# Fields printed on issued sheets or used to pair scans. A clarification cannot change them.
_LAYOUT_FIELDS = ("label", "section", "answer_space", "answer_lines", "figure", "prompt_text")


def canonical(scheme: MarkSchemeIn) -> dict[str, Any]:
    return scheme.model_dump(mode="json")


def digest_of(content: dict[str, Any]) -> str:
    data = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def stored_content(exam: Exam) -> dict[str, Any]:
    from app.services.exams import scheme_of

    return canonical(scheme_of(exam))


def stored_digest(exam: Exam) -> str:
    return digest_of(stored_content(exam))


def _revisions(db: Session, exam: Exam) -> list[GuideRevision]:
    return list(
        db.scalars(
            select(GuideRevision)
            .where(GuideRevision.exam_id == exam.id)
            .order_by(GuideRevision.number)
        )
    )


def approved_revision(db: Session, exam: Exam) -> GuideRevision | None:
    """The revision the exam is graded under, only if it really belongs to this exam and was
    approved. A dangling or foreign id is treated as no approval."""
    if exam.approved_guide_revision_id is None:
        return None
    revision = db.get(GuideRevision, exam.approved_guide_revision_id)
    if revision is None or revision.exam_id != exam.id or revision.approved_at is None:
        return None
    return revision


def pending_revision(db: Session, exam: Exam) -> GuideRevision | None:
    """An unapproved clarification waiting for a teacher, if any."""
    return db.scalar(
        select(GuideRevision)
        .where(
            GuideRevision.exam_id == exam.id,
            GuideRevision.approved_at.is_(None),
            GuideRevision.superseded_at.is_(None),
            GuideRevision.source == "clarification",
        )
        .order_by(GuideRevision.number.desc())
        .limit(1)
    )


def _next_number(db: Session, exam: Exam) -> int:
    top = db.scalar(select(func.max(GuideRevision.number)).where(GuideRevision.exam_id == exam.id))
    return (top or 0) + 1


def _blocker(db: Session, exam: Exam) -> str | None:
    """Why the exam's guide cannot be used right now, as an error code; None if it can."""
    revision = approved_revision(db, exam)
    if revision is None:
        return "guide.not_approved"
    if pending_revision(db, exam) is not None:
        return "guide.clarification_pending"
    if revision.digest != stored_digest(exam) or digest_of(revision.content) != revision.digest:
        return "guide.changed"
    return None


_MESSAGES = {
    "guide.not_approved": "A teacher must approve this exam's marking guide first",
    "guide.clarification_pending": "A guide clarification is waiting for teacher approval",
    "guide.changed": "The stored guide no longer matches the approved revision",
    "guide.stale_script": "This script was graded under an earlier guide revision",
}


def usable_revision_id(db: Session, exam: Exam) -> int | None:
    """The approved revision id if grading may use the guide now, otherwise None."""
    if _blocker(db, exam) is not None:
        return None
    return exam.approved_guide_revision_id


def require_usable(db: Session, exam: Exam) -> int:
    code = _blocker(db, exam)
    if code is not None:
        raise ConflictError(_MESSAGES[code], code=code)
    return int(exam.approved_guide_revision_id or 0)


def script_is_current(db: Session, exam: Exam, script: Script) -> bool:
    """Every current decision of the script was graded or decided under the approved revision,
    and the guide is usable. Mixed-revision totals are never current."""
    revision_id = usable_revision_id(db, exam)
    if revision_id is None:
        return False
    rows = current_decisions(db, [script.id]).values()
    return all(d.guide_revision_id == revision_id for d in rows)


def require_current(db: Session, exam: Exam, script: Script) -> None:
    require_usable(db, exam)
    if not script_is_current(db, exam, script):
        raise ConflictError(_MESSAGES["guide.stale_script"], code="guide.stale_script")


def _check_approver(db: Session, actor: User, exam: Exam) -> None:
    """A teacher or head of department who can see the exam, or the class's own assigned
    teacher whatever their account role (a school administrator who teaches the class). Any
    other administrator is refused."""
    from app.db.models import SchoolClass

    teaches = db.get_one(SchoolClass, exam.class_id).teacher_id == actor.id
    if not actor.is_active or (actor.role not in APPROVER_ROLES and not teaches):
        raise PermissionDeniedError(
            "Only the exam's teacher can approve its marking guide", code="guide.not_teacher"
        )


def _check_digest(expected: str, digest: str) -> None:
    if digest != expected:
        raise ConflictError(
            "The guide changed since it was shown; review it again before approving",
            code="guide.digest_mismatch",
        )


def record_saved(db: Session, actor: User, exam: Exam, source: str) -> GuideRevision:
    """Keep the saved draft as an unapproved revision (no approval). Saving the same content
    twice keeps one revision."""
    content = stored_content(exam)
    value = digest_of(content)
    last = db.scalar(
        select(GuideRevision)
        .where(GuideRevision.exam_id == exam.id)
        .order_by(GuideRevision.number.desc())
        .limit(1)
    )
    if last is not None and last.digest == value and last.approved_at is None:
        return last
    revision = GuideRevision(
        exam_id=exam.id,
        number=_next_number(db, exam),
        source=source if source in SOURCES else "editor",
        content=content,
        digest=value,
        created_by_id=actor.id,
    )
    db.add(revision)
    db.flush()
    return revision


def _approve_row(db: Session, actor: User, exam: Exam, revision: GuideRevision) -> None:
    now = utcnow()
    previous = approved_revision(db, exam)
    if previous is not None and previous.id != revision.id:
        previous.superseded_at = now
    revision.approved_by_id = actor.id
    revision.approved_at = now
    exam.approved_guide_revision_id = revision.id


def _require_ready(exam: Exam) -> None:
    from app.services.exams import validation_of

    report = validation_of(exam)
    if not report.is_ready:
        raise ValidationFailedError(
            "The mark scheme is not complete",
            code="exam.not_ready",
            issues=report.blocking + report.readiness,
        )


@dataclass(frozen=True)
class ApprovalResult:
    exam: Exam
    revision: GuideRevision
    remarked: list[int]
    follow_up: list[int]
    adopted_decisions: int


def approve(
    db: Session, actor: User, exam_id: int, digest: str, *, max_attempts: int = 3
) -> ApprovalResult:
    """Approve the exact guide the teacher reviewed (identified by its digest)."""
    exam = get_visible_exam(db, actor, exam_id)
    _check_approver(db, actor, exam)
    pending = pending_revision(db, exam)
    if pending is not None:
        _check_digest(pending.digest, digest)
        return _approve_clarification(db, actor, exam, pending, max_attempts)
    content = stored_content(exam)
    _check_digest(digest_of(content), digest)
    current = approved_revision(db, exam)
    if current is not None and current.digest == digest:
        return ApprovalResult(exam, current, [], [], 0)
    _require_ready(exam)
    legacy = exam.status != ExamStatus.DRAFT and current is None
    revision = db.scalar(
        select(GuideRevision)
        .where(
            GuideRevision.exam_id == exam.id,
            GuideRevision.digest == digest,
            GuideRevision.approved_at.is_(None),
            GuideRevision.superseded_at.is_(None),
        )
        .order_by(GuideRevision.number.desc())
        .limit(1)
    )
    if revision is None:
        revision = GuideRevision(
            exam_id=exam.id,
            number=_next_number(db, exam),
            source="legacy" if legacy else "editor",
            content=content,
            digest=digest,
            created_by_id=actor.id,
        )
        db.add(revision)
        db.flush()
    _approve_row(db, actor, exam, revision)
    adopted = 0
    if legacy:
        # Before v10 the scheme was locked once the exam left draft, so the current decisions
        # were graded under exactly these rows. The teacher's approval adopts them, explicitly.
        scripts = list(db.scalars(select(Script.id).where(Script.exam_id == exam.id)))
        for row in current_decisions(db, scripts).values():
            if row.guide_revision_id is None:
                row.guide_revision_id = revision.id
                adopted += 1
    if exam.status == ExamStatus.DRAFT:
        exam.status = ExamStatus.READY
        audit.record(
            db,
            actor=actor,
            entity_type="exam",
            entity_id=exam.id,
            action="set_status",
            old_value=ExamStatus.DRAFT.value,
            new_value=ExamStatus.READY.value,
        )
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="approve_guide",
        new_value={
            "revision": revision.number,
            "digest": revision.digest,
            "source": revision.source,
            "legacy_decisions_adopted": adopted,
        },
    )
    return ApprovalResult(exam, revision, [], [], adopted)


def _structure_issues(before: dict[str, Any], after: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    old_q, new_q = before["questions"], after["questions"]
    if len(old_q) != len(new_q):
        return [Issue("guide.structure_locked", ["questions"])]
    for i, (a, b) in enumerate(zip(old_q, new_q, strict=True)):
        for field in _LAYOUT_FIELDS:
            if a.get(field) != b.get(field):
                issues.append(Issue("guide.structure_locked", ["questions", i, field]))
        if len(b["points"]) < len(a["points"]):
            issues.append(Issue("guide.structure_locked", ["questions", i, "points"]))
    return issues


def propose_clarification(
    db: Session, actor: User, exam_id: int, scheme: MarkSchemeIn
) -> GuideRevision:
    """After scans exist the guide is changed only through a reviewed clarification: a new
    unapproved revision. Grading, confirmation, ink and release pause until it is approved or
    withdrawn; intake continues. The approved revision stays as it is."""
    from app.services.mark_scheme import validate_mark_scheme

    exam = get_visible_exam(db, actor, exam_id)
    _check_approver(db, actor, exam)
    if exam.status == ExamStatus.DRAFT or approved_revision(db, exam) is None:
        raise ConflictError(
            "Approve the guide before proposing a clarification", code="guide.not_approved"
        )
    report = validate_mark_scheme(scheme)
    if not report.is_ready:
        raise ValidationFailedError(
            "The clarified guide is not complete",
            code="mark_scheme.invalid",
            issues=report.blocking + report.readiness,
        )
    content = canonical(scheme)
    issues = _structure_issues(stored_content(exam), content)
    if issues:
        raise ValidationFailedError(
            "Questions and the printed layout cannot change after scans exist",
            code="guide.structure_locked",
            issues=issues,
        )
    value = digest_of(content)
    if value == stored_digest(exam):
        raise ConflictError("The clarification changes nothing", code="guide.unchanged")
    now = utcnow()
    previous = pending_revision(db, exam)
    if previous is not None:
        previous.superseded_at = now
    revision = GuideRevision(
        exam_id=exam.id,
        number=_next_number(db, exam),
        source="clarification",
        content=content,
        digest=value,
        created_by_id=actor.id,
    )
    db.add(revision)
    db.flush()
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="propose_guide_clarification",
        new_value={"revision": revision.number, "digest": value},
    )
    return revision


def withdraw_clarification(db: Session, actor: User, exam_id: int) -> Exam:
    exam = get_visible_exam(db, actor, exam_id)
    _check_approver(db, actor, exam)
    pending = pending_revision(db, exam)
    if pending is None:
        raise ConflictError("No clarification is waiting", code="guide.no_clarification")
    pending.superseded_at = utcnow()
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="withdraw_guide_clarification",
        new_value={"revision": pending.number},
    )
    return exam


def _apply(exam: Exam, content: dict[str, Any]) -> set[int]:
    """Write a clarification into the existing rows in place (ids stay, so issued sheets and
    history keep their references). Returns the ids of points whose criterion changed."""
    scheme = MarkSchemeIn.model_validate(content)
    changed: set[int] = set()
    for question, q in zip(exam.questions, scheme.questions, strict=True):
        question_changed = question.max_half_marks != to_half_marks(
            q.max_marks
        ) or question.groups != [g.model_dump() for g in q.groups]
        question.max_half_marks = to_half_marks(q.max_marks)
        question.groups = [g.model_dump() for g in q.groups]
        existing = list(question.points)
        for position, p in enumerate(q.points):
            values = {
                "description": p.description,
                "half_marks": to_half_marks(p.marks),
                "rules": p.rules.model_dump(),
                "alternatives": list(p.alternatives),
            }
            if position < len(existing):
                point = existing[position]
                before = {
                    "description": point.description,
                    "half_marks": point.half_marks,
                    "rules": point.rules,
                    "alternatives": list(point.alternatives),
                }
                if before != values or question_changed:
                    changed.add(point.id)
                for key, value in values.items():
                    setattr(point, key, value)
            else:
                point = MarkSchemePoint(position=position, **values)
                question.points.append(point)
    return changed


def _approve_clarification(
    db: Session, actor: User, exam: Exam, pending: GuideRevision, max_attempts: int
) -> ApprovalResult:
    from app.services.ai_marking import queue_mark

    before = approved_revision(db, exam)
    if before is None:  # pragma: no cover - propose_clarification requires an approval
        raise ConflictError(_MESSAGES["guide.not_approved"], code="guide.not_approved")
    known = {p.id for q in exam.questions for p in q.points}
    changed = _apply(exam, pending.content)
    db.flush()
    db.refresh(exam)
    appended = {p.id for q in exam.questions for p in q.points} - known
    affected = changed | appended
    if stored_digest(exam) != pending.digest:  # pragma: no cover - same canonical form
        raise ConflictError("The clarification did not apply cleanly", code="guide.changed")
    _approve_row(db, actor, exam, pending)
    db.flush()
    remarked: list[int] = []
    follow_up: list[int] = []
    scripts = list(db.scalars(select(Script).where(Script.exam_id == exam.id).order_by(Script.id)))
    rows = current_decisions(db, [s.id for s in scripts])
    for script in scripts:
        mine = {pid: d for (sid, pid), d in rows.items() if sid == script.id}
        touched = bool(affected & (set(mine) | appended))
        if script.status == ScriptStatus.CONFIRMED or exam.released_at is not None:
            # Never re-mark, re-ink or overwrite a confirmed, returned or released result.
            # Unaffected scripts keep their marks under the new revision; the rest wait for a
            # teacher's explicit follow-up.
            if touched:
                follow_up.append(script.id)
            else:
                for d in mine.values():
                    d.guide_revision_id = pending.id
            continue
        if script.status in (ScriptStatus.WAITING, ScriptStatus.TRANSCRIBED) and not mine:
            # Not graded yet: grading reads the new revision when it runs. A transcribed
            # script held while the clarification was open is queued now.
            if script.status == ScriptStatus.TRANSCRIBED and script.manual_reason is None:
                queue_mark(db, script, max_attempts)
            continue
        _carry_forward(db, script, mine, affected, pending.id)
        if script.manual_reason is None:
            script.status = ScriptStatus.TRANSCRIBED
            queue_mark(db, script, max_attempts)
        remarked.append(script.id)
    if remarked and exam.status in (ExamStatus.REVIEWING, ExamStatus.COMPLETED):
        exam.status = ExamStatus.MARKING
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="approve_guide_clarification",
        old_value={"revision": before.number, "digest": before.digest},
        new_value={
            "revision": pending.number,
            "digest": pending.digest,
            "changed_points": sorted(affected),
            "remarked_scripts": remarked,
            "follow_up_scripts": follow_up,
        },
    )
    return ApprovalResult(exam, pending, remarked, follow_up, 0)


def _carry_forward(
    db: Session,
    script: Script,
    rows: dict[int, MarkDecision],
    affected: set[int],
    revision_id: int,
) -> None:
    """Start a new run for the script. Unaffected points keep their proposal and any audited
    teacher decision, now under the new revision; affected points are graded again. Old rows
    stay as history."""
    old_run = script.ai_run
    script.ai_run += 1
    script.ai_started_at = None
    kept: list[int] = []
    for point_id, d in rows.items():
        if point_id in affected:
            continue
        db.add(
            MarkDecision(
                script_id=script.id,
                mark_scheme_point_id=point_id,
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
                final_half_marks=d.final_half_marks,
                final_category=d.final_category,
                decided_by_id=d.decided_by_id,
                decided_at=d.decided_at,
                guide_revision_id=revision_id,
            )
        )
        kept.append(point_id)
    audit.record(
        db,
        actor=None,
        entity_type="script",
        entity_id=script.id,
        action="guide_clarification_remark",
        old_value={"ai_run": old_run},
        new_value={
            "ai_run": script.ai_run,
            "kept_points": sorted(kept),
            "regraded_points": sorted(affected & set(rows)),
        },
    )


def accept_follow_up(db: Session, actor: User, script_id: int) -> Script:
    """A teacher states that a confirmed or released script's marks stand under the newly
    approved revision. Refused if a final mark no longer fits its criterion."""
    from app.services.access import get_visible_script

    script = get_visible_script(db, actor, script_id)
    exam = db.get_one(Exam, script.exam_id)
    _check_approver(db, actor, exam)
    revision_id = require_usable(db, exam)
    points = {p.id: p for q in exam.questions for p in q.points}
    rows = current_decisions(db, [script.id])
    stale = [d for d in rows.values() if d.guide_revision_id != revision_id]
    if not stale:
        return script
    if script.manual_reason is None and script.status in (
        ScriptStatus.WAITING,
        ScriptStatus.TRANSCRIBED,
    ):
        raise ConflictError("AI marking is still running for this script", code="ai.in_progress")
    issues = [
        Issue("guide.mark_exceeds_criterion", ["points", d.mark_scheme_point_id])
        for d in stale
        if d.final_half_marks is not None
        and d.final_half_marks > points[d.mark_scheme_point_id].half_marks
    ]
    missing = [p for p in points if (script.id, p) not in rows]
    issues += [Issue("guide.point_undecided", ["points", p]) for p in missing]
    if issues:
        raise ValidationFailedError(
            "Reopen the script: the approved guide changed these points",
            code="guide.follow_up_reopen",
            issues=issues,
        )
    for d in stale:
        d.guide_revision_id = revision_id
    audit.record(
        db,
        actor=actor,
        entity_type="script",
        entity_id=script.id,
        action="accept_guide_follow_up",
        new_value={"revision_id": revision_id, "points": len(stale)},
    )
    return script


def follow_up_scripts(db: Session, exam: Exam) -> list[int]:
    """Confirmed scripts whose marks predate the approved revision (explicit follow-up)."""
    revision_id = usable_revision_id(db, exam)
    if revision_id is None:
        return []
    scripts = list(
        db.scalars(
            select(Script.id).where(
                Script.exam_id == exam.id, Script.status == ScriptStatus.CONFIRMED
            )
        )
    )
    rows = current_decisions(db, scripts)
    return sorted({sid for (sid, _), d in rows.items() if d.guide_revision_id != revision_id})


@dataclass(frozen=True)
class GuideState:
    state: str
    next_action: str
    stored_digest: str
    approved: GuideRevision | None
    pending: GuideRevision | None
    follow_up: list[int]


def state_of(db: Session, exam: Exam) -> GuideState:
    approved = approved_revision(db, exam)
    pending = pending_revision(db, exam)
    code = _blocker(db, exam)
    follow_up = follow_up_scripts(db, exam) if code is None else []
    if code is None:
        state, action = ("approved", "follow_up" if follow_up else "none")
    elif code == "guide.clarification_pending":
        state, action = "clarification_pending", "approve_clarification"
    elif code == "guide.changed":
        state, action = "changed", "approve"
    elif exam.status == ExamStatus.DRAFT:
        state, action = "draft", "approve"
    else:
        state, action = "legacy_unapproved", "approve"
    return GuideState(state, action, stored_digest(exam), approved, pending, follow_up)
