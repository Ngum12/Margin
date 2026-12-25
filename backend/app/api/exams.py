from typing import Literal

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy.orm import object_session

from app.api.deps import AppSettings, CurrentUser, DbSession
from app.db.models import Exam, GuideRevision, ScriptStatus, User
from app.errors import Issue, ValidationFailedError
from app.marks import from_half_marks
from app.schemas.common import ApiModel, IssueOut
from app.schemas.exams import (
    ExamCreateIn,
    ExamDetailOut,
    ExamStatusIn,
    ExamSummaryOut,
    ExamUpdateIn,
    GuideRevisionOut,
    GuideStateOut,
    ImportPreviewOut,
    PointOut,
    QuestionOut,
    ScriptCounts,
    SubjectOut,
    ValidationReportOut,
)
from app.schemas.mark_scheme import MarkSchemeIn, PointGroup, PointRules
from app.services import exams as exam_service
from app.services import guide as guide_service
from app.services.mark_scheme import MarkSchemeReport, validate_mark_scheme
from app.services.mark_scheme_import import MAX_CSV_BYTES, decode_csv, parse_mark_scheme_csv
from app.services.uploads import script_status_counts
from app.subjects.registry import get_registry

router = APIRouter(tags=["exams"])


def _report_out(report: MarkSchemeReport) -> ValidationReportOut:
    return ValidationReportOut(
        blocking=[IssueOut.of(i) for i in report.blocking],
        readiness=[IssueOut.of(i) for i in report.readiness],
        notices=[IssueOut.of(i) for i in report.notices],
        is_ready=report.is_ready,
    )


def _script_counts(by_status: dict[ScriptStatus, int]) -> ScriptCounts:
    return ScriptCounts(
        waiting=by_status.get(ScriptStatus.WAITING, 0) + by_status.get(ScriptStatus.TRANSCRIBED, 0),
        ai_marked=by_status.get(ScriptStatus.AI_MARKED, 0)
        + by_status.get(ScriptStatus.IN_REVIEW, 0),
        confirmed=by_status.get(ScriptStatus.CONFIRMED, 0),
    )


def _summary_out(exam: Exam, counts: ScriptCounts | None = None) -> ExamSummaryOut:
    if counts is None:
        db = object_session(exam)
        by_status = script_status_counts(db, [exam.id])[exam.id] if db else {}
        counts = _script_counts(by_status)
    return ExamSummaryOut(
        id=exam.id,
        class_id=exam.class_id,
        class_name=exam.school_class.name,
        subject_code=exam.subject_code,
        title=exam.title,
        exam_date=exam.exam_date,
        status=exam.status,
        question_count=len(exam.questions),
        total_marks=from_half_marks(exam_service.total_half_marks(exam)),
        scripts=counts,
        updated_at=exam.updated_at,
        comment_mode=exam.comment_mode,
        auto_start_marking=exam.auto_start_marking,
        show_scheme_to_students=exam.show_scheme_to_students,
    )


def _revision_out(revision: GuideRevision | None) -> GuideRevisionOut | None:
    if revision is None:
        return None
    db = object_session(revision)
    approver = db.get(User, revision.approved_by_id) if db and revision.approved_by_id else None
    return GuideRevisionOut(
        number=revision.number,
        source=revision.source,
        digest=revision.digest,
        created_at=revision.created_at,
        approved_at=revision.approved_at,
        approved_by=approver.display_name if approver else None,
    )


def _guide_out(exam: Exam) -> GuideStateOut:
    db = object_session(exam)
    if db is None:  # pragma: no cover - every exam here was loaded through a session
        raise RuntimeError("exam is detached")
    state = guide_service.state_of(db, exam)
    return GuideStateOut(
        state=state.state,
        next_action=state.next_action,
        digest=state.pending.digest if state.pending else state.stored_digest,
        approved=_revision_out(state.approved),
        pending=_revision_out(state.pending),
        pending_scheme=MarkSchemeIn.model_validate(state.pending.content)
        if state.pending
        else None,
        follow_up_script_ids=state.follow_up,
    )


