"""v10 workstream 3: every verification read observes the answer without being told an earlier
reading. Each simulated reply carries a unique evidence token. No later request may contain an
earlier reply's token or its proposed marks. Simulated replies only: no network, no key."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from threading import Lock
from typing import Any

import pytest
from fastapi import FastAPI

import practice
from app.ai.openai_client import OpenAIClient
from app.config import Settings
from app.services import automatic_marking
from tests.factories import PASSWORD, ApiUser, run_jobs, upload_pdf
from tests.test_openai_marking import configured, envelope


def test_verification_reads_are_blind_to_earlier_readings(
    app: FastAPI, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = configured(settings).model_copy(update={"openai_direct_named": True})
    app.state.settings = cfg
    monkeypatch.setattr(practice, "ROOT", tmp_path)
    monkeypatch.setattr(
        practice,
        "get_settings",
        lambda: cfg.model_copy(update={"data_dir": tmp_path / "practice-data"}),
    )
    monkeypatch.setattr(practice, "migrate", lambda: None)
    monkeypatch.setattr(practice, "make_engine", lambda settings: app.state.engine)
    practice.setup(PASSWORD, approve=True)
    seen: Counter[str] = Counter()
    lock = Lock()
    sent: list[str] = []  # every request body, in arrival order
    tokens: list[tuple[int, str]] = []  # (request index, token) of every reply

    def response(client: OpenAIClient, body: dict[str, Any]) -> dict[str, Any]:
        text = json.dumps(body)
        props = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        spatial = "relation" in next(iter(props.values()))["required"]
        img = body["input"][0]["content"][0]["image_url"]
        key = hashlib.sha256(img.encode()).hexdigest()
        with lock:
            seen[key] += 1
            attempt = seen[key]
            index = list(seen).index(key)
            number = len(sent)
            sent.append(text)
        points = {}
        for i, k in enumerate(props):
            # Disagreements and zeros, so second, third and focused reads all happen.
            mark = 0 if index % 5 == 1 or (i == 0 and attempt == 1 and index % 3 == 0) else 1
            token = f"EVIDTOKEN{number:04d}x{i}"
            with lock:
                tokens.append((number, token))
            points[k] = {
                **(
                    {"risk": "clear", "relation": "supported" if mark else "contradicted"}
                    if spatial
                    else {}
                ),
                "target": [0, 0, 0],
                "awarded_marks": mark,
                "confidence": 0.99 if attempt == 1 else 0.97,
                "error_category": "correct" if mark else "conceptual_error",
                "evidence": f"L1 {token} synthetic",
            }
        return envelope(json.dumps({"points": points}))

    monkeypatch.setattr(OpenAIClient, "_request", response)
    teacher = ApiUser(app, "teacher")
    assert teacher.put("/api/exams/1/stack", json={"mode": "pdf"}).status_code == 200
    uploaded = upload_pdf(teacher, 1, (tmp_path / "Practice-stack.pdf").read_bytes())
    assert uploaded.is_success, uploaded.text
    assert automatic_marking.tick(app.state.sessionmaker, cfg) == 6
    run_jobs(app)
    # Enough reads to make the test meaningful: rechecks of the same answer happened.
    assert max(seen.values()) >= 3
    assert len(sent) > len(seen)
    for number, token in tokens:
        for later in sent[number + 1 :]:
            assert token not in later
    for body in sent:
        assert "EVIDTOKEN" not in body
        assert 'awarded_marks": 0' not in body
        assert 'awarded_marks": 1' not in body
