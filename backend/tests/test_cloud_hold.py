"""Cloud marking that must wait (v10.2): the amount runs out, an administrator pauses, the key is
refused, the connection breaks or the process restarts in the middle of a stack.

Real app, issued paper, scans, worker and ledger in the live scope. The two provider transports
are fakes (tests/test_v101_continuation.py): replies are SIMULATED and nothing is paid."""

from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    Job,
    JobStatus,
    MarkDecision,
    ProviderBudget,
    ProviderReply,
    ScriptStatus,
)
from app.services import budget, jobs
from app.worker.runner import Worker
from tests.conftest import World
from tests.factories import ApiUser, Factory
from tests.test_cloud_spending import CEILING, authorise, live, pool, rows
from tests.test_v101_continuation import TWO, World101


class Paid(World101):
    """One complete script whose every simulated reply costs exactly its reservation."""

    fail_at: dict[int, Any]

    def reply(self, body: dict[str, Any]) -> dict[str, Any]:
        out = super().reply(body)
        out["usage"] = {"input_tokens": 40_000, "output_tokens": 2048}
        event = self.fail_at.pop(len(self.requests), None)
        if event:
            event()
        return out


@pytest.fixture
def paid(app: FastAPI, world: World, factory: Factory, tmp_path: Any) -> Paid:
    w = Paid(app, world, factory, tmp_path)
    w.fail_at = {}
    return w


def start(w: Paid, settings: Settings, requests: int) -> ApiUser:
    """Authorise exactly ``requests`` reservations, then scan and mark one script."""
    cloud = live(settings)
    w.app.state.settings = cloud
    admin = ApiUser(w.app, "admin")
    budget.set_limits(cloud, budget.CLOUD, requests=1000, usd=requests * CEILING / 1e6)
    w.run(cloud, w.pile(who={TWO}, continuation=False), "stack.pdf")
    return admin


def again(w: Paid, settings: Settings, name: str = "none.pdf") -> None:
    """The worker keeps running. An empty delivery: only waiting jobs are due."""
    with patch("tests.test_v101_continuation._ingest"):
        w.run(live(settings), b"", name)


def mark_job(w: Paid) -> Job:
    with w.app.state.sessionmaker() as db:
        job: Job = db.scalars(select(Job).where(Job.idempotency_key.startswith("mark:"))).one()
        return job


def expect_waiting(w: Paid, code: str) -> None:
    script, _ = w.script(TWO)
    assert script.status == ScriptStatus.TRANSCRIBED  # not failed, not confirmed
    assert script.manual_reason is None
    job = mark_job(w)
    assert (job.status, job.attempts) == (JobStatus.QUEUED, 0)
    assert job.last_error == f"cloud_held: {code}"
    with w.app.state.sessionmaker() as db:
        # Whatever is stored is a finished question with full marks; nothing became a zero.
        assert all(d.proposed_half_marks for d in db.scalars(select(MarkDecision)))
    board = w.alice.get(w.base + "/stack").json()
    assert board["cloud_held"] == 1
    assert board["counts"]["failed"] == 0
    assert w.alice.get(w.base + "/ai-status").json()["jobs_held"] == 1


def expect_finished(w: Paid, unlimited: int, extra: int = 0) -> None:
    script, finals = w.script(TWO)
    assert script.status == ScriptStatus.CONFIRMED
    assert all(finals.values())
    # Every reading was bought once, however often the work was interrupted.
    assert len(w.requests) == unlimited + extra
    with w.app.state.sessionmaker() as db:
        assert db.scalars(select(ProviderReply)).all() == []  # kept only while unfinished


UNLIMITED = 7  # two readings for each text question, three for the drawing


def test_the_reference_run_needs_seven_requests(paid: Paid, settings: Settings) -> None:
    start(paid, settings, 100)
    expect_finished(paid, UNLIMITED)
    assert pool(paid.app).usd_micros_spent == UNLIMITED * CEILING
    assert pool(paid.app).usd_micros_reserved == 0
    decisions = [d for d in rows(paid.app) if d.status == "settled" and d.scope == "cloud"]
    assert {d.provenance for d in decisions} == {"live"}


