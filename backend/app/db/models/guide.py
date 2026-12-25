"""Immutable marking-guide revisions and the teacher approval bound to one of them (V10-G1)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.clock import utcnow
from app.db.base import Base, IdMixin, UTCDateTime


class GuideRevision(IdMixin, Base):
    """One exact guide as the teacher saw it. Content and digest never change once written; a
    later change is a new revision. Approval is recorded only by an explicit teacher action."""

    __tablename__ = "guide_revision"
    __table_args__ = (UniqueConstraint("exam_id", "number"),)

    exam_id: Mapped[int] = mapped_column(ForeignKey("exam.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    # editor, upload, generated, clarification or legacy: where the content came from.
    source: Mapped[str] = mapped_column(String(20))
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Set when a newer revision is approved or a pending draft is withdrawn.
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
