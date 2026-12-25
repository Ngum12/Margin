"""Real app, database, QR renderer and worker. Only model replies and IPP are simulated."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from PIL import ImageDraw
from sqlalchemy import select

from app.ai.types import ModelOutputInvalidError, PointSpec, QuestionSpec
from app.config import Settings
from app.db.models import ErrorCategory, Exam, Hardware, PrintJob, Question, Script, ScriptStatus
from app.services import automatic_marking, coaching, ipp, printing, vision
from app.services.ai_marking import exam_spec
from app.subjects.registry import get_registry
from tests.conftest import World
from tests.factories import ApiUser, Factory, make_ready_exam, run_jobs
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages
from tests.test_papers import _ingest, _ready_paper_exam


# Fixed synthetic paper and deterministic replies isolate subject configuration from accuracy.
@pytest.mark.parametrize("mode", ["full", "f100c1"])
@pytest.mark.parametrize("subject", [s.code for s in get_registry().for_curriculum("cm_gce_ol")])
def test_issued_duplex_holds_zero_but_next_student_prints(
    mode: str,
    subject: str,
    app: FastAPI,
    settings: Settings,
    world: World,
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = ApiUser(app, "alice")
    bruno = ApiUser(app, "bruno")
    factory.student(world.class_a, "AAAAAA", "Example One")
    factory.student(world.class_a, "BBBBBB", "Example Two")
    exam_id = _ready_paper_exam(alice, world.class_a.id, subject)["id"]
    base = f"/api/exams/{exam_id}"
    assert bruno.get(base + "/stack").status_code == 404
    assert alice.put(base + "/stack", json={"mode": "pdf"}).status_code == 409
    assert alice.get(base + "/stack").json()["mode"] == "review"
    paper = alice.get(base + "/paper").json()["settings"]
    assert (
        alice.put(
            base + "/paper", json={**paper, "mode": "named", "continuation_sheets": 0}
        ).status_code
        == 200
    )
    pages = alice.post(base + "/paper/issue").json()["pages"]
    images = render_pdf_pages(alice.get(base + "/paper.pdf").content)
    assert len(images) == 2 * pages
    pile = ScanBuilder()
    for image in images:
        ImageDraw.Draw(image).line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
        pile.add(image)
    with app.state.sessionmaker() as db:
        db.add(Hardware(school_id=world.school.id, printer_uri="ipp://192.168.0.9/ipp/print"))
        db.commit()
    visual_calls = []

    def reply(body: dict[str, Any]) -> str:
        schema = body["format"]["properties"]
        if "text" in schema:
            return json.dumps(
                {"text": "balanced equation", "orientation": "upright", "orientation_confidence": 1}
            )
        points = schema["points"]["properties"]
        answers = {}
        for key, attrs in points.items():
            value = attrs["properties"]["awarded_marks"]["enum"][-1]
            row: dict[str, Any] = {
                "awarded_marks": value,
                "confidence": 0.99,
                "error_category": "correct",
            }
            if "evidence_lines" in attrs["properties"]:
                row["evidence_lines"] = [1]
            else:
                msg = body["messages"][0]
                assert msg["images"]
                assert "Example" not in msg["content"]
                visual_calls.append(value)
                row["evidence"] = "Label at upper left"
                if value == 3 and len(visual_calls) <= 4:
                    row.update(awarded_marks=0, error_category="conceptual_error")
            answers[key] = row
        return json.dumps({"points": answers})

    with FakeOllama() as fake:
        fake.default_reply = reply
        # v10.1: this test follows the live return path (school model server, printer), so
        # it runs without the suite's simulation label. Simulated results are never returned:
        # see tests/test_v101_provenance.py.
        local = settings.model_copy(
            update={
                "ai_backend": "ollama",
                "model_base_url": fake.url,
                "marker_evidence": "lines",
                "provider_simulation": "",
            }
        )
        app.state.settings = local
        assert alice.put(base + "/stack", json={"mode": mode}).status_code == 200
        _ingest(app, world, local, tmp_path / "duplex.pdf", pile.build())
        assert automatic_marking.tick(app.state.sessionmaker, local) == 2
        assert automatic_marking.tick(app.state.sessionmaker, local) == 0
        run_jobs(app)
        board = alice.get(base + "/stack").json()
        assert board["counts"]["automatic"] == 1, (board, visual_calls)
        assert board["flags"][0]["reason"] == "zero"
        assert len(visual_calls) == 8
        assert run_jobs(app) == 0
        with app.state.sessionmaker() as db:
            first, second = list(db.scalars(select(Script).order_by(Script.id)))
            assert first.status == ScriptStatus.AI_MARKED
            assert second.automatic
            assert second.confirmed_by_id is None
            assert second.status == ScriptStatus.CONFIRMED
            assert db.get_one(Exam, exam_id).released_at is None
            if mode == "f100c1":
                from app.db.models.hardware import PenRun
                from app.services import f100c1

                assert not db.scalar(select(PrintJob))
                queue = alice.get("/api/station").json()["queues"][0]
                assert (queue["queued"], queue["done"], queue["held"]) == (1, 0, 0)
                # v10: a teacher's note on a confirmed script used to hold the virtual pen
                # (penComment). It is now planned in blank space or once on the slip.
                from app.db.models import QuestionComment

                first_question = db.get_one(Exam, exam_id).questions[0]
                db.add(
                    QuestionComment(
                        script_id=second.id,
                        question_id=first_question.id,
                        text="Well done, clear method",
                        updated_by_id=world.teacher_a.id,
                    )
                )
                db.commit()
                assert f100c1.tick(app.state.sessionmaker, local)
                queue = alice.get("/api/station").json()["queues"][0]
                assert (queue["queued"], queue["done"], queue["held"]) == (0, 1, 0)
                assert not f100c1.tick(app.state.sessionmaker, local)
                assert db.get(PenRun, first.id) is None
                path = f"/api/scripts/{second.id}/f100c1"
                assert bruno.get(path).status_code == 404
                assert alice.get(f"/api/scripts/{first.id}/f100c1").status_code == 409
                assert alice.get(base + "/stack").json()["pen"][0]["state"] == "done", db.get_one(
                    PenRun, second.id
                ).reason
                plan = alice.get(path).json()
                assert plan["schema"] == "margin.virtual.v2"
                # v10: comments are planned (blank space or one slip copy), never refused.
                notes = plan["comments"]
                assert notes["mode"] == "selective"
                drawn = [m for p in plan["pages"] for m in p["items"] if m["kind"] == "comment"]
                assert len(drawn) == len(notes["placed"])
                manual = [c for c in notes["placed"] + notes["slip"] if c["source"] == "manual"]
                assert [c["question"] for c in manual] == [first_question.id]
                assert sum(c["source"] != "manual" for c in notes["placed"] + notes["slip"]) <= 2
                assert {c["question"] for c in notes["slip"]}.isdisjoint(
                    {c["question"] for c in notes["placed"]}
                )
                assert plan["units"] == "mm"
                assert plan["origin"] == "top-left"
                assert plan["paper"] == [210, 297]
                assert plan["total"] == "6/6"
                assert sum(m["kind"] == "tick" for p in plan["pages"] for m in p["items"]) == 6
                assert len(plan["pages"]) == pages
                # v10 lifecycle: a teacher edit makes the drawn plan stale. After the new
                # confirmation a fresh plan carries the edit; the old one is never served.
                old_revision = plan["revision"]
                assert alice.post(f"/api/scripts/{second.id}/reopen").status_code == 200
                assert alice.get(path).status_code == 409
                note = f"/api/scripts/{second.id}/questions/{first_question.id}/comment"
                assert alice.put(note, json={"text": "Check the final line"}).status_code == 200
                assert alice.post(f"/api/scripts/{second.id}/confirm").status_code == 200
                assert alice.get(path).status_code == 409  # not drawn for this confirmation yet
                assert f100c1.tick(app.state.sessionmaker, local)
                fresh = alice.get(path).json()
                assert fresh["revision"] != old_revision
                written = [m["text"] for p in fresh["pages"] for m in p["items"]]
                written += [c["text"] for c in fresh["comments"]["slip"]]
                assert "Check the final line" in written
                assert "Well done, clear method" not in written
                assert fresh["placement"]["deductions"] == 0
                db.expire_all()
                scan = local.data_dir / second.pages[0].image_path
                scan.write_bytes(b"replaced")
                assert alice.get(path).status_code == 409
                return
            job = db.scalars(select(PrintJob)).one()
            assert job.script_ids == [second.id]
            assert job.duplex
            content = printing.build_document(db, job, local)
            assert content.startswith(b"%PDF")
            from tests.test_red_pen import _pdf_text

            assert "automatically" in _pdf_text(content)[0]
            assert alice.get(f"/api/scripts/{first.id}/marked.pdf").status_code == 409
            assert alice.get(f"/api/scripts/{second.id}/marked.pdf").status_code == 200
        sent = []
        monkeypatch.setattr(ipp, "capabilities", lambda uri: None)

        def submit(uri: str, data: bytes, title: str, duplex: bool) -> int:
            assert duplex
            sent.append(title)
            return 101

        monkeypatch.setattr(ipp, "submit", submit)
        monkeypatch.setattr(ipp, "job_state", lambda uri, number: 9)
        for _ in range(3):
            printing.tick(app.state.sessionmaker, local)
        assert len(sent) == 1
        assert alice.get(base + "/stack").json()["counts"]["printed"] == 1


def test_policy_is_opt_in_and_all_subjects_share_validation(app: FastAPI, world: World) -> None:
    alice = ApiUser(app, "alice")
    exam_id = make_ready_exam(alice, world.class_a.id)["id"]
    configs = get_registry().for_curriculum("cm_gce_ol")
    assert len(configs) >= 11
    with app.state.sessionmaker() as db:
        exam = db.get_one(Exam, exam_id)
        exam.questions[0].answer_space = "drawing"
        for subject in configs:
            exam.subject_code = subject.code
            spec = exam_spec(exam, "cm_gce_ol", visual=True)
            q = spec.questions[0]
            assert q.label == "1(a)"
            raw = json.dumps(
                {
                    "points": {
                        f"p{p.id}": {
                            "awarded_marks": 1,
                            "evidence": "upper edge",
                            "confidence": 0.97,
                            "error_category": "correct",
                        }
                        for p in q.points
                    }
                }
            )
            assert len(vision.parse(raw, q)) == len(q.points)
        exam.questions[0].points[0].rules = {"teacher_only": True}
        assert len(exam_spec(exam, "cm_gce_ol", visual=True).questions[0].points) == 1


@pytest.mark.parametrize("value", [2, -1, True, 0.5, "1"])
def test_visual_rejects_invalid_awards(value: object) -> None:
    q = QuestionSpec(1, "A", "Explain.", 1, (PointSpec(1, "Label", 1),))
    with pytest.raises(ModelOutputInvalidError):
        vision.parse(
            json.dumps(
                {
                    "points": {
                        "p1": {
                            "awarded_marks": value,
                            "evidence": "top edge",
                            "confidence": 0.97,
                            "error_category": "correct",
                        }
                    }
                }
            ),
            q,
        )


def test_no_hidden_answers_in_guidance() -> None:
    q = Question(max_half_marks=4, answer_space="working")
    lost: list[tuple[ErrorCategory | None, str]] = [(ErrorCategory.CONCEPTUAL_ERROR, "SECRET KEY")]
    assert "SECRET" not in coaching.advice(q, 2, lost, "en")
    assert "SECRET KEY" in coaching.advice(q, 2, lost, "fr", True)
    assert coaching.advice(q, 4, lost, "en") == ""


def test_retry_failed_only_and_preserve_held_or_confirmed(
    app: FastAPI, world: World, factory: Factory, settings: Settings
) -> None:
    from app.db.models import Job, JobStatus, JobType
    from app.services import jobs
    from app.services.ai_marking import transcribe_key

    alice = ApiUser(app, "alice")
    exam_id = make_ready_exam(alice, world.class_a.id)["id"]
    url = f"/api/exams/{exam_id}/stack/retry"
    students = [factory.student(world.class_a, code) for code in ["AAAAAA", "BBBBBB", "CCCCCC"]]
    with app.state.sessionmaker() as db:
        for i, student in enumerate(students):
            script = Script(
                exam_id=exam_id,
                student_id=student.id,
                status=ScriptStatus.WAITING if i != 1 else ScriptStatus.CONFIRMED,
                manual_reason="ai.no_answer_pages" if i == 2 else None,
            )
            db.add(script)
            db.flush()
            job = jobs.enqueue(
                db,
                JobType.TRANSCRIBE_SCRIPT,
                {"script_id": script.id},
                transcribe_key(script.id),
                max_attempts=settings.job_max_attempts,
            )
            job.status = JobStatus.FAILED
        db.commit()
    assert ApiUser(app, "bruno").post(url).status_code == 404
    assert alice.post(url).json() == {"queued": 1}
    assert alice.post(url).json() == {"queued": 0}
    with app.state.sessionmaker() as db:
        assert list(db.scalars(select(Job.status).order_by(Job.id))) == [
            JobStatus.QUEUED,
            JobStatus.FAILED,
            JobStatus.FAILED,
        ]


def test_stuck_scanner_batch_does_not_starve_next(
    app: FastAPI, world: World, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db.models import ScanBatch
    from app.services import scan_inbox

    with app.state.sessionmaker() as db:
        for i in range(2):
            db.add(
                ScanBatch(
                    school_id=world.school.id,
                    sha256=str(i) * 64,
                    source_name="example.pdf",
                    stored_path=f"{i}.pdf",
                )
            )
        db.commit()
    seen = []

    def crash(factory: Any, setting: Settings, batch_id: int) -> None:
        seen.append(batch_id)
        if len(seen) == 1:
            raise ValueError("broken source")

    monkeypatch.setattr(scan_inbox, "process", crash)
    poller = scan_inbox.InboxPoller()
    for _ in range(2):
        poller.tick(app.state.sessionmaker, settings)
    assert len(set(seen)) == 2
    with app.state.sessionmaker() as db:
        assert db.get_one(ScanBatch, seen[0]).status == "quarantine"


def test_assignment_hold_does_not_stop_other_students(
    app: FastAPI, world: World, factory: Factory
) -> None:
    from app.db.models import AnswerSheet, IntakePage, ScanBatch
    from app.services.answer_sheets import readiness

    alice = ApiUser(app, "alice")
    students = [factory.student(world.class_a, code) for code in ["AAAAAA", "BBBBBB"]]
    exam = make_ready_exam(alice, world.class_a.id)["id"]
    with app.state.sessionmaker() as db:
        master = AnswerSheet(exam_id=exam, token="x" * 20, layout="master", page_number=1)
        batch = ScanBatch(
            school_id=world.school.id,
            sha256="a" * 64,
            source_name="sample.pdf",
            stored_path="sample.pdf",
        )
        db.add_all([master, batch])
        db.flush()
        db.add(
            IntakePage(
                batch_id=batch.id,
                answer_sheet_id=master.id,
                source_index=1,
                image_path="example.png",
                thumb_path="thumb.png",
                width=800,
                height=1200,
                suggested_student_id=students[0].id,
                exam_id=exam,
                reason="unassigned",
            )
        )
        db.flush()
        assert readiness(db, exam, students[0].id) == ([], True)
        assert readiness(db, exam, students[1].id) == ([], False)


def test_bad_intake_record_cannot_cancel_other_jobs(
    app: FastAPI,
    settings: Settings,
    world: World,
    factory: Factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.models import Job

    alice = ApiUser(app, "alice")
    eid = make_ready_exam(alice, world.class_a.id)["id"]
    students = [factory.student(world.class_a, code) for code in ["AAAAAA", "BBBBBB", "CCCCCC"]]
    with app.state.sessionmaker() as db:
        db.get_one(Exam, eid).auto_start_marking = True
        db.add_all(
            [Script(exam_id=eid, student_id=s.id, status=ScriptStatus.WAITING) for s in students]
        )
        db.commit()

    def check(db: Any, exam: Exam, script: Script) -> bool:
        if script.student_id == students[1].id:
            raise ValueError("simulated damaged record")
        return not script.manual_reason

    monkeypatch.setattr(automatic_marking, "eligible", check)
    assert automatic_marking.tick(app.state.sessionmaker, settings) == 2
    assert automatic_marking.tick(app.state.sessionmaker, settings) == 0
    with app.state.sessionmaker() as db:
        scripts = list(db.scalars(select(Script).order_by(Script.id)))
        assert scripts[1].manual_reason == "ai.intake_check"
        assert {j.payload["script_id"] for j in db.scalars(select(Job))} == {
            scripts[0].id,
            scripts[2].id,
        }