@pytest.mark.parametrize("affordable", [1, 2, 4])
def test_running_out_of_money_waits_and_resumes_without_paying_twice(
    paid: Paid, settings: Settings, affordable: int
) -> None:
    admin = start(paid, settings, affordable)
    assert len(paid.requests) == affordable
    expect_waiting(paid, "budget_exhausted")
    assert pool(paid.app).usd_micros_spent <= pool(paid.app).usd_micros_limit
    assert admin.get("/api/cloud").json()["waiting_jobs"] == 1
    again(paid, settings)  # waiting costs nothing and changes nothing
    assert len(paid.requests) == affordable
    shown = admin.get("/api/cloud").json()
    assert shown["state"] == "budget_exhausted"
    assert authorise(admin, "5", expected=f"{shown['limit']:.6f}").status_code == 422
    # The dashboard works in cents; bring the test's exact amount to one first.
    budget.set_limits(live(settings), budget.CLOUD, requests=1000, usd=0.01 * (affordable * 10))
    raised = authorise(admin, "5", expected=f"{affordable / 10:.2f}")
    assert raised.status_code == 200, raised.text
    again(paid, settings)
    expect_finished(paid, UNLIMITED)


def test_a_pause_in_the_middle_of_a_question_resumes_where_it_stopped(
    paid: Paid, settings: Settings
) -> None:
    def pause() -> None:
        with paid.app.state.sessionmaker() as db:
            db.execute(update(ProviderBudget).values(paused=True))
            db.commit()

    paid.fail_at = {3: pause}  # after the first reading of a question
    admin = start(paid, settings, 100)
    assert len(paid.requests) == 3  # the request already sent finished and was kept
    expect_waiting(paid, "cloud_paused")
    state = paid.alice.get("/api/system/status").json()
    assert state["cloud_state"] == "cloud_paused"
    assert admin.put("/api/cloud/pause", json={"paused": False}).status_code == 200
    again(paid, settings)
    expect_finished(paid, UNLIMITED)


def test_a_broken_connection_keeps_earlier_readings_and_counts_the_lost_one(
    paid: Paid, settings: Settings
) -> None:
    def cut() -> None:
        raise ConnectionResetError

    paid.fail_at = {4: cut}  # the reply to the fourth request is lost
    start(paid, settings, 100)
    script, _ = paid.script(TWO)
    assert script.status == ScriptStatus.TRANSCRIBED
    job = mark_job(paid)
    assert (job.status, job.attempts) == (JobStatus.QUEUED, 1)  # an ordinary retry
    assert pool(paid.app).usd_micros_reserved == CEILING  # possibly billed: still counted
    with paid.app.state.sessionmaker() as db:
        db.execute(update(Job).values(run_after=utcnow()))
        db.commit()
    again(paid, settings)
    expect_finished(paid, UNLIMITED, extra=1)
    assert pool(paid.app).usd_micros_reserved == CEILING


def test_a_refused_key_waits_instead_of_failing_the_script(paid: Paid, settings: Settings) -> None:
    with patch("app.ai.openai_client.OpenAIClient._request") as send:
        send.side_effect = budget.CloudHoldError("openai_http_401", budget.CREDENTIAL_SECONDS)
        start(paid, settings, 100)
    expect_waiting(paid, "openai_http_401")
    assert pool(paid.app).usd_micros_spent == 0


def test_a_restart_looks_at_waiting_work_again(paid: Paid, settings: Settings) -> None:
    start(paid, settings, 2)
    expect_waiting(paid, "budget_exhausted")
    assert mark_job(paid).run_after > utcnow()
    budget.set_limits(live(settings), budget.CLOUD, requests=1000, usd=5)
    budget._engines.clear()  # a new process
    Worker(paid.app.state.sessionmaker, live(settings))._resume_cloud()
    assert mark_job(paid).run_after <= utcnow()
    again(paid, settings)
    expect_finished(paid, UNLIMITED)


def test_waiting_never_uses_up_attempts(paid: Paid, settings: Settings) -> None:
    start(paid, settings, 1)
    for _ in range(settings.job_max_attempts + 2):
        with paid.app.state.sessionmaker() as db:
            assert jobs.release_held(db) == 1
            db.commit()
        again(paid, settings)
    expect_waiting(paid, "budget_exhausted")
    assert len(paid.requests) == 1
