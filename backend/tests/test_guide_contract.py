"""v10 guide contract: only an explicit teacher approval of an exact revision lets Margin grade,
confirm, ink or release. Synthetic schemes and mock models only."""

import copy
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.ai.mock import MockMarker
from app.ai.types import ModelOutputInvalidError
from app.ai.validation import parse_marker_lines_output
from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    AuditEvent,
    Exam,
    GuideRevision,
    Job,
    JobStatus,
    JobType,
    MarkDecision,
    Role,
    Script,
    ScriptStatus,
)
from app.services import guide, jobs
from tests.conftest import World
from tests.factories import (
    ApiUser,
    Factory,
    approve_guide,
    complete_scheme,
    run_jobs,
    start_ai,
    upload_pdf,
)
from tests.scan_builder import ScanBuilder, answer_page, render_pdf_pages

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def alice(app: FastAPI, world: World) -> ApiUser:
    return ApiUser(app, "alice")


def _draft(user: ApiUser, class_id: int, scheme: dict[str, Any] | None = None) -> int:
    exam = user.post(
        "/api/exams", json={"class_id": class_id, "subject_code": "chemistry", "title": "G"}
    ).json()
    saved = user.put(f"/api/exams/{exam['id']}/mark-scheme", json=scheme or complete_scheme())
    assert saved.status_code == 200, saved.text
    return int(exam["id"])


def _scanned(alice: ApiUser, world: World, factory: Factory, students: int = 2) -> int:
    for i in range(students):
        factory.student(world.class_a, chr(65 + i) * 6)
    exam_id = _draft(alice, world.class_a.id)
    approve_guide(alice, exam_id)
    alice.post(f"/api/exams/{exam_id}/cover-sheets")
    covers = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/cover-sheets.pdf").content)
    scan = ScanBuilder()
    for i, cover in enumerate(covers):
        scan.add(cover).add(answer_page(2 * i)).add(answer_page(2 * i + 1))
    upload_pdf(alice, exam_id, scan.build())
    return exam_id


def _marked(app: FastAPI, alice: ApiUser, world: World, factory: Factory) -> int:
    exam_id = _scanned(alice, world, factory)
    assert start_ai(alice, exam_id).status_code == 202
    run_jobs(app)
    return exam_id


def _scripts(db: Session, exam_id: int) -> list[Script]:
    db.expire_all()
    return list(db.scalars(select(Script).where(Script.exam_id == exam_id).order_by(Script.id)))


def _clarify(alice: ApiUser, exam_id: int, change: Any) -> dict[str, Any]:
    scheme = copy.deepcopy(complete_scheme())
    change(scheme)
    response = alice.put(f"/api/exams/{exam_id}/guide/clarification", json=scheme)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _add_alternative(scheme: dict[str, Any]) -> None:
    scheme["questions"][0]["points"][1]["alternatives"] = ["can be hammered into sheets"]


def _decide_all(alice: ApiUser, db: Session, script_id: int) -> None:
    review = alice.get(f"/api/scripts/{script_id}/review").json()
    for q in review["questions"]:
        for p in q["points"]:
            response = alice.put(
                f"/api/scripts/{script_id}/decisions/{p['id']}",
                json={"marks": p["max_marks"], "category": "correct"},
            )
            assert response.status_code == 200, response.text


# --- both routes, and approval of the exact parsed guide ---------------------------------------