def _detail_out(exam: Exam) -> ExamDetailOut:
    return ExamDetailOut(
        **_summary_out(exam).model_dump(),
        questions=[
            QuestionOut(
                groups=[PointGroup.model_validate(g) for g in q.groups],
                id=q.id,
                label=q.label,
                prompt_text=q.prompt_text,
                max_marks=from_half_marks(q.max_half_marks),
                section=q.section,
                answer_space=q.answer_space,
                answer_lines=q.answer_lines,
                figure=q.figure_path.rsplit("/", 1)[-1] if q.figure_path else None,
                points=[
                    PointOut(
                        rules=PointRules.model_validate(p.rules),
                        id=p.id,
                        description=p.description,
                        marks=from_half_marks(p.half_marks),
                        alternatives=list(p.alternatives),
                    )
                    for p in q.points
                ],
            )
            for q in exam.questions
        ],
        validation=_report_out(exam_service.validation_of(exam)),
        guide=_guide_out(exam),
    )


@router.get("/subjects")
def list_subjects(user: CurrentUser) -> list[SubjectOut]:
    return [
        SubjectOut(code=s.code, name_en=s.names.en, name_fr=s.names.fr)
        for s in get_registry().for_curriculum(user.school.curriculum)
    ]


@router.get("/exams")
def list_exams(db: DbSession, user: CurrentUser) -> list[ExamSummaryOut]:
    exams = exam_service.list_exams(db, user)
    counts = script_status_counts(db, [e.id for e in exams])
    return [_summary_out(e, _script_counts(counts[e.id])) for e in exams]


@router.post("/exams", status_code=201)
def create_exam(data: ExamCreateIn, db: DbSession, user: CurrentUser) -> ExamDetailOut:
    exam = exam_service.create_exam(
        db,
        user,
        class_id=data.class_id,
        subject_code=data.subject_code,
        title=data.title,
        exam_date=data.exam_date,
    )
    db.refresh(exam)
    return _detail_out(exam)


@router.get("/exams/{exam_id}")
def get_exam(exam_id: int, db: DbSession, user: CurrentUser) -> ExamDetailOut:
    return _detail_out(exam_service.get_exam(db, user, exam_id))


@router.patch("/exams/{exam_id}")
def update_exam(
    exam_id: int, data: ExamUpdateIn, db: DbSession, user: CurrentUser
) -> ExamDetailOut:
    changes = {k: getattr(data, k) for k in data.model_fields_set}
    exam = exam_service.update_exam_details(db, user, exam_id, changes)
    db.flush()
    return _detail_out(exam)


@router.put("/exams/{exam_id}/mark-scheme")
def replace_mark_scheme(
    exam_id: int,
    data: MarkSchemeIn,
    db: DbSession,
    user: CurrentUser,
    source: Literal["editor", "upload", "generated"] = "editor",
) -> ExamDetailOut:
    """Save the draft guide. Never approves (V10-G2)."""
    exam, _ = exam_service.replace_mark_scheme(db, user, exam_id, data, source)
    db.flush()
    db.refresh(exam)
    return _detail_out(exam)


class ExamSettingsIn(ApiModel):
    show_scheme_to_students: bool


@router.put("/exams/{exam_id}/settings")
def update_settings(
    exam_id: int, body: ExamSettingsIn, db: DbSession, user: CurrentUser
) -> ExamDetailOut:
    """Settings that may change at any time, even after marking (they affect printing only)."""
    return _detail_out(exam_service.set_settings(db, user, exam_id, body.show_scheme_to_students))


class CommentModeIn(ApiModel):
    mode: Literal["off", "selective", "teacher_only"]


@router.put("/exams/{exam_id}/comment-mode")
def update_comment_mode(
    exam_id: int, body: CommentModeIn, db: DbSession, user: CurrentUser
) -> ExamDetailOut:
    """Comments on returned scripts: off, selective or the teacher's notes only."""
    exam = exam_service.set_comment_mode(db, user, exam_id, body.mode)
    db.flush()
    return _detail_out(exam)


@router.put("/exams/{exam_id}/status")
def set_status(exam_id: int, data: ExamStatusIn, db: DbSession, user: CurrentUser) -> ExamDetailOut:
    exam = exam_service.set_status(db, user, exam_id, data.status)
    db.flush()
    return _detail_out(exam)


