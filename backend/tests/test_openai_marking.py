"""No credentials or real external requests. Exercise the real worker, scans and HTTP format."""

import base64
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import zxingcpp
from fastapi import FastAPI
from PIL import Image, ImageDraw
from pydantic import SecretStr
from sqlalchemy import select

from app.ai.openai_client import OpenAIClient
from app.ai.types import ModelOutputInvalidError, ModelUnavailableError
from app.config import Settings
from app.db.models import MarkDecision, Script, ScriptStatus
from app.services import automatic_marking, vision
from app.startup_checks import UnsafeConfigurationError, check_startup_safety
from app.worker.handlers import mark_script
from tests.conftest import World
from tests.factories import ApiUser, Factory, run_jobs
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages
from tests.test_papers import _ingest, _ready_paper_exam

DUMMY = "test-private-value"


def configured(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "ai_backend": "ollama",
            "marking_provider": "openai",
            "openai_api_key": SecretStr(DUMMY),
        }
    )


def envelope(raw: str, model: str = "gpt-6-luna") -> dict[str, Any]:
    return {
        "model": model,
        "status": "completed",
        "error": None,
        "output": [
            {"type": "reasoning"},
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": raw}],
            },
        ],
    }


def test_cloud_requires_explicit_authorisation_and_key(settings: Settings) -> None:
    cloud = configured(settings)
    check_startup_safety(cloud)
    assert cloud.active_marker == "gpt-6-luna"
    assert DUMMY not in repr(cloud) + cloud.model_dump_json()
    for key in ["", "bad\r\nHeader: bad"]:
        bad = cloud.model_copy(update={"openai_api_key": SecretStr(key)})
        with pytest.raises(UnsafeConfigurationError):
            check_startup_safety(bad)
        with pytest.raises(ModelUnavailableError):
            OpenAIClient(bad)
    with patch("http.client.HTTPSConnection") as conn:
        for update in [{"ai_backend": "mock"}, {"marking_provider": "ollama"}]:
            local = cloud.model_copy(update=update)
            assert not local.cloud_marking
            with pytest.raises(ModelUnavailableError):
                OpenAIClient(local)
        conn.assert_not_called()


@pytest.mark.parametrize("status", [302, 401, 403, 404, 410, 429, 500, 503])
def test_no_redirects_or_leaked_errors(app: FastAPI, settings: Settings, status: int) -> None:
    # v10.1: every request first passes the shared budget, which lives in the database.
    with patch("http.client.HTTPSConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = status
        response.read.return_value = b"secret answer"
        with pytest.raises(ModelUnavailableError, match=f"^openai_http_{status}$"):
            OpenAIClient(configured(settings)).inspect("private", {}, [b"image"])
        response.read.assert_not_called()
        conn.assert_called_once_with("api.openai.com", 443, timeout=settings.model_timeout_seconds)
        conn.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    "data",
    [
        {},
        {**envelope("{}"), "status": "incomplete"},
        {
            **envelope("{}"),
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "refusal"}],
                }
            ],
        },
        envelope('{"points": {}, "points": {}}'),
    ],
)
def test_invalid_responses_rejected(data: dict[str, Any], settings: Settings) -> None:
    with (
        patch.object(OpenAIClient, "_request", return_value=data),
        pytest.raises(ModelOutputInvalidError),
    ):
        OpenAIClient(configured(settings)).inspect("question", {}, [b"image"])


def test_model_identity_is_checked(settings: Settings) -> None:
    cloud = OpenAIClient(configured(settings))
    with patch.object(
        OpenAIClient,
        "_request",
        side_effect=[
            envelope("{}", "gpt-6-luna-2026-09-01"),
            envelope("{}", "gpt-6-luna-2026-09-02"),
            envelope("{}", "gpt-other"),
        ],
    ):
        cloud.inspect("q", {}, [b"crop"])
        assert cloud.model.version == "openai:gpt-6-luna-2026-09-01"
        for _ in range(2):
            with pytest.raises(ModelUnavailableError, match="version_changed"):
                cloud.inspect("q", {}, [b"crop"])