@pytest.mark.parametrize("source", ["editor", "upload", "generated"])
def test_saving_a_guide_from_any_route_never_approves_it(
    alice: ApiUser, world: World, db: Session, source: str
) -> None:
    exam = alice.post(
        "/api/exams", json={"class_id": world.class_a.id, "subject_code": "chemistry", "title": "G"}
    ).json()
    saved = alice.put(
        f"/api/exams/{exam['id']}/mark-scheme?source={source}", json=complete_scheme()
    ).json()
    assert saved["status"] == "draft"
    assert saved["guide"]["state"] == "draft"
    assert saved["guide"]["next_action"] == "approve"
    assert saved["guide"]["approved"] is None
    revision = db.scalars(select(GuideRevision).where(GuideRevision.exam_id == exam["id"])).one()
    assert revision.source == source
    assert revision.approved_at is None
    assert revision.approved_by_id is None
    assert revision.digest == saved["guide"]["digest"]
    # The old status flip is not an approval route any more.
    flipped = alice.put(f"/api/exams/{exam['id']}/status", json={"status": "ready"})
    assert flipped.status_code == 409
    assert flipped.json()["code"] == "guide.approval_required"
    # Saving the same content again keeps one revision; nothing becomes approved.
    alice.put(f"/api/exams/{exam['id']}/mark-scheme", json=complete_scheme())
    assert len(db.scalars(select(GuideRevision)).all()) == 1


def test_approval_binds_the_exact_digest_shown(alice: ApiUser, world: World, db: Session) -> None:
    exam_id = _draft(alice, world.class_a.id)
    shown = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    # Another tab edits the guide after this page was shown.
    edited = copy.deepcopy(complete_scheme())
    edited["questions"][1]["points"][0]["description"] = "Hydrogen gas"
    alice.put(f"/api/exams/{exam_id}/mark-scheme", json=edited)
    stale = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": shown})
    assert stale.status_code == 409
    assert stale.json()["code"] == "guide.digest_mismatch"
    assert alice.get(f"/api/exams/{exam_id}").json()["status"] == "draft"
    malformed = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": "x"})
    assert malformed.status_code == 422

    body = approve_guide(alice, exam_id)
    assert body["status"] == "ready"
    assert body["guide"]["state"] == "approved"
    approved = body["guide"]["approved"]
    assert approved["approved_by"] == world.teacher_a.display_name
    revision = db.get(GuideRevision, db.get_one(Exam, exam_id).approved_guide_revision_id)
    assert revision is not None
    assert revision.content["questions"][1]["points"][0]["description"] == "Hydrogen gas"
    assert revision.approved_by_id == world.teacher_a.id
    event = db.scalars(
        select(AuditEvent).where(
            AuditEvent.action == "approve_guide", AuditEvent.entity_id == exam_id
        )
    ).one()
    assert event.actor_id == world.teacher_a.id
    assert event.new_value is not None
    assert event.new_value["digest"] == revision.digest


def test_an_incomplete_guide_cannot_be_approved(alice: ApiUser, world: World) -> None:
    scheme = copy.deepcopy(complete_scheme())
    scheme["questions"][0]["points"] = scheme["questions"][0]["points"][:1]  # 1 of 2 marks
    exam_id = _draft(alice, world.class_a.id, scheme)
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    response = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest})
    assert response.status_code == 422
    assert response.json()["code"] == "exam.not_ready"


def test_unauthorised_people_cannot_approve(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory
) -> None:
    exam_id = _draft(alice, world.class_a.id)
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    admin = ApiUser(app, "admin")
    refused = admin.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest})
    assert refused.status_code == 403
    assert refused.json()["code"] == "guide.not_teacher"
    bruno = ApiUser(app, "bruno")  # a teacher of another class
    assert (
        bruno.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).status_code
        == 404
    )
    other = factory.school("cm_gce_ol")
    factory.user(other, "zara", Role.TEACHER)
    zara = ApiUser(app, "zara")
    assert (
        zara.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).status_code == 404
    )
    assert zara.get(f"/api/exams/{exam_id}").status_code == 404
    assert alice.get(f"/api/exams/{exam_id}").json()["status"] == "draft"


