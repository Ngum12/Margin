"""Paid replies of a question that is not finished yet (v10.2).

A question needs several independent readings. If the budget runs out, cloud marking is paused
or the process dies between two of them, the readings already received are stored here and used
again when the job resumes, so nothing is paid for twice. This changes no reading and no
decision: a kept reply is used only for the identical request (same prompt, guide, images,
model and schema) at the same position in the same marking run. Independence is unchanged,
because the second reading never matches the first one's position.

Rows live only until the question's decisions are stored. They hold model output about the
answer, like ``MarkDecision.evidence``; never a key, a name or an image."""

import hashlib
import json
import logging
import threading
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import ProviderReply
from app.services import budget

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Slot:
    purpose: str
    ordinal: int
    request_hash: str


class Replies:
    """The kept replies of one question in one marking run. Shared by its reader threads."""

    def __init__(self, settings: Settings, script_id: int, run_key: str, question_id: int) -> None:
        self._settings = settings
        self._script_id, self._run_key, self._question_id = script_id, run_key, question_id
        self._lock = threading.Lock()
        self._asked: Counter[str] = Counter()

    def slot(self, body: dict[str, Any]) -> Slot:
        purpose = str((budget.CALL.get() or {}).get("purpose") or "unlabelled")[:40]
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        with self._lock:
            self._asked[purpose] += 1
            return Slot(purpose, self._asked[purpose], digest)

    def _where(self, slot: Slot) -> Any:
        return (
            ProviderReply.run_key == self._run_key,
            ProviderReply.question_id == self._question_id,
            ProviderReply.purpose == slot.purpose,
            ProviderReply.ordinal == slot.ordinal,
        )

    def find(self, slot: Slot) -> ProviderReply | None:
        with budget.session(self._settings) as db:
            return db.scalar(
                select(ProviderReply).where(
                    *self._where(slot), ProviderReply.request_hash == slot.request_hash
                )
            )

    def keep(self, slot: Slot, version: str, reply: str) -> None:
        """Best effort: failing to keep a copy must never lose the reply itself."""
        try:
            with budget.session(self._settings) as db:
                db.execute(delete(ProviderReply).where(*self._where(slot)))
                db.add(
                    ProviderReply(
                        script_id=self._script_id,
                        run_key=self._run_key,
                        question_id=self._question_id,
                        purpose=slot.purpose,
                        ordinal=slot.ordinal,
                        request_hash=slot.request_hash,
                        model_version=version[:100],
                        reply=reply,
                    )
                )
                db.commit()
        except SQLAlchemyError as exc:
            logger.warning("A paid reply could not be kept (%s)", type(exc).__name__)


def forget(db: Session, script_id: int, question_id: int | None = None) -> None:
    """Delete the kept replies in the caller's transaction (with the question's checkpoint)."""
    query = delete(ProviderReply).where(ProviderReply.script_id == script_id)
    if question_id is not None:
        query = query.where(ProviderReply.question_id == question_id)
    db.execute(query.execution_options(synchronize_session=False))
