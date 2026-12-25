"""v10.2 (D02 R3) mixed queue under faults: 104 virtual scripts by default (mock marker; no network,
no model, no ink). MARGIN_V102_FAULT_SCRIPTS changes the count (at least 13).

Faults, all in one queue:
- delayed scans: a third of the scripts arrive after marking has started;
- a restart: a job left running by a worker that stopped heartbeating;
- transient outages: some marking calls fail once and are retried after their back-off;
- retry exhaustion: one script's marking always fails;
- duplicate jobs: the same job enqueued again and a second exam-wide re-mark request;
- lost acknowledgements: finished jobs delivered again;
- concurrent re-grades: two re-mark requests for one script, and a re-mark after a teacher's
  override.

Invariants: one decision per criterion of every current run, every run on the approved
revision, no unknown turned into zero, the exhausted script reported as failed and never
confirmed, and nothing left queued or running.
"""

import os
from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.types import ModelUnavailableError
from app.clock import utcnow
from app.db.models import Exam, Job, JobStatus, JobType, MarkDecision, Script, ScriptStatus
from app.services import jobs
from app.worker.handlers import HANDLERS
from app.worker.runner import Worker
from tests.conftest import World
from tests.factories import ApiUser, Factory, approve_guide, start_ai, upload_pdf
from tests.scan_builder import ScanBuilder, answer_page, render_pdf_pages
from tests.test_guide_contract import _draft, _scripts

SCRIPTS = max(13, int(os.environ.get("MARGIN_V102_FAULT_SCRIPTS", "104")))


def _drain(app: FastAPI, db: Session) -> None:
    for _ in range(20):
        Worker(app.state.sessionmaker, app.state.settings).run_until_idle()
        db.expire_all()
        waiting = list(db.scalars(select(Job).where(Job.status == JobStatus.QUEUED)))
        if not waiting:
            return
        for job in waiting:
            job.run_after = utcnow() - timedelta(seconds=1)
        db.commit()
    raise AssertionError("jobs never settled")


def _rows(db: Session, script: Script) -> list[MarkDecision]:
    return list(
        db.scalars(
            select(MarkDecision).where(
                MarkDecision.script_id == script.id, MarkDecision.ai_run == script.ai_run
            )
        )
    )


def _upload(alice: ApiUser, exam_id: int, covers: list[Any], indexes: range) -> None:
    scan = ScanBuilder()
    for i in indexes:
        scan.add(covers[i]).add(answer_page(2 * i)).add(answer_page(2 * i + 1))
    upload_pdf(alice, exam_id, scan.build(), filename=f"batch-{indexes.start}.pdf")