@pytest.mark.parametrize("replace", [True, False])
def test_cloud_issued_paper_checkpoint_and_replacement(
    app: FastAPI, settings: Settings, world: World, factory: Factory, tmp_path: Path, replace: bool
) -> None:
    alice = ApiUser(app, "alice")
    factory.student(world.class_a, "AAAAAA", "Private Example")
    eid = _ready_paper_exam(alice, world.class_a.id)["id"]
    base = f"/api/exams/{eid}"
    paper = alice.get(base + "/paper").json()["settings"]
    assert (
        alice.put(
            base + "/paper", json={**paper, "mode": "named", "continuation_sheets": 0}
        ).status_code
        == 200
    )
    alice.post(base + "/paper/issue")
    pile = ScanBuilder()
    for image in render_pdf_pages(alice.get(base + "/paper.pdf").content):
        ImageDraw.Draw(image).line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
        pile.add(image)
    calls: list[str] = []

    def response() -> Any:
        method, path = connection.request.call_args.args
        kwargs = connection.request.call_args.kwargs
        assert kwargs["headers"]["Authorization"] == "Bearer " + DUMMY
        if method == "GET":
            assert path == "/v1/models/gpt-6-luna"
            assert kwargs["body"] is None
            reply = {"id": "gpt-6-luna", "shutdown_date": "2032-01-01"}
        else:
            assert (method, path) == ("POST", "/v1/responses")
            body = json.loads(kwargs["body"])
            assert body["store"] is False
            assert "Private Example" not in body["instructions"]
            assert "local transcription" not in body["instructions"]
            assert "AAAAAA" not in body["instructions"]
            assert body["text"]["format"]["strict"] is True
            for part in body["input"][0]["content"]:
                assert part["image_url"].startswith("data:image/jpeg;base64,")
                with Image.open(
                    io.BytesIO(base64.b64decode(part["image_url"].split(",")[1]))
                ) as crop:
                    assert not zxingcpp.read_barcodes(crop)
            calls.append(body["model"])
            if len(calls) == 3:
                wire.status = 404
                return wire
            schema = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
            points = {
                key: {
                    "awarded_marks": attr["properties"]["awarded_marks"]["enum"][-1],
                    **(
                        {"risk": "clear", "relation": "supported"}
                        if "relation" in attr["required"]
                        else {}
                    ),
                    "evidence": "L1 visible working",
                    "confidence": 0.99,
                    "error_category": "correct",
                }
                for key, attr in schema.items()
            }
            reply = envelope(json.dumps({"points": points}), body["model"])
        wire.status = 200
        wire.read.return_value = json.dumps(reply).encode()
        return wire

    with FakeOllama() as fake, patch("http.client.HTTPSConnection") as conn:
        connection = conn.return_value
        wire = connection.getresponse.return_value
        connection.getresponse.side_effect = response
        fake.default_reply = lambda body: json.dumps({"text": "local transcription"})
        # Serialize this fault-injection test so call three is the first read of question two.
        cloud = configured(settings).model_copy(
            update={"model_base_url": fake.url, "openai_parallel_questions": 1}
        )
        app.state.settings = cloud
        status = alice.get("/api/system/status")
        assert status.json()["marker_model"] == "gpt-6-luna"
        assert status.json()["marker_model_installed"]
        assert status.json()["marker_shutdown_date"] == "2032-01-01"
        assert DUMMY not in status.text
        assert alice.put(base + "/stack", json={"mode": "pdf"}).status_code == 200
        _ingest(app, world, cloud, tmp_path / "cloud.pdf", pile.build())
        assert automatic_marking.tick(app.state.sessionmaker, cloud) == 1
        run_jobs(app)
        with app.state.sessionmaker() as db:
            script = db.scalars(select(Script)).one()
            assert script.status == ScriptStatus.TRANSCRIBED
            assert len(list(db.scalars(select(MarkDecision)))) == 1
            sid = script.id
        active = cloud.model_copy(update={"openai_model": "gpt-replacement"}) if replace else cloud
        app.state.settings = active
        assert alice.get(base + "/stack").json()["policy_changed"] is replace
        mark_script(app.state.sessionmaker, active, {"script_id": sid})
        mark_script(app.state.sessionmaker, active, {"script_id": sid})
        with app.state.sessionmaker() as db:
            script = db.get_one(Script, sid)
            assert script.ai_run == int(replace)
            assert script.automatic is not replace
            assert script.status == (ScriptStatus.AI_MARKED if replace else ScriptStatus.CONFIRMED)
            rows = list(
                db.scalars(select(MarkDecision).where(MarkDecision.ai_run == script.ai_run))
            )
            assert len(rows) == 3
            assert all(
                r.model_name == active.openai_model and r.prompt_version == vision.CLOUD_VERSION
                for r in rows
            )
            assert calls[3:] == [active.openai_model] * (7 if replace else 5)


def test_cloud_never_falls_back_to_sending_a_whole_page(
    app: FastAPI, settings: Settings, world: World, factory: Factory
) -> None:
    from app.db.models import Exam
    from app.services.ai_marking import exam_spec

    alice = ApiUser(app, "alice")
    student = factory.student(world.class_a, "AAAAAA", "Private Example")
    eid = _ready_paper_exam(alice, world.class_a.id)["id"]
    cloud = configured(settings)
    client = OpenAIClient(cloud)
    with app.state.sessionmaker() as db, patch.object(client, "inspect") as send:
        exam = db.get_one(Exam, eid)
        script = Script(exam_id=eid, student_id=student.id)
        spec = exam_spec(exam, "cm_gce_ol", visual=True)
        with pytest.raises(ModelOutputInvalidError, match="visual_alignment"):
            vision.assess(db, cloud, script, exam.questions[0], spec, client.model, client)
        send.assert_not_called()
        raw = json.dumps(
            {
                "points": {
                    f"p{spec.questions[0].points[0].id}": {
                        "awarded_marks": 0,
                        "error_category": "correct",
                        "confidence": 1,
                        "evidence": "L1 correct",
                    }
                }
            }
        )
        send.return_value = raw
        with (
            patch.object(vision, "regions", return_value=[b"crop"]),
            pytest.raises(ModelOutputInvalidError, match="conflicting_score"),
        ):
            vision.assess(db, cloud, script, exam.questions[0], spec, client.model, client)
        assert send.call_count == 1 + settings.model_output_retries


def test_windows_launcher_override(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    from app.ai.factory import build_marker

    select_marker = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/run.py"))[
        "_select_marker"
    ]
    env = {"MARGIN_AI_BACKEND": "mock"}
    select_marker(env, None)
    assert env == {"MARGIN_AI_BACKEND": "mock"}
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt: DUMMY)
    select_marker(env, "gpt-6-luna")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    selected = build_marker(Settings(_env_file=None))
    assert isinstance(selected, OpenAIClient)
    assert selected.name == "gpt-6-luna"
    select_marker(env, "ollama")
    assert env["MARGIN_MARKING_PROVIDER"] == "ollama"
    with pytest.raises(SystemExit):
        select_marker(env, "https://other.invalid")
