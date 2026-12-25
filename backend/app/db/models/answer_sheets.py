from datetime import datetime

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.clock import utcnow
from app.db.base import Base, IdMixin, UTCDateTime


class AnswerSheet(IdMixin, Base):
    """One random token per physical page; spare tokens have no student until confirmed.

    Layouts: ``answer`` and ``labels`` (blank named sheets and stickers); ``paper`` (a named
    question-paper page, or a student's copy of a master page, never printed); ``master`` (one
    photocopy master page per exam page, no student: the candidate number says whose it is).
    """

    __tablename__ = "answer_sheet"

    exam_id: Mapped[int] = mapped_column(ForeignKey("exam.id"), index=True)
    student_id: Mapped[int | None] = mapped_column(ForeignKey("student.id"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    layout: Mapped[str] = mapped_column(String(16), default="answer")
    token: Mapped[str] = mapped_column(String(32), unique=True)
    spare: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # v10.1 (G-D02-1): for a spare placed as a continuation, the question ids whose answer it
    # continues. Its body is read with those questions only; null for every other sheet.
    continues: Mapped[list[int] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class PaperBox(IdMixin, Base):
    """Where an answer box sits on a printed question-paper page, in millimetres from the
    page's top-left corner. Recorded when the paper is issued; used to read box by box."""

    __tablename__ = "paper_box"

    exam_id: Mapped[int] = mapped_column(ForeignKey("exam.id", ondelete="CASCADE"), index=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("question.id", ondelete="CASCADE"))
    page_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))
    x_mm: Mapped[float] = mapped_column(Float)
    y_mm: Mapped[float] = mapped_column(Float)
    width_mm: Mapped[float] = mapped_column(Float)
    height_mm: Mapped[float] = mapped_column(Float)
