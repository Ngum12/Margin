"""v10.2 (D02 R3) ledger paths: every provider request is recorded exactly once, before it is
sent, and settled. Simulated transports only (patched HTTPS, a fake loopback Ollama); nothing
leaves the machine and nothing is billed. Reconciles the R2 shape: paid cloud reads equal cloud
POSTs, local reads equal local chats, and metadata probes are recorded and never billed."""

from collections import Counter
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.config import Settings
from app.db.models import ProviderRequest, Student
from app.services import budget
from app.sheets.candidate import format_number
from tests.conftest import World
from tests.factories import Factory
from tests.test_v101_continuation import ONE, TWO
from tests.test_v102_identity import Numbered

LOCAL = {"candidate_read", "spare_name_read", "local_transcribe", "local_mark"}
METADATA = {"model_metadata", "metadata_probe"}


class Counted(Numbered):
    local_calls = 0

    def local(self, body: dict[str, Any]) -> str:
        self.local_calls += 1
        return super().local(body)


@pytest.fixture
def counted(app: FastAPI, world: World, factory: Factory, tmp_path: Any) -> Counted:
    w = Counted(app, world, factory, tmp_path)
    with app.state.sessionmaker() as db:
        one = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        w.number = format_number(one.candidate_number)
    w.name_read = ""
    return w


def _rows(w: Numbered) -> list[ProviderRequest]:
    with w.app.state.sessionmaker() as db:
        rows = list(db.scalars(select(ProviderRequest)))
        for r in rows:
            db.expunge(r)
        return rows


def _check(w: Counted, rows: list[ProviderRequest]) -> Counter[str]:
    purposes = Counter(r.purpose for r in rows)
    paid = [r for r in rows if r.purpose not in LOCAL | METADATA]
    local = [r for r in rows if r.purpose in LOCAL]
    assert paid, purposes
    assert len(paid) == len(w.requests), purposes  # one row per cloud POST, no more, no less
    assert len(local) == w.local_calls, purposes
    assert all(r.status == "settled" for r in paid + local), Counter(r.status for r in rows)
    keys = Counter((r.run_key, r.purpose, r.script_id, r.question_id, r.attempt) for r in paid)
    assert max(keys.values()) == 1, [k for k, n in keys.items() if n > 1]
    # Each path carries its own label (the test world patches HTTPS; nothing is sent).
    settings = w.app.state.settings
    assert {r.scope for r in paid} == {budget.scope_for(settings, cloud=True)}
    assert {r.scope for r in local} == {budget.scope_for(settings, cloud=False)}
    assert {r.provenance for r in paid} == {budget.provenance(settings, cloud=True)}
    return purposes


def test_a_marked_stack_records_each_request_once(counted: Counted, settings: Settings) -> None:
    w = counted
    w.run(settings, w.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    purposes = _check(w, _rows(w))
    assert purposes["candidate_read"] >= 1  # the continuation's local read is ledgered too


def test_a_rescanned_pile_adds_no_unrecorded_request(counted: Counted, settings: Settings) -> None:
    w = counted
    pile = w.pile(who={ONE, TWO}, continuation=True)
    w.run(settings, pile, "stack.pdf")
    first = len(_rows(w))
    w.run(settings, pile, "stack-again.pdf")
    rows = _rows(w)
    _check(w, rows)
    assert len(rows) >= first
