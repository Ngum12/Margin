"""v10 fault injection over virtual scripts (mock marker; no network, no model, no ink).

The gate runs 26 scripts. The v10 validation run sets MARGIN_V10_FAULT_SCRIPTS=104 (scanning
costs about 2.6 s a script, so 104 takes several minutes).

Faults injected:
- transient outages
- a guide clarification approved in the middle of the batch
- teacher overrides, confirmed scripts and a second clarification
- duplicate marking requests

Invariants checked for every script:
- one guide revision per current run, and no unknown treated as zero
- overrides kept; confirmed scripts never re-graded and listed once for follow-up
- release blocked until every follow-up is accepted
"""

import copy
import os
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.mock import MockMarker
from app.ai.types import ModelUnavailableError
from app.clock import utcnow
from app.db.models import Exam, Job, JobStatus, JobType, MarkDecision, Script, ScriptStatus
from app.schemas.mark_scheme import MarkSchemeIn
from app.services import guide
from tests.conftest import World
from tests.factories import ApiUser, Factory, complete_scheme, run_jobs, start_ai
from tests.test_guide_contract import _add_alternative, _decide_all, _scanned, _scripts

SCRIPTS = max(13, int(os.environ.get("MARGIN_V10_FAULT_SCRIPTS", "26")))


def _drain(app: FastAPI, db: Session) -> None:
    """Run every job, releasing back-offs, until nothing is left to run."""
    for _ in range(12):
        run_jobs(app)
        db.expire_all()
        waiting = list(db.scalars(select(Job).where(Job.status == JobStatus.QUEUED)))
        if not waiting:
            return
        for job in waiting:
            job.run_after = utcnow() - timedelta(seconds=1)
        db.commit()
    raise AssertionError("jobs never settled")


def _current(db: Session, script: Script) -> list[MarkDecision]:
    return list(
        db.scalars(
            select(MarkDecision).where(
                MarkDecision.script_id == script.id, MarkDecision.ai_run == script.ai_run
            )
        )
    )


def _second_clarification(scheme: dict[str, Any]) -> None:
    _add_alternative(scheme)
    scheme["questions"][0]["points"][0]["alternatives"] = ["shiny when freshly cut"]


def test_one_hundred_virtual_scripts_keep_every_invariant(
    app: FastAPI,
    world: World,
    factory: Factory,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = ApiUser(app, "alice")
    exam_id = _scanned(alice, world, factory, students=SCRIPTS)
    original = MockMarker.mark
    failed: list[int] = []
    calls: list[int] = []

    def faulty(self: MockMarker, transcription: Any, exam: Any) -> Any:
        calls.append(1)
        # Every seventh marking call fails once (the mock reader gives every script the same
        # text, so the fault is chosen by call order). The job is retried after its back-off.
        if len(calls) % 7 == 3 and len(calls) < SCRIPTS:
            failed.append(len(calls))
            raise ModelUnavailableError("simulated_outage")
        if len(calls) == SCRIPTS // 2:
            # Mid-batch: the teacher approves a clarification while marking continues.
            with app.state.sessionmaker() as other:
                actor = other.get_one(type(world.teacher_a), world.teacher_a.id)
                scheme = copy.deepcopy(complete_scheme())
                _add_alternative(scheme)
                revision = guide.propose_clarification(
                    other, actor, exam_id, MarkSchemeIn.model_validate(scheme)
                )
                guide.approve(other, actor, exam_id, revision.digest)
                other.commit()
        return original(self, transcription, exam)

    monkeypatch.setattr(MockMarker, "mark", faulty)
    assert start_ai(alice, exam_id).status_code == 202
    assert alice.post(f"/api/exams/{exam_id}/rerun-ai").status_code in (202, 409)  # duplicate
    _drain(app, db)
    assert failed, "the outage fault never fired"

    scripts = _scripts(db, exam_id)
    assert len(scripts) == SCRIPTS
    revision = db.get_one(Exam, exam_id).approved_guide_revision_id
    points = sum(len(q.points) for q in db.get_one(Exam, exam_id).questions)
    for script in scripts:
        assert script.status == ScriptStatus.AI_MARKED, script.id
        rows = _current(db, script)
        assert len(rows) == points  # once per criterion: no duplicate from the rerun request
        assert {d.guide_revision_id for d in rows} == {revision}
        for d in rows:
            # Unknown is never zero: a missing proposal is None, never a silent 0.
            assert d.proposed_half_marks is not None or d.final_half_marks is None
    assert not db.scalar(
        select(func.count(Job.id)).where(
            Job.type == JobType.MARK_SCRIPT, Job.status != JobStatus.SUCCEEDED
        )
    )

    # Phase 2: overrides on some scripts, confirmation on others, then a second clarification.
    monkeypatch.setattr(MockMarker, "mark", original)
    exam = db.get_one(Exam, exam_id)
    kept = exam.questions[1].points[0].id
    overridden = [s.id for i, s in enumerate(scripts) if i % 4 == 1]
    confirmed = [s.id for i, s in enumerate(scripts) if i % 4 == 2]
    for sid in overridden:
        assert alice.put(f"/api/scripts/{sid}/decisions/{kept}", json={"marks": 0}).is_success
    for sid in confirmed:
        _decide_all(alice, db, sid)
        assert alice.post(f"/api/scripts/{sid}/confirm").is_success
    runs = {s.id: s.ai_run for s in _scripts(db, exam_id)}

    scheme = copy.deepcopy(complete_scheme())
    _second_clarification(scheme)
    assert alice.put(f"/api/exams/{exam_id}/guide/clarification", json=scheme).is_success
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    approved = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).json()
    assert sorted(approved["follow_up_script_ids"]) == sorted(confirmed)
    assert set(approved["remarked_script_ids"]).isdisjoint(confirmed)
    _drain(app, db)

    final = db.get_one(Exam, exam_id).approved_guide_revision_id
    assert final != revision
    for script in _scripts(db, exam_id):
        if script.id in confirmed:
            assert script.status == ScriptStatus.CONFIRMED
            assert script.ai_run == runs[script.id]  # never re-graded or re-inked
            continue
        by_point = {d.mark_scheme_point_id: d for d in _current(db, script)}
        assert {d.guide_revision_id for d in by_point.values()} == {final}
        if script.id in overridden:
            assert by_point[kept].final_half_marks == 0  # the audited override survives
    release = alice.put(f"/api/exams/{exam_id}/release", json={"released": True})
    assert release.status_code >= 400
    for sid in confirmed:
        assert alice.post(f"/api/scripts/{sid}/guide/accept").json() == {"ok": True}
    assert alice.get(f"/api/exams/{exam_id}").json()["guide"]["follow_up_script_ids"] == []
