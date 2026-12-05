from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint, event, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime
from app.db.models.accounts import User


class SchoolClass(IdMixin, TimestampMixin, Base):
    """A teaching group. Named ``school_class`` because ``class`` is reserved in Python."""

    __tablename__ = "school_class"
    __table_args__ = (UniqueConstraint("school_id", "name", "academic_year"),)

    school_id: Mapped[int] = mapped_column(ForeignKey("school.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    academic_year: Mapped[str] = mapped_column(String(20))
    teacher_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)

    teacher: Mapped[User] = relationship()


class Student(IdMixin, TimestampMixin, Base):
    __tablename__ = "student"
    __table_args__ = (
        UniqueConstraint("school_id", "code"),
        UniqueConstraint("school_id", "candidate_number"),
    )

    school_id: Mapped[int] = mapped_column(ForeignKey("school.id"), index=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("school_class.id"), index=True)
    # Pseudonymous code printed on cover sheets and the only identifier models ever see.
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    register_position: Mapped[int] = mapped_column(Integer, default=0)
    code: Mapped[str] = mapped_column(String(16))
    # Permanent candidate number within the school, written by the student on photocopied
    # question papers with a check digit (app.sheets.candidate). Never sent to a model as
    # identity: it is read from the masked strip only to find the student locally.
    candidate_number: Mapped[int] = mapped_column(Integer)
    # Optional real name. Local database only: never sent to a model, never logged.
    display_name: Mapped[str | None] = mapped_column(String(200))
    training_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_recorded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consent_recorded_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))

    school_class: Mapped[SchoolClass] = relationship()


@event.listens_for(Session, "before_flush")
def _assign_candidate_numbers(session: Session, _context: Any, _instances: Any) -> None:
    """Give every new student the next free candidate number in their school, whichever code
    path created them. Numbers are never reused or changed (a student keeps theirs)."""
    new = [s for s in session.new if isinstance(s, Student) and s.candidate_number is None]
    if not new:
        return
    next_by_school: dict[int, int] = {}
    for student in new:
        if student.school_id not in next_by_school:
            with session.no_autoflush:
                highest = session.scalar(
                    select(func.max(Student.candidate_number)).where(
                        Student.school_id == student.school_id
                    )
                )
            next_by_school[student.school_id] = (highest or 0) + 1
        student.candidate_number = next_by_school[student.school_id]
        next_by_school[student.school_id] += 1