class GuideApproveIn(ApiModel):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class GuideApprovalOut(ApiModel):
    exam: ExamDetailOut
    remarked_script_ids: list[int]
    follow_up_script_ids: list[int]
    adopted_decisions: int


@router.post("/exams/{exam_id}/guide/approve")
def approve_guide(
    exam_id: int, data: GuideApproveIn, db: DbSession, user: CurrentUser, settings: AppSettings
) -> GuideApprovalOut:
    """The teacher approves exactly the guide shown, identified by its digest."""
    result = guide_service.approve(
        db, user, exam_id, data.digest, max_attempts=settings.job_max_attempts
    )
    db.flush()
    db.refresh(result.exam)
    return GuideApprovalOut(
        exam=_detail_out(result.exam),
        remarked_script_ids=result.remarked,
        follow_up_script_ids=result.follow_up,
        adopted_decisions=result.adopted_decisions,
    )


@router.put("/exams/{exam_id}/guide/clarification")
def propose_clarification(
    exam_id: int, data: MarkSchemeIn, db: DbSession, user: CurrentUser
) -> ExamDetailOut:
    """Propose a change after scans exist. It needs its own approval; grading pauses."""
    guide_service.propose_clarification(db, user, exam_id, data)
    db.flush()
    return _detail_out(exam_service.get_exam(db, user, exam_id))


@router.delete("/exams/{exam_id}/guide/clarification")
def withdraw_clarification(exam_id: int, db: DbSession, user: CurrentUser) -> ExamDetailOut:
    exam = guide_service.withdraw_clarification(db, user, exam_id)
    db.flush()
    return _detail_out(exam)


@router.post("/scripts/{script_id}/guide/accept")
def accept_guide_follow_up(script_id: int, db: DbSession, user: CurrentUser) -> dict[str, bool]:
    """A teacher states that this script's confirmed marks stand under the approved guide."""
    guide_service.accept_follow_up(db, user, script_id)
    return {"ok": True}


@router.delete("/exams/{exam_id}", status_code=204)
def delete_exam(exam_id: int, db: DbSession, user: CurrentUser) -> None:
    exam_service.delete_exam(db, user, exam_id)


@router.post("/mark-scheme/import-preview")
async def import_preview(request: Request, user: CurrentUser) -> ImportPreviewOut:
    """Parse a CSV mark scheme sent as a raw text/csv body (D-020). Nothing is saved: the
    teacher reviews the result in the editor and saves it there."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in {"text/csv", "text/plain"}:
        raise ValidationFailedError("Send the file as text/csv", code="import.wrong_type")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_CSV_BYTES:
        raise ValidationFailedError(
            "File too large",
            code="import.too_large",
            issues=[Issue("import.too_large", params={"max_kb": MAX_CSV_BYTES // 1024})],
        )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_CSV_BYTES:
            break
    text = decode_csv(bytes(body))
    if isinstance(text, Issue):
        return ImportPreviewOut(scheme=None, issues=[IssueOut.of(text)], validation=None)
    result = parse_mark_scheme_csv(text)
    return ImportPreviewOut(
        scheme=result.scheme,
        issues=[IssueOut.of(i) for i in result.issues],
        validation=_report_out(validate_mark_scheme(result.scheme)) if result.scheme else None,
    )


class AutomaticMarkingIn(ApiModel):
    enabled: bool


@router.put("/exams/{exam_id}/automatic-marking")
def automatic_marking(
    exam_id: int, data: AutomaticMarkingIn, db: DbSession, user: CurrentUser
) -> ExamDetailOut:
    from app.services import audit

    exam = exam_service.get_exam(db, user, exam_id)
    old = exam.auto_start_marking
    exam.auto_start_marking = data.enabled
    if not data.enabled:
        exam.stack_policy = None
    if old != data.enabled:
        audit.record(
            db,
            actor=user,
            entity_type="exam",
            entity_id=exam.id,
            action="automatic_marking_setting",
            old_value=old,
            new_value=data.enabled,
        )
    return _detail_out(exam)
