"""v10.2 (D02 R3) dashboard: the stack board sends every fact the headline state is derived from
(frontend/src/exam/stackState.ts; its EN/FR states are tested with vitest). Real app, issued paper
and the v10.1 continuation world with simulated provider transports."""

import re
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.config import Settings
from app.db.models import Job, JobStatus, JobType, Script, ScriptStatus
from app.services import jobs
from app.services.ai_marking import mark_key
from tests.test_v101_continuation import ONE, TWO
from tests.test_v102_identity import Numbered, numbered  # noqa: F401 (fixture)

ROOT = Path(__file__).resolve().parents[2]
HEADLINE = ROOT / "frontend" / "src" / "exam" / "stackState.ts"
APP = ROOT / "backend" / "app"


def _board(w: Numbered) -> dict[str, Any]:
    response = w.alice.get(f"/api/exams/{w.exam_id}/stack")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    for field in ("counts", "mode", "flags", "inbox", "unplaced", "reverse_checks", "guide"):
        assert field in body, field
    for field in ("received", "processing", "ready", "failed"):
        assert isinstance(body["counts"][field], int), field
    return body


def test_every_pen_hold_the_server_can_send_is_known_to_the_headline() -> None:
    source = HEADLINE.read_text(encoding="utf-8")
    block = source[source.index("const penReasons") : source.index("]);")]
    headline = set(re.findall(r'"(pen[A-Za-z]+)"', block))
    server = {
        code
        for path in APP.rglob("*.py")
        for code in re.findall(r'"(pen[A-Z][A-Za-z]+)"', path.read_text(encoding="utf-8"))
    }
    # penFailed is a failure, counted in counts.failed; every other pen hold blocks the pen.
    assert "penFailed" in server
    assert server - {"penFailed"} <= headline
    assert "penFailed" not in headline


def test_a_waiting_continuation_shows_as_a_page_to_place(
    numbered: Numbered,  # noqa: F811
    settings: Settings,
) -> None:
    numbered.number = ""  # unreadable: the teacher must place it
    numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    board = _board(numbered)
    one, _ = numbered.script(ONE)
    assert one.status == ScriptStatus.AI_MARKED
    held = {f["id"]: f["reason"] for f in board["flags"]}
    assert one.id in held
    assert board["inbox"] + board["unplaced"] >= 1  # headline: teacher action needed
    assert board["counts"]["failed"] == 0


def test_a_self_linked_continuation_leaves_grading_complete(
    numbered: Numbered,  # noqa: F811
    settings: Settings,
) -> None:
    numbered.name_read = ""
    numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    board = _board(numbered)
    c = board["counts"]
    assert board["flags"] == []
    assert board["inbox"] == board["unplaced"] == board["reverse_checks"] == 0
    assert board["guide"]["scripts"] == []
    assert c["received"] == c["ready"] == 2
    assert c["processing"] == c["failed"] == 0


def test_exhausted_retries_show_as_a_failure(
    numbered: Numbered,  # noqa: F811
    settings: Settings,
) -> None:
    numbered.number = ""
    numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, _ = numbered.script(ONE)
    with numbered.app.state.sessionmaker() as db:
        job = jobs.enqueue(
            db, JobType.MARK_SCRIPT, {"script_id": one.id}, mark_key(one.id), max_attempts=1
        )
        job.status = JobStatus.FAILED
        job.last_error = "model_unavailable: simulated"
        db.commit()
        assert db.scalars(select(Job).where(Job.status == JobStatus.FAILED)).all()
        assert db.get_one(Script, one.id).status != ScriptStatus.CONFIRMED
    board = _board(numbered)
    assert board["counts"]["failed"] >= 1
    assert {"id": one.id, "reason": "failed"}.items() <= next(
        f for f in board["flags"] if f["id"] == one.id
    ).items()
