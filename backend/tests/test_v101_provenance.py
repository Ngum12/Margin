"""v10.1 truthful labelling: simulated results are labelled everywhere and never returned.

Real app, issued paper, scan inbox, worker, exports, virtual pen and print worker. The local
model is FakeOllama and the printer is a monkeypatched IPP; every reply here is SIMULATED
(the suite's PROVIDER_SIMULATION label), which is exactly the case under test.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from PIL import ImageDraw
from sqlalchemy import func, select

from app.config import Settings
from app.db.models import AuditEvent, Hardware, MarkDecision, PrintJob, Script, ScriptStatus
from app.services import automatic_marking, f100c1, ipp, printing
from tests.conftest import World
from tests.factories import ApiUser, Factory, run_jobs
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages
from tests.test_papers import _ingest, _ready_paper_exam


def _reply(body: dict[str, Any]) -> str:
    """SIMULATED: every criterion fully met, with line evidence."""
    schema = body["format"]["properties"]
    if "text" in schema:
        return json.dumps(
            {"text": "balanced equation", "orientation": "upright", "orientation_confidence": 1}
        )
    answers = {}
    for key, attrs in schema["points"]["properties"].items():
        row: dict[str, Any] = {
            "awarded_marks": attrs["properties"]["awarded_marks"]["enum"][-1],
            "confidence": 0.99,
            "error_category": "correct",
        }
        if "evidence_lines" in attrs["properties"]:
            row["evidence_lines"] = [1]
        else:
            row["evidence"] = "Label at upper left [SIMULATED]"
        answers[key] = row
    return json.dumps({"points": answers})


@pytest.mark.parametrize("mode", ["full", "f100c1"])
def test_simulated_results_are_labelled_and_never_returned(
    mode: str,
    app: FastAPI,
    settings: Settings,
    world: World,
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert settings.provider_simulation  # the suite's label: these replies are simulated
    alice = ApiUser(app, "alice")
    factory.student(world.class_a, "AAAAAA", "Example One")
    factory.student(world.class_a, "BBBBBB", "Example Two")
    exam_id = _ready_paper_exam(alice, world.class_a.id)["id"]
    base = f"/api/exams/{exam_id}"
    paper = alice.get(base + "/paper").json()["settings"]
    named = {**paper, "mode": "named", "continuation_sheets": 0}
    assert alice.put(base + "/paper", json=named).status_code == 200
    assert alice.post(base + "/paper/issue").status_code == 200
    pile = ScanBuilder()
    for image in render_pdf_pages(alice.get(base + "/paper.pdf").content):
        ImageDraw.Draw(image).line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
        pile.add(image)
    with app.state.sessionmaker() as db:
        db.add(Hardware(school_id=world.school.id, printer_uri="ipp://192.168.0.9/ipp/print"))
        db.commit()
    sent: list[str] = []

    def submit(uri: str, data: bytes, title: str, duplex: bool) -> int:
        sent.append(title)
        return 7

    monkeypatch.setattr(ipp, "capabilities", lambda uri: None)
    monkeypatch.setattr(ipp, "submit", submit)
    monkeypatch.setattr(ipp, "job_state", lambda uri, number: 9)
    with FakeOllama() as fake:
        fake.default_reply = _reply
        local = settings.model_copy(
            update={"ai_backend": "ollama", "model_base_url": fake.url, "marker_evidence": "lines"}
        )
        app.state.settings = local
        assert alice.put(base + "/stack", json={"mode": mode}).status_code == 200
        _ingest(app, world, local, tmp_path / "pile.pdf", pile.build())
        for _ in range(3):
            automatic_marking.tick(app.state.sessionmaker, local)
            run_jobs(app)
        with app.state.sessionmaker() as db:
            scripts = list(db.scalars(select(Script).order_by(Script.id)))
            assert [s.status for s in scripts] == [ScriptStatus.CONFIRMED] * 2
            provenance = set(db.scalars(select(MarkDecision.provenance)))
            assert provenance == {"simulated"}
            ids = [s.id for s in scripts]
        board = alice.get(base + "/stack").json()
        assert board["simulated"] == 2
        # Labelled on review, results and the export (EN labels: the teacher's language).
        assert all(alice.get(f"/api/scripts/{i}/review").json()["simulated"] for i in ids)
        results = alice.get(base + "/results").json()
        assert results["simulated_count"] == 2
        assert all(row["simulated"] for row in results["rows"])
        assert (
            "Simulated model replies: not live AI marking" in alice.get(base + "/results.csv").text
        )
        # Never a real return: no automatic print, no requested print, no release.
        with app.state.sessionmaker() as db:
            assert db.scalar(select(func.count()).select_from(PrintJob)) == 0
            held = db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.action == "return_held_simulated")
            )
            assert held == (2 if mode == "full" else 0)
        requested = alice.post(
            "/api/print-jobs",
            json={"exam_id": exam_id, "request_key": "simulated-print-0001", "kind": "feedback"},
        )
        assert requested.status_code == 409
        assert requested.json()["code"] == "print.simulated"
        released = alice.put(base + "/release", json={"released": True})
        assert released.status_code == 409
        assert released.json()["code"] == "portal.simulated"
        if mode == "f100c1":
            # The virtual pen still plans, and says the plan came from simulated replies.
            assert f100c1.tick(app.state.sessionmaker, local)
            plan = alice.get(f"/api/scripts/{ids[0]}/f100c1").json()
            assert plan["simulated"] is True
        # Revalidated at output: a job that bypassed the request check is failed, not sent.
        with app.state.sessionmaker() as db:
            db.add(
                PrintJob(
                    school_id=world.school.id,
                    requested_by_id=world.teacher_a.id,
                    exam_id=exam_id,
                    request_key="direct:simulated",
                    script_ids=ids,
                    confirmation_versions={},
                    printer_uri="ipp://192.168.0.9/ipp/print",
                    duplex=False,
                )
            )
            db.commit()
        for _ in range(3):
            printing.tick(app.state.sessionmaker, local)
        with app.state.sessionmaker() as db:
            job = db.scalars(select(PrintJob)).one()
            assert (job.status, job.error_code) == ("failed", "print.simulated")
        assert sent == []
