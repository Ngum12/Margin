"""Automatic eligibility checks; the durable queue remains the only work scheduler."""

import logging

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import Exam, ExamStatus, Job, JobType, PageState, Script, ScriptStatus
from app.services import audit, jobs
from app.services.ai_marking import transcribe_key
from app.services.answer_sheets import readiness


def eligible(db: Session, exam: Exam, script: Script) -> bool:
    if (
        exam.status in (ExamStatus.DRAFT, ExamStatus.COMPLETED)
        or exam.released_at
        or script.manual_reason
    ):
        return False
    from app.services.guide import usable_revision_id

    if usable_revision_id(db, exam) is None:
        return False  # a stack never stands in for the teacher's guide approval (V10-G2)
    pages = [p for p in script.pages if p.state == PageState.ASSIGNED and not p.is_cover]
    if not pages:
        return False
    missing, problems = readiness(db, exam.id, script.student_id, marking=True)
    if missing or problems:
        return False
    # Per-page QR fixes orientation. Plain cover-sheet answers still need the teacher's check.
    return exam.pages_checked_at is not None or all(p.answer_sheet_id is not None for p in pages)


def tick(factory: sessionmaker[Session], settings: Settings) -> int:
    queued = 0
    with factory() as db:
        candidates = db.scalars(
            select(Script)
            .join(Exam)
            .where(Exam.auto_start_marking.is_(True), Script.status == ScriptStatus.WAITING)
        )
        for script in candidates:
            try:
                with db.begin_nested():
                    exam = db.get_one(Exam, script.exam_id)
                    if not eligible(db, exam, script):
                        continue
                    if db.scalar(
                        select(Job.id).where(Job.idempotency_key == transcribe_key(script.id))
                    ):
                        continue
                    job = jobs.enqueue(
                        db,
                        JobType.TRANSCRIBE_SCRIPT,
                        {"script_id": script.id},
                        transcribe_key(script.id),
                        max_attempts=settings.job_max_attempts,
                    )
                    if exam.status == ExamStatus.READY:
                        exam.status = ExamStatus.MARKING
                        audit.record(
                            db,
                            actor=None,
                            entity_type="exam",
                            entity_id=exam.id,
                            action="automatic_marking_started",
                        )
                if job.attempts == 0:
                    queued += 1
            except SQLAlchemyError:
                # Database faults need a clean transaction on the next poll.
                raise
            except Exception:
                logging.getLogger(__name__).exception("Intake held for script %s", script.id)
                script.manual_reason = "ai.intake_check"
                audit.record(
                    db,
                    actor=None,
                    entity_type="script",
                    entity_id=script.id,
                    action="intake_check_failed",
                )
        db.commit()
    # v10.1 (G-D02-1): link waiting continuations and re-decide scripts whose pending
    # evidence is now complete. Not counted as queued reads (the return value's meaning).
    with factory() as db:
        from app.services import continuation

        continuation.revisit(db, settings)
        db.commit()
    return queued
