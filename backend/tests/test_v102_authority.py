"""v10.2 (D02 R3) teacher authority: an approval applies to exactly the revision the teacher
reviewed. A digest shown before a later clarification, the previous approved guide, or another
exam's guide never approves anything, and repeating an approval changes nothing. The existing
rules (test_guide_contract) are unchanged."""

import copy

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Exam, GuideRevision, MarkDecision
from tests.conftest import World
from tests.factories import ApiUser, Factory, approve_guide, complete_scheme
from tests.test_guide_contract import _clarify, _draft, _marked, _scripts


@pytest.fixture
def alice(app: FastAPI, world: World) -> ApiUser:
    return ApiUser(app, "alice")


def _digest(alice: ApiUser, exam_id: int) -> str:
    digest: str = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    return digest


def _approve(alice: ApiUser, exam_id: int, digest: str) -> tuple[int, str]:
    response = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest})
    return response.status_code, response.json().get("code", "")


def _alternative(text: str):  # type: ignore[no-untyped-def]
    def change(scheme: dict) -> None:  # type: ignore[type-arg]
        scheme["questions"][0]["points"][1]["alternatives"] = [text]

    return change


def test_a_clarification_is_approved_only_by_its_own_digest(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    before = db.get_one(Exam, exam_id).approved_guide_revision_id
    approved_digest = _digest(alice, exam_id)
    _clarify(alice, exam_id, _alternative("can be hammered into sheets"))
    first = _digest(alice, exam_id)
    _clarify(alice, exam_id, _alternative("malleable"))  # replaces the first proposal
    second = _digest(alice, exam_id)
    assert len({approved_digest, first, second}) == 3

    for stale in (approved_digest, first):
        assert _approve(alice, exam_id, stale) == (409, "guide.digest_mismatch")
    db.expire_all()
    assert db.get_one(Exam, exam_id).approved_guide_revision_id == before
    stamps = set(db.scalars(select(MarkDecision.guide_revision_id).distinct()))
    assert stamps == {before}
    assert not db.scalar(
        select(func.count(AuditEvent.id)).where(AuditEvent.action == "approve_guide_clarification")
    )

    assert _approve(alice, exam_id, second)[0] == 200
    db.expire_all()
    now = db.get_one(Exam, exam_id).approved_guide_revision_id
    revision = db.get_one(GuideRevision, now)
    assert revision.digest == second
    assert revision.content["questions"][0]["points"][1]["alternatives"] == ["malleable"]
    assert revision.approved_by_id == world.teacher_a.id


def test_another_exams_guide_never_approves_this_one(alice: ApiUser, world: World) -> None:
    mine = _draft(alice, world.class_a.id)
    scheme = copy.deepcopy(complete_scheme())
    scheme["questions"][1]["points"][0]["description"] = "Hydrogen gas"
    other = _draft(alice, world.class_a.id, scheme)
    foreign = _digest(alice, other)
    assert foreign != _digest(alice, mine)
    assert _approve(alice, mine, foreign) == (409, "guide.digest_mismatch")
    assert alice.get(f"/api/exams/{mine}").json()["status"] == "draft"


def test_repeating_an_approval_creates_no_revision_and_regrades_nothing(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    runs = {s.id: s.ai_run for s in _scripts(db, exam_id)}
    revisions = db.scalar(select(func.count(GuideRevision.id)))
    body = approve_guide(alice, exam_id)
    assert body["guide"]["state"] == "approved"
    db.expire_all()
    assert db.scalar(select(func.count(GuideRevision.id))) == revisions
    assert {s.id: s.ai_run for s in _scripts(db, exam_id)} == runs
