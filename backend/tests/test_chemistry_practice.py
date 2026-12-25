"""Exercise the packaged stack via HTTP and the worker. No external network or real marks."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from threading import Lock
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

import practice
from app.ai.openai_client import OpenAIClient
from app.config import Settings
from app.db.models import MarkDecision, Page, Script, ScriptStatus, Transcription
from app.services import automatic_marking
from tests.factories import PASSWORD, ApiUser, run_jobs, upload_pdf
from tests.test_openai_marking import configured, envelope


def test_six_chemistry_papers(
    app: FastAPI, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = configured(settings).model_copy(update={"openai_direct_named": True})
    app.state.settings = cfg
    # Reuse the isolated test schema, including the same registered sheets.
    monkeypatch.setattr(practice, "ROOT", tmp_path)
    monkeypatch.setattr(
        practice,
        "get_settings",
        lambda: cfg.model_copy(update={"data_dir": tmp_path / "practice-data"}),
    )
    monkeypatch.setattr(practice, "migrate", lambda: None)
    monkeypatch.setattr(practice, "make_engine", lambda settings: app.state.engine)
    practice.setup(PASSWORD, approve=True)  # v10: the explicit practice teacher approval
    practice.setup()
    seen: Counter[str] = Counter()
    lock = Lock()

    def response(client: OpenAIClient, body: dict[str, Any]) -> dict[str, Any]:
        assert body["store"] is False
        assert "Paper C" not in body["instructions"]
        props = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        spatial = "relation" in next(iter(props.values()))["required"]
        assert len(body["input"][0]["content"]) == (3 if spatial else 1)
        img = body["input"][0]["content"][0]["image_url"]
        key = hashlib.sha256(img.encode()).hexdigest()
        with lock:
            seen[key] += 1
            attempt = seen[key]
            index = list(seen).index(key)
        points = {}
        for i, k in enumerate(props):
            # Force one disagreement and one consistently zero question.
            mark = 0 if index == 11 or (index == 0 and i == 0 and attempt == 1) else 1
            points[k] = {
                **(
                    {"risk": "clear", "relation": "supported" if mark else "contradicted"}
                    if spatial
                    else {}
                ),
                "target": [0, 0, 0],
                "awarded_marks": mark,
                "confidence": 0.99,
                "error_category": "correct" if mark else "conceptual_error",
                "evidence": "L1 synthetic worker test",
            }
        return envelope(json.dumps({"points": points}))

    monkeypatch.setattr(OpenAIClient, "_request", response)
    teacher = ApiUser(app, "teacher")
    path = "/api/exams/1/stack"
    assert teacher.put(path, json={"mode": "pdf"}).status_code == 200
    uploaded = upload_pdf(teacher, 1, (tmp_path / "Practice-stack.pdf").read_bytes())
    assert uploaded.is_success, uploaded.text
    assert automatic_marking.tick(app.state.sessionmaker, cfg) == 6
    run_jobs(app)
    board = teacher.get(path).json()
    assert board["counts"]["received"] == 6
    assert board["counts"]["automatic"] == 5
    assert board["counts"]["review"] == 1
    assert board["unplaced"] == 0
    assert board["verification"]["verified"] == 119
    assert board["verification"]["pending"] == 1
    assert len(seen) == 48
    assert sum(seen.values()) == 103  # two per question, six diagrams and one other zero
    with app.state.sessionmaker() as db:
        assert db.scalar(select(func.count(Page.id))) == 18
        assert db.scalar(select(func.count(MarkDecision.id))) == 120
        assert not db.scalar(select(func.count(Transcription.id)))
        confirmed = db.scalar(select(Script.id).where(Script.status == ScriptStatus.CONFIRMED))
    hold = board["attention"][0]["id"]
    review = teacher.get(f"/api/scripts/{hold}/review").json()
    assert review["totals"]["final_total"] is None
    assert review["totals"]["decided_points"] == 19
    assert not review["can_confirm"]
    assert not teacher.get(f"/api/scripts/{hold}/marked.pdf").is_success
    assert teacher.get(f"/api/scripts/{confirmed}/marked.pdf").content.startswith(b"%PDF")
