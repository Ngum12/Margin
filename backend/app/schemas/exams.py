from datetime import date, datetime

from pydantic import Field

from app.db.models import ExamStatus
from app.schemas.common import ApiModel, IssueOut, RequiredShortText
from app.schemas.mark_scheme import MarkSchemeIn, PointGroup, PointRules


class ExamCreateIn(ApiModel):
    class_id: int
    subject_code: RequiredShortText
    title: RequiredShortText
    exam_date: date | None = None


class ExamUpdateIn(ApiModel):
    subject_code: RequiredShortText | None = None
    title: RequiredShortText | None = None
    exam_date: date | None = None


class ExamStatusIn(ApiModel):
    status: ExamStatus


class ScriptCounts(ApiModel):
    waiting: int = 0
    ai_marked: int = 0
    confirmed: int = 0


class ExamSummaryOut(ApiModel):
    id: int
    class_id: int
    class_name: str
    subject_code: str
    title: str
    exam_date: date | None
    status: ExamStatus
    question_count: int
    total_marks: int | float
    scripts: ScriptCounts
    updated_at: datetime
    auto_start_marking: bool = True
    show_scheme_to_students: bool
    comment_mode: str = "selective"


class PointOut(ApiModel):
    rules: PointRules = Field(default_factory=PointRules)
    id: int
    description: str
    marks: int | float
    alternatives: list[str]


class QuestionOut(ApiModel):
    groups: list[PointGroup] = Field(default_factory=list)
    id: int
    label: str
    prompt_text: str
    max_marks: int | float
    points: list[PointOut]
    section: str = ""
    answer_space: str = "lines"
    answer_lines: int = 6
    figure: str | None = None


class ValidationReportOut(ApiModel):
    blocking: list[IssueOut]
    readiness: list[IssueOut]
    notices: list[IssueOut]
    is_ready: bool


class GuideRevisionOut(ApiModel):
    number: int
    source: str
    digest: str
    created_at: datetime
    approved_at: datetime | None
    approved_by: str | None


class GuideStateOut(ApiModel):
    """Whether grading may use the guide, and what the teacher must do next (V10-G1)."""

    state: str  # draft, approved, clarification_pending, changed, legacy_unapproved
    next_action: str  # approve, approve_clarification, follow_up, none
    digest: str  # of the guide stored now, exactly as shown: approval must send it back
    approved: GuideRevisionOut | None
    pending: GuideRevisionOut | None
    pending_scheme: MarkSchemeIn | None
    follow_up_script_ids: list[int]


class ExamDetailOut(ExamSummaryOut):
    questions: list[QuestionOut]
    validation: ValidationReportOut
    guide: GuideStateOut


class ImportPreviewOut(ApiModel):
    scheme: MarkSchemeIn | None
    issues: list[IssueOut]
    validation: ValidationReportOut | None


class SubjectOut(ApiModel):
    code: str
    name_en: str
    name_fr: str
