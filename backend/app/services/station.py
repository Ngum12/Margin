"""Teacher dashboard. Never enumerate another teacher's pen runs."""

from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Exam, Hardware, Script, ScriptStatus, User
from app.db.models.hardware import PenRun
from app.services.access import visible_exams
from app.services.system_status import worker_online


def overview(db: Session, actor: User, settings: Settings) -> dict[str, Any]:
    hardware = db.scalar(select(Hardware).where(Hardware.school_id == actor.school_id))
    visible = visible_exams(actor).with_only_columns(Exam.id)
    rows = db.execute(
        select(Exam.id, Exam.title, Script.id, PenRun.reason)
        .outerjoin(
            Script,
            and_(
                Script.exam_id == Exam.id,
                Script.status == ScriptStatus.CONFIRMED,
                Script.confirmed_at.is_not(None),
            ),
        )
        .outerjoin(
            PenRun, and_(Script.id == PenRun.script_id, Script.confirmed_at == PenRun.confirmed_at)
        )
        .where(
            Exam.id.in_(visible),
            Exam.stack_policy["mode"].as_string() == "f100c1",
            Exam.released_at.is_(None),
        )
        .order_by(Exam.id.desc())
    )
    queues: dict[int, dict[str, Any]] = {}
    for eid, title, sid, reason in rows:
        row = queues.setdefault(
            eid, {"exam_id": eid, "title": title, "done": 0, "held": 0, "queued": 0}
        )
        if sid is not None:
            key = "queued" if reason is None else "held" if reason else "done"
            row[key] += 1
    return {
        "worker": worker_online(db),
        "local": settings.ai_backend == "ollama",
        "inbox": bool(hardware and hardware.inbox_enabled),
        "printer": bool(hardware and hardware.printer_uri),
        "physical_pen": False,
        "queues": list(queues.values()),
    }
