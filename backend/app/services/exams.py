"""Exams and their mark schemes. Marks cross this boundary as whole marks and are stored as
half-mark units (D-018)."""

from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.clock import utcnow
from app.db.models import (
    Exam,
    ExamStatus,
    MarkSchemePoint,
    Question,
    SchemeDocument,
    SchoolClass,
    User,
)
from app.errors import ConflictError, Issue, ValidationFailedError
from app.marks import from_half_marks, to_half_marks
from app.schemas.mark_scheme import MarkSchemeIn, PointGroup, PointIn, PointRules, QuestionIn
from app.services import audit, jobs
from app.services.access import get_visible_class, get_visible_exam, visible_exams
from app.services.mark_scheme import MarkSchemeReport, validate_mark_scheme
from app.services.uploads import has_uploads
from app.subjects.registry import get_registry

# Status changes allowed in Phase 1. Later phases add marking/reviewing/completed transitions.
_ALLOWED_TRANSITIONS = {
    (ExamStatus.DRAFT, ExamStatus.READY),
    (ExamStatus.READY, ExamStatus.DRAFT),
}
_DETAILS_EDITABLE = {ExamStatus.DRAFT, ExamStatus.READY}


def _check_subject(actor: User, subject_code: str) -> None:
    if get_registry().get(actor.school.curriculum, subject_code) is None:
        raise ValidationFailedError(
            "Unknown subject for this school's curriculum",
            code="exam.subject_unknown",
            issues=[Issue("exam.subject_unknown", ["subject_code"])],
        )


def figure_path(exam_id: int, name: str) -> str:
    """Where an uploaded question figure is kept, relative to MARGIN_DATA_DIR."""
    return f"figures/{exam_id}/{name}"


def scheme_of(exam: Exam) -> MarkSchemeIn:
    """The stored mark scheme in whole-mark API form."""
    return MarkSchemeIn(
        questions=[
            QuestionIn(
                groups=[PointGroup.model_validate(g) for g in q.groups],
                label=q.label,
                prompt_text=q.prompt_text,
                max_marks=int(from_half_marks(q.max_half_marks)),
                points=[
                    PointIn(
                        description=p.description,
                        marks=int(from_half_marks(p.half_marks)),
                        rules=PointRules.model_validate(p.rules),
                        alternatives=list(p.alternatives),
                    )
                    for p in q.points
                ],
                section=q.section,
                answer_space=q.answer_space,  # type: ignore[arg-type]
                answer_lines=q.answer_lines,
                figure=Path(q.figure_path).name if q.figure_path else None,
            )
            for q in exam.questions
        ]
    )


def validation_of(exam: Exam) -> MarkSchemeReport:
    return validate_mark_scheme(scheme_of(exam))


def total_half_marks(exam: Exam) -> int:
    return sum(q.max_half_marks for q in exam.questions)


def _details(exam: Exam) -> dict[str, object]:
    return {
        "title": exam.title,
        "subject_code": exam.subject_code,
        "exam_date": exam.exam_date.isoformat() if exam.exam_date else None,
        "class_id": exam.class_id,
    }


def list_exams(db: Session, actor: User) -> list[Exam]:
    return list(
        db.scalars(
            visible_exams(actor)
            .options(selectinload(Exam.questions), selectinload(Exam.school_class))
            .order_by(Exam.updated_at.desc())
        )
    )


def get_exam(db: Session, actor: User, exam_id: int) -> Exam:
    return get_visible_exam(db, actor, exam_id)


def create_exam(
    db: Session,
    actor: User,
    *,
    class_id: int,
    subject_code: str,
    title: str,
    exam_date: date | None,
) -> Exam:
    school_class: SchoolClass = get_visible_class(db, actor, class_id)
    _check_subject(actor, subject_code)
    exam = Exam(
        class_id=school_class.id,
        subject_code=subject_code,
        title=title,
        exam_date=exam_date,
        status=ExamStatus.DRAFT,
        created_by_id=actor.id,
    )
    db.add(exam)
    db.flush()
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="create",
        new_value=_details(exam),
    )
    return exam


def update_exam_details(db: Session, actor: User, exam_id: int, changes: dict[str, object]) -> Exam:
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status not in _DETAILS_EDITABLE:
        raise ConflictError("Exam details can no longer be changed", code="exam.locked")
    if "subject_code" in changes:
        if exam.status != ExamStatus.DRAFT and changes["subject_code"] != exam.subject_code:
            raise ConflictError(
                "The subject can only change while the exam is a draft", code="exam.locked"
            )
        _check_subject(actor, str(changes["subject_code"]))
    before = _details(exam)
    for field in ("title", "subject_code"):
        if changes.get(field) is not None:
            setattr(exam, field, changes[field])
    if "exam_date" in changes:
        value = changes["exam_date"]
        exam.exam_date = value if isinstance(value, date) else None
    after = _details(exam)
    if after != before:
        audit.record(
            db,
            actor=actor,
            entity_type="exam",
            entity_id=exam.id,
            action="update_details",
            old_value=before,
            new_value=after,
        )
    return exam