def test_results_and_follow_up_stay_inside_the_school(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    script = _scripts(db, exam_id)[0]
    other = factory.school("cm_gce_ol")
    factory.user(other, "zara", Role.TEACHER)
    zara = ApiUser(app, "zara")
    assert zara.get(f"/api/scripts/{script.id}/review").status_code == 404
    assert zara.get(f"/api/scripts/{script.id}/ai-results").status_code == 404
    assert zara.post(f"/api/scripts/{script.id}/guide/accept").status_code == 404
    assert (
        zara.put(f"/api/exams/{exam_id}/guide/clarification", json=complete_scheme()).status_code
        == 404
    )


# --- server-side enforcement: API, workers, retries --------------------------------------------


def test_without_an_approved_guide_grading_is_refused_everywhere(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _scanned(alice, world, factory)
    exam = db.get_one(Exam, exam_id)
    # A legacy-shaped exam: past draft with scans, no approval on record.
    exam.approved_guide_revision_id = None
    db.commit()
    state = alice.get(f"/api/exams/{exam_id}").json()["guide"]
    assert (state["state"], state["next_action"]) == ("legacy_unapproved", "approve")

    alice.post(f"/api/exams/{exam_id}/page-check")
    started = alice.post(f"/api/exams/{exam_id}/ai-marking")
    assert started.status_code == 409
    assert started.json()["code"] == "guide.not_approved"
    assert alice.post(f"/api/exams/{exam_id}/rerun-ai").json()["code"] == "guide.not_approved"

    # A direct job bypass: the worker rechecks and grades nothing.
    script = _scripts(db, exam_id)[0]
    script.status = ScriptStatus.TRANSCRIBED
    jobs.enqueue(db, JobType.MARK_SCRIPT, {"script_id": script.id}, "bypass", max_attempts=1)
    db.commit()
    run_jobs(app)
    assert db.scalars(select(MarkDecision)).all() == []
    assert _scripts(db, exam_id)[0].status == ScriptStatus.TRANSCRIBED


def test_a_foreign_or_altered_revision_is_never_used(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    other_id = _draft(alice, world.class_a.id)
    approve_guide(alice, other_id)
    exam = db.get_one(Exam, exam_id)
    own = exam.approved_guide_revision_id
    exam.approved_guide_revision_id = db.get_one(Exam, other_id).approved_guide_revision_id
    db.commit()
    script = _scripts(db, exam_id)[0]
    assert alice.post(f"/api/scripts/{script.id}/confirm").json()["code"] == "guide.not_approved"

    # The stored rows changed behind the approval (no service did this): grading stops.
    exam.approved_guide_revision_id = own
    exam.questions[0].points[0].description = "Something else"
    db.commit()
    assert alice.get(f"/api/exams/{exam_id}").json()["guide"]["state"] == "changed"
    assert alice.post(f"/api/scripts/{script.id}/confirm").json()["code"] == "guide.changed"


def test_marking_stamps_every_decision_with_the_approved_revision(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    revision_id = db.get_one(Exam, exam_id).approved_guide_revision_id
    rows = db.scalars(select(MarkDecision)).all()
    assert len(rows) == 6
    assert {d.guide_revision_id for d in rows} == {revision_id}


# --- clarifications: one ruling for every affected script --------------------------------------


def test_an_open_clarification_pauses_grading_confirmation_ink_and_release(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    first, second = _scripts(db, exam_id)
    _decide_all(alice, db, first.id)
    assert alice.post(f"/api/scripts/{first.id}/confirm").status_code == 200
    _decide_all(alice, db, second.id)

    body = _clarify(alice, exam_id, _add_alternative)
    assert body["guide"]["state"] == "clarification_pending"
    assert body["guide"]["next_action"] == "approve_clarification"
    assert body["guide"]["pending_scheme"]["questions"][0]["points"][1]["alternatives"] == [
        "can be hammered into sheets"
    ]
    # The approved revision is untouched until the teacher approves the clarification.
    assert db.get_one(Exam, exam_id).questions[0].points[1].alternatives == []

    blocked = alice.post(f"/api/scripts/{second.id}/confirm")
    assert blocked.json()["code"] == "guide.clarification_pending"
    point = db.get_one(Exam, exam_id).questions[0].points[0].id
    edit = alice.put(f"/api/scripts/{second.id}/decisions/{point}", json={"marks": 0})
    assert edit.json()["code"] == "guide.clarification_pending"
    assert alice.get(f"/api/scripts/{first.id}/feedback.pdf").status_code == 409
    assert alice.get(f"/api/scripts/{first.id}/marked.pdf").status_code in (404, 409)
    assert alice.get(f"/api/exams/{exam_id}/results.csv").status_code in (404, 409)
    release = alice.put(f"/api/exams/{exam_id}/release", json={"released": True})
    assert release.status_code == 409

    withdrawn = alice.delete(f"/api/exams/{exam_id}/guide/clarification").json()
    assert withdrawn["guide"]["state"] == "approved"
    assert alice.post(f"/api/scripts/{second.id}/confirm").status_code == 200


def test_clarification_regrades_earlier_and_later_scripts_alike_and_keeps_overrides(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    first, second = _scripts(db, exam_id)
    exam = db.get_one(Exam, exam_id)
    kept_point = exam.questions[1].points[0].id
    changed_point = exam.questions[0].points[1].id
    for sid in (first.id, second.id):
        alice.put(f"/api/scripts/{sid}/decisions/{kept_point}", json={"marks": 0})
        alice.put(f"/api/scripts/{sid}/decisions/{changed_point}", json={"marks": 0})
    old_revision = exam.approved_guide_revision_id

    _clarify(alice, exam_id, _add_alternative)
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    approved = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).json()
    assert approved["remarked_script_ids"] == [first.id, second.id]
    assert approved["follow_up_script_ids"] == []
    db.expire_all()
    new_revision = db.get_one(Exam, exam_id).approved_guide_revision_id
    assert new_revision != old_revision
    assert db.get_one(GuideRevision, old_revision).superseded_at is not None
    assert db.get_one(Exam, exam_id).questions[0].points[1].alternatives == [
        "can be hammered into sheets"
    ]
    run_jobs(app)

    for script in _scripts(db, exam_id):
        assert script.status == ScriptStatus.AI_MARKED
        rows = db.scalars(
            select(MarkDecision).where(
                MarkDecision.script_id == script.id, MarkDecision.ai_run == script.ai_run
            )
        ).all()
        assert {d.guide_revision_id for d in rows} == {new_revision}
        by_point = {d.mark_scheme_point_id: d for d in rows}
        # The audited override on an unchanged criterion stays; the changed one is re-graded.
        assert by_point[kept_point].final_half_marks == 0
        assert by_point[kept_point].decided_by_id == world.teacher_a.id
        assert by_point[changed_point].final_half_marks is None
        history = db.scalars(
            select(MarkDecision).where(
                MarkDecision.script_id == script.id,
                MarkDecision.mark_scheme_point_id == changed_point,
                MarkDecision.ai_run < script.ai_run,
            )
        ).all()
        assert [d.final_half_marks for d in history] == [0]  # preserved for audit
        assert history[0].guide_revision_id == old_revision
    actions = {e.action for e in db.scalars(select(AuditEvent))}
    assert {"propose_guide_clarification", "approve_guide_clarification"} <= actions
    assert "guide_clarification_remark" in actions


def test_confirmed_scripts_wait_for_explicit_follow_up(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    first, second = _scripts(db, exam_id)
    _decide_all(alice, db, first.id)
    alice.post(f"/api/scripts/{first.id}/confirm")
    confirmed_run = _scripts(db, exam_id)[0].ai_run

    _clarify(alice, exam_id, _add_alternative)
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    approved = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).json()
    assert approved["follow_up_script_ids"] == [first.id]
    assert approved["remarked_script_ids"] == [second.id]
    state = approved["exam"]["guide"]
    assert (state["next_action"], state["follow_up_script_ids"]) == ("follow_up", [first.id])
    # Never re-graded or re-inked automatically.
    assert _scripts(db, exam_id)[0].ai_run == confirmed_run
    assert _scripts(db, exam_id)[0].status == ScriptStatus.CONFIRMED
    assert alice.get(f"/api/scripts/{first.id}/feedback.pdf").json()["code"] == "guide.stale_script"

    run_jobs(app)
    _decide_all(alice, db, second.id)
    alice.post(f"/api/scripts/{second.id}/confirm")
    release = alice.put(f"/api/exams/{exam_id}/release", json={"released": True})
    assert release.json()["code"] == "guide.stale_script"
    assert alice.post(f"/api/scripts/{first.id}/guide/accept").json() == {"ok": True}
    assert alice.get(f"/api/exams/{exam_id}").json()["guide"]["follow_up_script_ids"] == []
    assert alice.put(f"/api/exams/{exam_id}/release", json={"released": True}).status_code == 200
    assert (
        db.scalars(select(AuditEvent).where(AuditEvent.action == "accept_guide_follow_up"))
        .one()
        .actor_id
        == world.teacher_a.id
    )


def test_follow_up_refuses_marks_that_no_longer_fit(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    first = _scripts(db, exam_id)[0]
    _decide_all(alice, db, first.id)
    alice.post(f"/api/scripts/{first.id}/confirm")

    def lower(scheme: dict[str, Any]) -> None:
        # Two points of one mark become one mark and an extra point; totals stay valid.
        scheme["questions"][0]["max_marks"] = 2
        scheme["questions"][0]["points"][0]["marks"] = 1
        scheme["questions"][1]["max_marks"] = 2
        scheme["questions"][1]["points"].append(
            {"description": "Test with a lit splint", "marks": 1}
        )

    _clarify(alice, exam_id, lower)
    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest})
    refused = alice.post(f"/api/scripts/{first.id}/guide/accept")
    assert refused.status_code == 422
    assert refused.json()["code"] == "guide.follow_up_reopen"


def test_clarifications_cannot_change_printed_structure(
    alice: ApiUser, world: World, app: FastAPI, factory: Factory
) -> None:
    exam_id = _scanned(alice, world, factory)

    def relabel(s: dict[str, Any]) -> None:
        s["questions"][0]["label"] = "2(a)"

    def drop_point(s: dict[str, Any]) -> None:
        s["questions"][0]["points"].pop()
        s["questions"][0]["max_marks"] = 1

    for change in (relabel, drop_point):
        scheme = copy.deepcopy(complete_scheme())
        change(scheme)
        response = alice.put(f"/api/exams/{exam_id}/guide/clarification", json=scheme)
        assert response.status_code == 422, change
        assert response.json()["code"] == "guide.structure_locked"
    same = alice.put(f"/api/exams/{exam_id}/guide/clarification", json=complete_scheme())
    assert same.json()["code"] == "guide.unchanged"
    admin = ApiUser(app, "admin")
    scheme = copy.deepcopy(complete_scheme())
    _add_alternative(scheme)
    assert admin.put(f"/api/exams/{exam_id}/guide/clarification", json=scheme).status_code == 403


def test_a_queued_job_racing_an_approval_change_never_mixes_revisions(
    app: FastAPI,
    alice: ApiUser,
    world: World,
    factory: Factory,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exam_id = _scanned(alice, world, factory, students=1)
    original = MockMarker.mark
    raced: list[bool] = []

    def racing_mark(self: MockMarker, *args: Any, **kwargs: Any) -> Any:
        if not raced:
            raced.append(True)
            # While the first question is graded, the teacher approves a clarification.
            with app.state.sessionmaker() as other:
                actor = other.get_one(type(world.teacher_a), world.teacher_a.id)
                scheme = copy.deepcopy(complete_scheme())
                _add_alternative(scheme)
                from app.schemas.mark_scheme import MarkSchemeIn

                revision = guide.propose_clarification(
                    other, actor, exam_id, MarkSchemeIn.model_validate(scheme)
                )
                guide.approve(other, actor, exam_id, revision.digest)
                other.commit()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MockMarker, "mark", racing_mark)
    start_ai(alice, exam_id)
    run_jobs(app)
    # The stale run was refused and retried after its back-off; run it now.
    job = db.scalars(select(Job).where(Job.type == JobType.MARK_SCRIPT)).one()
    db.refresh(job)
    if job.status == JobStatus.QUEUED:
        job.run_after = utcnow() - timedelta(seconds=1)
        db.commit()
        run_jobs(app)
    db.refresh(job)
    assert job.status == JobStatus.SUCCEEDED
    script = _scripts(db, exam_id)[0]
    assert script.status == ScriptStatus.AI_MARKED
    revision_id = db.get_one(Exam, exam_id).approved_guide_revision_id
    current = db.scalars(
        select(MarkDecision).where(
            MarkDecision.script_id == script.id, MarkDecision.ai_run == script.ai_run
        )
    ).all()
    assert len(current) == 3
    assert {d.guide_revision_id for d in current} == {revision_id}


# --- criteria linkage: no invented points or marks ---------------------------------------------


def _question() -> Any:
    from app.ai.types import PointSpec, QuestionSpec
    from app.schemas.mark_scheme import PointRules

    return QuestionSpec(
        id=1,
        label="1",
        prompt_text="",
        max_marks=2,
        points=(
            PointSpec(id=11, description="a", marks=1, alternatives=(), rules=PointRules()),
            PointSpec(id=12, description="b", marks=1, alternatives=(), rules=PointRules()),
        ),
    )


@pytest.mark.parametrize(
    "points",
    [
        # A forged criterion the guide does not contain.
        '{"points": [{"point_id": 11, "awarded_marks": 1, "evidence_lines": [1], '
        '"confidence": 0.99, "error_category": "correct"}, {"point_id": 12, "awarded_marks": 0, '
        '"evidence_lines": [], "confidence": 0.99, "error_category": "omitted"}, '
        '{"point_id": 99, "awarded_marks": 1, "evidence_lines": [1], "confidence": 1, '
        '"error_category": "correct"}]}',
        # More marks than the approved criterion is worth.
        '{"points": [{"point_id": 11, "awarded_marks": 2, "evidence_lines": [1], '
        '"confidence": 1, "error_category": "correct"}, {"point_id": 12, "awarded_marks": 0, '
        '"evidence_lines": [], "confidence": 1, "error_category": "omitted"}]}',
        # A criterion left out.
        '{"points": [{"point_id": 11, "awarded_marks": 1, "evidence_lines": [1], '
        '"confidence": 1, "error_category": "correct"}]}',
    ],
)
def test_model_output_must_match_the_approved_criteria_exactly(points: str) -> None:
    with pytest.raises(ModelOutputInvalidError):
        parse_marker_lines_output(points, _question(), ["an answer"])


# --- legacy records: the migration manufactures no approval ------------------------------------


def _insert(connection: Any, table: str, values: dict[str, Any]) -> None:
    """Insert a synthetic v9 row, filling other required columns with neutral values."""
    filler = {"INTEGER": 0, "BOOLEAN": 0, "JSON": "{}", "DATE": "2026-11-01"}
    row = dict(values)
    for _, name, kind, notnull, default, pk in connection.execute(
        text(f"PRAGMA table_info('{table}')")
    ):
        if name in row or not notnull or default is not None or pk:
            continue
        kind = str(kind).upper()
        if kind.startswith("DATETIME"):
            row[name] = "2026-11-01 08:00:00"
        elif kind == "PREFERRED_LANGUAGE" or name == "preferred_language":
            row[name] = "en"
        else:
            row[name] = filler.get(kind.split("(")[0], "x")
    columns = ", ".join(f'"{c}"' for c in row)
    marks = ", ".join(f":{c}" for c in row)
    # Table and column names come from this test and PRAGMA output, never from input.
    statement = f'INSERT INTO "{table}" ({columns}) VALUES ({marks})'  # noqa: S608
    connection.execute(text(statement), row)


def test_upgrading_a_v9_database_creates_no_approval(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'v9.db').as_posix()}")
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "c41b81e8a0c2")  # the v9 schema head
    with engine.begin() as connection:
        _insert(connection, "school", {"id": 1, "name": "Synthetic", "curriculum": "cm_gce_ol"})
        _insert(
            connection,
            "user",
            {"id": 1, "school_id": 1, "username": "t", "role": "teacher", "is_active": 1},
        )
        _insert(connection, "school_class", {"id": 1, "school_id": 1, "teacher_id": 1})
        _insert(
            connection,
            "exam",
            {"id": 7, "class_id": 1, "title": "v9 exam", "status": "marking", "created_by_id": 1},
        )
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM guide_revision")).scalar() == 0
        row = connection.execute(
            text("SELECT status, approved_guide_revision_id FROM exam WHERE id = 7")
        ).one()
        assert tuple(row) == ("marking", None)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "c41b81e8a0c2")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT title FROM exam WHERE id = 7")).scalar() == "v9 exam"
    engine.dispose()


def test_a_legacy_exam_continues_after_one_explicit_teacher_approval(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    for d in db.scalars(select(MarkDecision)):
        d.guide_revision_id = None  # graded before v10
    exam = db.get_one(Exam, exam_id)
    for revision in db.scalars(select(GuideRevision)):
        db.delete(revision)
    exam.approved_guide_revision_id = None
    db.commit()
    script = _scripts(db, exam_id)[0]
    assert alice.post(f"/api/scripts/{script.id}/confirm").json()["code"] == "guide.not_approved"

    digest = alice.get(f"/api/exams/{exam_id}").json()["guide"]["digest"]
    approved = alice.post(f"/api/exams/{exam_id}/guide/approve", json={"digest": digest}).json()
    assert approved["adopted_decisions"] == 6
    revision = db.scalars(select(GuideRevision)).one()
    assert (revision.source, revision.approved_by_id) == ("legacy", world.teacher_a.id)
    _decide_all(alice, db, script.id)
    assert alice.post(f"/api/scripts/{script.id}/confirm").status_code == 200


def test_the_single_queue_groups_every_script_waiting_on_the_guide(
    app: FastAPI, alice: ApiUser, world: World, factory: Factory, db: Session
) -> None:
    exam_id = _marked(app, alice, world, factory)
    board = alice.get(f"/api/exams/{exam_id}/stack").json()
    assert board["guide"]["state"] == "approved"
    assert board["guide"]["scripts"] == []
    _clarify(alice, exam_id, _add_alternative)
    board = alice.get(f"/api/exams/{exam_id}/stack").json()
    ids = [s.id for s in _scripts(db, exam_id)]
    assert board["guide"]["state"] == "clarification_pending"
    assert board["guide"]["scripts"] == ids  # one group, one decision
    assert {f["id"] for f in board["flags"]}.isdisjoint(ids)
    counts = board["counts"]
    assert counts["held"] >= len(ids)
    assert {"received", "active", "completed", "held", "failed"} <= set(counts)
    assert counts["received"] == len(ids)


def test_practice_setup_needs_the_typed_approval(
    app: FastAPI, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import practice

    monkeypatch.setattr(practice, "ROOT", tmp_path)
    monkeypatch.setattr(
        practice,
        "get_settings",
        lambda: settings.model_copy(update={"data_dir": tmp_path / "practice-data"}),
    )
    monkeypatch.setattr(practice, "migrate", lambda: None)
    monkeypatch.setattr(practice, "make_engine", lambda s: app.state.engine)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    with pytest.raises(SystemExit, match="Guide not approved"):
        practice.setup("practice-password")
    with app.state.sessionmaker() as db:
        assert (
            db.scalar(
                select(func.count(GuideRevision.id)).where(GuideRevision.approved_at.is_not(None))
            )
            == 0
        )
        assert db.scalar(select(func.count(Exam.id))) == 0  # rolled back: nothing created
