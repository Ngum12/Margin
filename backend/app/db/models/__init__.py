"""All ORM models. Import from here so every table is registered on ``Base.metadata``."""

from app.db.models.accounts import Language, LoginAttempt, Role, School, User, UserSession
from app.db.models.ai import (
    ErrorCategory,
    Job,
    JobStatus,
    JobType,
    MarkDecision,
    ModelCall,
    ModelRole,
    ModelVersion,
    QuestionComment,
    ReviewSession,
    Transcription,
    TranscriptionSource,
    WorkerHeartbeat,
)
from app.db.models.answer_sheets import AnswerSheet, PaperBox
from app.db.models.audit import AuditEvent
from app.db.models.budget import ProviderBudget, ProviderReply, ProviderRequest
from app.db.models.classes import SchoolClass, Student
from app.db.models.exams import Exam, ExamStatus, MarkSchemePoint, Question
from app.db.models.exports import Export, ExportKind, ExportStatus
from app.db.models.guide import GuideRevision
from app.db.models.hardware import ExamAbsence, Hardware, IntakePage, PrintJob, ScanBatch
from app.db.models.portal import RemarkRequest, StudentAccount, StudentLoginAttempt, StudentSession
from app.db.models.roster import RosterImport
from app.db.models.scans import (
    CoverSheet,
    Page,
    PageState,
    Script,
    ScriptStatus,
    UnassignedReason,
    Upload,
    UploadStatus,
)
from app.db.models.scheme_documents import SchemeDocument, SchemeLibrary

__all__ = [
    "AnswerSheet",
    "AuditEvent",
    "CoverSheet",
    "ErrorCategory",
    "Exam",
    "ExamAbsence",
    "ExamStatus",
    "Export",
    "ExportKind",
    "ExportStatus",
    "GuideRevision",
    "Hardware",
    "IntakePage",
    "Job",
    "JobStatus",
    "JobType",
    "Language",
    "LoginAttempt",
    "MarkDecision",
    "MarkSchemePoint",
    "ModelCall",
    "ModelRole",
    "ModelVersion",
    "Page",
    "PageState",
    "PaperBox",
    "PrintJob",
    "ProviderBudget",
    "ProviderReply",
    "ProviderRequest",
    "Question",
    "QuestionComment",
    "RemarkRequest",
    "ReviewSession",
    "Role",
    "RosterImport",
    "ScanBatch",
    "SchemeDocument",
    "SchemeLibrary",
    "School",
    "SchoolClass",
    "Script",
    "ScriptStatus",
    "Student",
    "StudentAccount",
    "StudentLoginAttempt",
    "StudentSession",
    "Transcription",
    "TranscriptionSource",
    "UnassignedReason",
    "Upload",
    "UploadStatus",
    "User",
    "UserSession",
    "WorkerHeartbeat",
]