def test_a_mixed_queue_of_one_hundred_scripts_keeps_every_invariant(
    app: FastAPI,
    world: World,
    factory: Factory,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = ApiUser(app, "alice")
    for i in range(SCRIPTS):
        factory.student(world.class_a, f"Q{i:05d}")
    exam_id = _draft(alice, world.class_a.id)
    approve_guide(alice, exam_id)
    alice.post(f"/api/exams/{exam_id}/cover-sheets")
    covers = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/cover-sheets.pdf").content)
    assert len(covers) == SCRIPTS
    first = (2 * SCRIPTS) // 3
    _upload(alice, exam_id, covers, range(first))

    original = HANDLERS[JobType.MARK_SCRIPT]
    attempts: Counter[int] = Counter()
    outages: list[int] = []
    exhausted: list[int] = []

    def faulty(factory_: Any, settings: Any, payload: dict[str, Any]) -> None:
        sid = int(payload["script_id"])
        attempts[sid] += 1
        if not exhausted:
            exhausted.append(sid)  # the first script marked never succeeds
        if sid == exhausted[0]:
            raise ModelUnavailableError("simulated_persistent_outage")
        if sid % 9 == 4 and attempts[sid] == 1:
            outages.append(sid)
            raise ModelUnavailableError("simulated_outage")
        original(factory_, settings, payload)

    monkeypatch.setitem(HANDLERS, JobType.MARK_SCRIPT, faulty)
    assert start_ai(alice, exam_id).status_code == 202

    # A restart: one queued job is left "running" by a worker that stopped heartbeating.
    job = db.scalars(select(Job).where(Job.status == JobStatus.QUEUED).order_by(Job.id)).first()
    assert job is not None
    job.status = JobStatus.RUNNING
    job.locked_by = "stopped-worker"
    job.heartbeat_at = utcnow() - timedelta(hours=1)
    db.commit()
    Worker(app.state.sessionmaker, app.state.settings).recover()
    db.expire_all()
    assert db.get_one(Job, job.id).status == JobStatus.QUEUED

    # Duplicate jobs: the same key again, and a second exam-wide request.
    with app.state.sessionmaker() as other:
        again = jobs.enqueue(
            other, JobType.MARK_SCRIPT, dict(job.payload), job.idempotency_key, max_attempts=3
        )
        assert again.id == job.id
        other.commit()
    assert alice.post(f"/api/exams/{exam_id}/rerun-ai").status_code in (202, 409)
    _drain(app, db)

    # Delayed scans: the rest of the pile arrives after marking started.
    _upload(alice, exam_id, covers, range(first, SCRIPTS))
    assert start_ai(alice, exam_id).status_code in (202, 409)
    _drain(app, db)
    assert outages, "the transient outage never fired"

    scripts = _scripts(db, exam_id)
    assert len(scripts) == SCRIPTS
    exam = db.get_one(Exam, exam_id)
    revision = exam.approved_guide_revision_id
    points = sum(len(q.points) for q in exam.questions)
    failed_jobs = list(
        db.scalars(
            select(Job).where(Job.type == JobType.MARK_SCRIPT, Job.status == JobStatus.FAILED)
        )
    )
    assert [j.payload["script_id"] for j in failed_jobs] == exhausted
    for script in scripts:
        if script.id in exhausted:
            # Reported as failed; never marked, never zero, never confirmed.
            assert script.status != ScriptStatus.AI_MARKED
            assert script.status != ScriptStatus.CONFIRMED
            assert all(d.final_half_marks is None for d in _rows(db, script))
            continue
        assert script.status == ScriptStatus.AI_MARKED, script.id
        rows = _rows(db, script)
        assert len(rows) == points
        assert len({d.mark_scheme_point_id for d in rows}) == points
        assert {d.guide_revision_id for d in rows} == {revision}
        assert all(d.proposed_half_marks is not None or d.final_half_marks is None for d in rows)

    # Lost acknowledgements: five finished jobs are delivered again.
    redelivered = list(
        db.scalars(
            select(Job)
            .where(Job.type == JobType.MARK_SCRIPT, Job.status == JobStatus.SUCCEEDED)
            .limit(5)
        )
    )
    before = {
        j.payload["script_id"]: sorted(
            (d.mark_scheme_point_id, d.proposed_half_marks)
            for d in _rows(db, db.get_one(Script, j.payload["script_id"]))
        )
        for j in redelivered
    }
    for j in redelivered:
        j.status = JobStatus.QUEUED
        j.attempts = 0
        j.run_after = utcnow()
    db.commit()
    _drain(app, db)
    for sid, rows_before in before.items():
        script = db.get_one(Script, sid)
        after = sorted((d.mark_scheme_point_id, d.proposed_half_marks) for d in _rows(db, script))
        assert after == rows_before

    # Concurrent re-grades: two requests for one script; a re-mark after a teacher override.
    monkeypatch.setitem(HANDLERS, JobType.MARK_SCRIPT, original)
    marked = [s for s in _scripts(db, exam_id) if s.status == ScriptStatus.AI_MARKED]
    twice, overridden = marked[1], marked[2]
    run_before = twice.ai_run
    codes = [alice.post(f"/api/scripts/{twice.id}/rerun-ai").status_code for _ in range(2)]
    assert codes[0] == 202, codes
    assert codes[1] in (202, 409), codes
    kept = exam.questions[1].points[0].id
    assert alice.put(f"/api/scripts/{overridden.id}/decisions/{kept}", json={"marks": 0}).is_success
    regrade = alice.post(f"/api/scripts/{overridden.id}/rerun-ai").status_code
    assert regrade in (202, 409)
    _drain(app, db)
    db.expire_all()
    twice = db.get_one(Script, twice.id)
    assert twice.ai_run in (run_before + 1, run_before + 2)
    assert len(_rows(db, twice)) == points
    overridden = db.get_one(Script, overridden.id)
    by_point = {d.mark_scheme_point_id: d for d in _rows(db, overridden)}
    assert len(by_point) == points
    if regrade == 409:
        assert by_point[kept].final_half_marks == 0  # refused: the override stands

    # Nothing left behind; each script and run has exactly one decision per criterion.
    assert not db.scalar(
        select(func.count(Job.id)).where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
    )
    duplicates = db.execute(
        select(MarkDecision.script_id, MarkDecision.ai_run, MarkDecision.mark_scheme_point_id)
        .group_by(MarkDecision.script_id, MarkDecision.ai_run, MarkDecision.mark_scheme_point_id)
        .having(func.count(MarkDecision.id) > 1)
    ).all()
    assert duplicates == []
