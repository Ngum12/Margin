"""The same database, issued pages and worker as the dashboard. Never contacts OpenAI."""

import json
from collections import Counter
from pathlib import Path
from threading import Barrier, Lock
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from PIL import ImageDraw
from sqlalchemy import select

from app.ai.openai_client import OpenAIClient
from app.ai.types import PointProposal
from app.config import Settings
from app.db.models import ErrorCategory as E
from app.db.models import Exam, Script, ScriptStatus
from app.services import automatic_marking, verification
from tests.conftest import World
from tests.factories import ApiUser, Factory, run_jobs
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages
from tests.test_openai_marking import configured
from tests.test_papers import _ingest, _ready_paper_exam


def read(cat: E, marks: int = 0, c: float = 0.99) -> tuple[PointProposal, ...]:
    return (PointProposal(1, marks, "L1 student response", c, cat),)


@pytest.mark.parametrize(
    ("first", "second", "third", "status", "calls"),
    [
        (read(E.CORRECT, 1), read(E.CORRECT, 1), None, "verified", 0),
        (read(E.CORRECT, 1), read(E.OMITTED), None, "split", 0),
        (read(E.TRANSCRIPTION_UNCERTAIN), read(E.TRANSCRIPTION_UNCERTAIN), None, "unreadable", 0),
        (read(E.OMITTED), read(E.OMITTED), read(E.CORRECT, 1), "split", 1),
        (
            read(E.CONCEPTUAL_ERROR),
            read(E.CONCEPTUAL_ERROR),
            read(E.CONCEPTUAL_ERROR),
            "verified",
            1,
        ),
        (read(E.OMITTED), read(E.CONCEPTUAL_ERROR), read(E.CONCEPTUAL_ERROR), "verified", 1),
        (read(E.OMITTED), read(E.OMITTED), read(E.TRANSCRIPTION_UNCERTAIN), "unreadable", 1),
        (read(E.CORRECT, 1, 0.64), read(E.CORRECT, 1), read(E.CORRECT, 1), "confidence", 1),
        (read(E.CORRECT, 1, 0.95), read(E.CORRECT, 1), None, "verified", 0),
    ],
)
def test_verification(
    first: verification.Reading,
    second: verification.Reading,
    third: verification.Reading | None,
    status: str,
    calls: int,
) -> None:
    check = Mock(return_value=third)
    point = verification.verify(first, second, check)[0]
    assert check.call_count == calls
    assert point.verification
    assert point.verification["status"] == status
    assert len(point.verification["checks"]) == calls + 2
    if status != "verified":
        assert point.confidence == 0
        assert point.error_category == E.TRANSCRIPTION_UNCERTAIN