def replace_mark_scheme(
    db: Session, actor: User, exam_id: int, scheme: MarkSchemeIn, source: str = "editor"
) -> tuple[Exam, MarkSchemeReport]:
    """Save the draft guide. Saving never approves: the saved content is kept as an unapproved
    revision that the teacher approves explicitly (services.guide.approve)."""
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status != ExamStatus.DRAFT:
        raise ConflictError(
            "The mark scheme can only be edited while the exam is a draft", code="exam.not_draft"
        )
    report = validate_mark_scheme(scheme)
    if not report.can_save:
        raise ValidationFailedError(
            "The mark scheme has errors", code="mark_scheme.invalid", issues=report.blocking
        )

    before = scheme_of(exam).model_dump()
    exam.questions.clear()
    db.flush()  # delete old rows first so unique (exam, label/position) cannot clash
    for qi, q in enumerate(scheme.questions):
        exam.questions.append(
            Question(
                groups=[g.model_dump() for g in q.groups],
                label=q.label,
                prompt_text=q.prompt_text,
                max_half_marks=to_half_marks(q.max_marks),
                position=qi,
                section=q.section,
                answer_space=q.answer_space,
                answer_lines=q.answer_lines,
                figure_path=figure_path(exam.id, q.figure) if q.figure else None,
                points=[
                    MarkSchemePoint(
                        description=p.description,
                        half_marks=to_half_marks(p.marks),
                        rules=p.rules.model_dump(),
                        alternatives=list(p.alternatives),
                        position=pi,
                    )
                    for pi, p in enumerate(q.points)
                ],
            )
        )
    db.flush()
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="replace_mark_scheme",
        old_value=before,
        new_value=scheme.model_dump(),
    )
    from app.services import guide

    db.refresh(exam)
    guide.record_saved(db, actor, exam, source)
    return exam, report


def set_status(db: Session, actor: User, exam_id: int, target: ExamStatus) -> Exam:
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status == target:
        return exam
    if (exam.status, target) not in _ALLOWED_TRANSITIONS:
        raise ConflictError(
            f"Cannot change exam from {exam.status} to {target}", code="exam.invalid_transition"
        )
    if target == ExamStatus.DRAFT and has_uploads(db, exam.id):
        raise ConflictError(
            "Scans have been uploaded for this exam; it can no longer return to draft",
            code="exam.has_scripts",
        )
    if target == ExamStatus.READY:
        # Readiness is the teacher's approval of one exact guide revision (V10-G2), never a
        # status flip: use POST /api/exams/{id}/guide/approve with the digest shown.
        raise ConflictError(
            "Approve the marking guide to make the exam ready", code="guide.approval_required"
        )
    before = exam.status.value
    if target == ExamStatus.DRAFT:
        exam.stack_policy = None
        from app.services import guide

        approved = guide.approved_revision(db, exam)
        if approved is not None:
            # Back to editing: the approval stays in history but no longer authorises grading.
            approved.superseded_at = utcnow()
        exam.approved_guide_revision_id = None
    exam.status = target
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="set_status",
        old_value=before,
        new_value=target.value,
    )
    return exam


def set_settings(db: Session, actor: User, exam_id: int, show_scheme_to_students: bool) -> Exam:
    exam = get_visible_exam(db, actor, exam_id)
    if exam.show_scheme_to_students != show_scheme_to_students:
        old = exam.show_scheme_to_students
        exam.show_scheme_to_students = show_scheme_to_students
        audit.record(
            db,
            actor=actor,
            entity_type="exam",
            entity_id=exam.id,
            action="settings",
            old_value={"show_scheme_to_students": old},
            new_value={"show_scheme_to_students": show_scheme_to_students},
        )
    return exam


def set_comment_mode(db: Session, actor: User, exam_id: int, mode: str) -> Exam:
    """Audited. Applies to plans made from now on. A finished plan keeps the mode it was drawn
    under (recorded in the plan), so nothing already inked is drawn again."""
    exam = get_visible_exam(db, actor, exam_id)
    if exam.comment_mode == mode:
        return exam
    old = exam.comment_mode
    exam.comment_mode = mode
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="comment_mode",
        old_value={"comment_mode": old},
        new_value={"comment_mode": mode},
    )
    return exam


def delete_exam(db: Session, actor: User, exam_id: int) -> None:
    exam = get_visible_exam(db, actor, exam_id)
    if exam.status != ExamStatus.DRAFT:
        raise ConflictError("Only draft exams can be deleted", code="exam.not_draft")
    audit.record(
        db,
        actor=actor,
        entity_type="exam",
        entity_id=exam.id,
        action="delete",
        old_value={**_details(exam), "mark_scheme": scheme_of(exam).model_dump()},
    )
    documents = db.scalars(select(SchemeDocument.id).where(SchemeDocument.exam_id == exam.id))
    jobs.retire_keys(db, [f"scheme:{d}" for d in documents])
    db.delete(exam)