@pytest.mark.parametrize("direct", [True, False])
def test_parallel_reviews_only_split_and_next_script_finishes(
    direct: bool,
    app: FastAPI,
    settings: Settings,
    world: World,
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = ApiUser(app, "alice")
    for code in ("AAAAAA", "BBBBBB"):
        factory.student(world.class_a, code, "Paper " + code)
    eid = _ready_paper_exam(alice, world.class_a.id)["id"]
    base = f"/api/exams/{eid}"
    paper = alice.get(base + "/paper").json()["settings"]
    alice.put(base + "/paper", json={**paper, "mode": "named", "continuation_sheets": 0})
    alice.post(base + "/paper/issue")
    pile = ScanBuilder()
    for image in render_pdf_pages(alice.get(base + "/paper.pdf").content):
        ImageDraw.Draw(image).line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
        pile.add(image)
    lock = Lock()
    barrier = Barrier(2, timeout=60)
    calls: Counter[int] = Counter()
    active = peak = 0

    def inspect(
        client: OpenAIClient, prompt: str, schema: dict[str, Any], images: list[bytes]
    ) -> str:
        nonlocal active, peak
        assert images
        assert "AAAAAA" not in prompt
        props = schema["properties"]["points"]["properties"]
        key = next(iter(props))
        maximum = props[key]["properties"]["awarded_marks"]["enum"][-1]
        with lock:
            active += 1
            peak = max(active, peak)
            calls[maximum] += 1
            attempt = calls[maximum]
            wait_here = sum(calls.values()) <= 2
        if wait_here:
            barrier.wait()
        with lock:
            active -= 1
        # Both scripts have an incorrect answer. One also has a disputed drawing.
        marks = 0 if maximum == 2 or (maximum == 3 and attempt == 1) else maximum
        return json.dumps(
            {
                "points": {
                    key: {
                        **(
                            {"risk": "clear", "relation": "supported"}
                            if "relation" in props[key]["required"]
                            else {}
                        ),
                        "awarded_marks": marks,
                        "confidence": 0.99,
                        "error_category": "correct" if marks else "conceptual_error",
                        "evidence": "L1 formula checked",
                    }
                }
            }
        )

    monkeypatch.setattr(OpenAIClient, "inspect", inspect)
    with FakeOllama() as fake:
        fake.default_reply = lambda body: json.dumps({"text": "local reading"})
        cfg = configured(settings).model_copy(
            update={
                "model_base_url": fake.url,
                "openai_parallel_questions": 2,
                "openai_direct_named": direct,
            }
        )
        if direct:
            monkeypatch.setattr(
                "app.worker.handlers.build_reader",
                Mock(side_effect=AssertionError("Unexpected local read")),
            )
        app.state.settings = cfg
        assert alice.put(base + "/stack", json={"mode": "pdf"}).status_code == 200
        _ingest(app, world, cfg, tmp_path / "test.pdf", pile.build())
        assert automatic_marking.tick(app.state.sessionmaker, cfg) == 2
        run_jobs(app)
    assert peak == 2
    assert calls == {1: 4, 2: 6, 3: 5}
    board = alice.get(base + "/stack").json()
    assert board["verification"] == {"verified": 5, "pending": 1, "rechecked": 3}
    assert board["counts"]["automatic"] == 1
    assert board["attention"][0]["reason"] == "split"
    # v9: the teacher sees why the point is held, and scripts stay apart from points.
    assert board["attention"][0]["cause"] == "contradictory_decisions"
    assert board["counts"]["points_pending"] == 1
    assert board["counts"]["ready_to_return"] == board["counts"]["ready"]
    assert board["counts"]["returned"] == 0
    with app.state.sessionmaker() as db:
        scripts = list(db.scalars(select(Script).order_by(Script.id)))
        assert scripts[0].status == ScriptStatus.AI_MARKED
        assert scripts[1].status == ScriptStatus.CONFIRMED
        assert db.get_one(Exam, eid).released_at is None
        path = f"/api/scripts/{scripts[0].id}"
    review = alice.get(path + "/review").json()
    checked = alice.get(f"/api/scripts/{scripts[1].id}/review").json()
    proof = checked["questions"][2]["points"][0]["verification"]
    assert proof["spatial_evidence"] == "L1 formula checked"
    assert "anchor" not in proof
    assert proof["hold_reason"] is None
    assert not review["can_confirm"]
    assert review["totals"]["decided_points"] == 2
    held = review["questions"][2]
    assert held["answer_page_ids"]
    assert held["guidance"] == ""
    assert review["totals"]["final_total"] is None
    point = held["points"][0]
    assert point["proposed_marks"] is None
    assert point["final_marks"] is None
    assert point["id"] == board["attention"][0]["point"]
    assert [r["marks"] for r in point["verification"]["checks"]] == [0, 3]
    assert point["verification"]["hold_reason"] == "contradictory_decisions"
    assert alice.post(path + "/accept-all").json()["accepted"] == 0
    assert alice.post(path + "/confirm").status_code == 409
    assert alice.get(path + "/f100c1").status_code == 409
    alice.put(path + "/decisions/" + str(point["id"]), json={"marks": 0})
    saved = alice.put(path + "/decisions/" + str(point["id"]), json={"marks": 3}).json()
    assert saved["can_confirm"]
    assert saved["questions"][2]["points"][0]["final_category"] == "correct"
    assert alice.post(path + "/confirm").status_code == 200
    assert not alice.get(base + "/stack").json()["attention"]


def test_decoders_do_not_inherit_cloud_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.pdf.runner import render_environment

    for key in ("MARGIN_OPENAI_API_KEY", "OPENAI_API_KEY", "margin_openai_api_key"):
        monkeypatch.setenv(key, "private-test")
    assert not any(k.upper().endswith("OPENAI_API_KEY") for k in render_environment())
