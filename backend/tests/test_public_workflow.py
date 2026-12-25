"""The whole public journey from an empty folder, through the real services (v10.2).

Command line set-up, dashboard API, guide import, approval, printed paper, scanned stack, worker,
ledger, teacher review, virtual pen, results and exports. Nothing private is needed.

Both models are fakes: the cloud transport is patched and the local reader is a loopback server.
Their replies are SIMULATED. This proves the software path, never the quality of a real model."""

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PIL import ImageDraw
from sqlalchemy import select

from app import cli
from app.config import Settings, get_settings
from app.db.models import Exam, ProviderRequest, Script
from app.main import create_app
from app.services import automatic_marking, budget, f100c1, vision
from tests.factories import PASSWORD, ApiUser, approve_guide, run_jobs, upload_pdf
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages

KEY = "sk-test-not-a-real-key-4242"
GUIDE = {
    "questions": [
        {
            "label": "1(a)",
            "prompt_text": "State two uses of water at home.",
            "max_marks": 2,
            "points": [
                {"description": "Drinking or cooking", "marks": 1},
                {"description": "Washing or cleaning", "marks": 1},
            ],
        },
        {
            "label": "1(b)",
            "prompt_text": "Name the gas plants take in to make food.",
            "max_marks": 1,
            "points": [{"description": "Carbon dioxide", "marks": 1}],
        },
        {
            "label": "2",
            "prompt_text": "What do roots do for a plant?",
            "max_marks": 1,
            "points": [{"description": "Take in water or minerals", "marks": 1}],
        },
    ]
}


@pytest.fixture
def ollama() -> Iterator[FakeOllama]:
    with FakeOllama() as fake:

        def local(body: dict[str, Any]) -> str:
            properties = body.get("format", {}).get("properties", {})
            if "questions" in properties:
                return json.dumps(GUIDE)
            if "name" in properties:
                return json.dumps(dict.fromkeys(properties, ""))
            return json.dumps({"text": "simulated transcription"})

        fake.default_reply = local
        yield fake


@pytest.fixture
def installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ollama: FakeOllama
) -> Iterator[Settings]:
    """A new installation, configured only through its environment, as the README says."""
    for name, value in {
        "MARGIN_ENV": "test",
        "MARGIN_DATA_DIR": str(tmp_path / "data"),
        "MARGIN_AI_BACKEND": "ollama",
        "MARGIN_MODEL_BASE_URL": ollama.url,
        "MARGIN_MARKING_PROVIDER": "openai",
        "MARGIN_OPENAI_API_KEY": KEY,
        "MARGIN_OPENAI_PRICE_INPUT_USD_PER_MTOK": "0.125",
        "MARGIN_OPENAI_PRICE_OUTPUT_USD_PER_MTOK": "0.5",
        "ADMIN_PW": PASSWORD,
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    assert cli.main(["migrate"]) == 0
    assert cli.main(["init-school", "--name", "Example School", "--country", "Cameroon"]) == 0
    admin = ["--username", "admin", "--display-name", "Admin", "--role", "admin"]
    assert cli.main(["create-user", *admin, "--password-env", "ADMIN_PW"]) == 0
    yield get_settings()
    get_settings.cache_clear()


def test_from_an_empty_folder_to_an_exported_marked_paper(
    installed: Settings, ollama: FakeOllama
) -> None:
    app = create_app(installed)
    admin = ApiUser(app, "admin")

    # The administrator sees a locked cloud, then authorises an amount.
    assert admin.get("/api/cloud").json()["state"] == "not_authorised"
    authorised = admin.put(
        "/api/cloud/budget", json={"limit_usd": "2.00", "expected_usd": "0", "confirm": True}
    )
    assert authorised.json()["state"] == "ready", authorised.text

    # Staff, class and candidates.
    created = admin.post(
        "/api/users",
        json={
            "username": "teacher",
            "display_name": "Teacher",
            "password": PASSWORD,
            "role": "teacher",
            "preferred_language": "en",
        },
    )
    assert created.status_code == 201, created.text
    school_class = admin.post(
        "/api/classes",
        json={
            "name": "Form 1",
            "academic_year": "2026/2027",
            "teacher_id": created.json()["id"],
        },
    ).json()
    names = ["Example One", "Example Two"]
    added = admin.post(f"/api/classes/{school_class['id']}/students", json={"names": names})
    assert added.status_code == 201, added.text

    # The teacher creates an exam and imports a guide. An import never saves or approves it.
    teacher = ApiUser(app, "teacher")
    exam = teacher.post(
        "/api/exams",
        json={"class_id": school_class["id"], "subject_code": "biology", "title": "Plants"},
    ).json()
    base = f"/api/exams/{exam['id']}"
    sent = teacher.post(
        base + "/scheme-documents?suffix=.txt&kind=scheme", content=b"1(a) uses of water, 2 marks"
    )
    assert sent.status_code == 202, sent.text
    run_jobs(app)
    document = teacher.get(base + "/scheme-documents").json()[0]
    assert document["status"] == "ready", document
    assert teacher.get(base).json()["questions"] == []
    saved = teacher.put(base + "/mark-scheme", json=document["proposal"])
    assert saved.status_code == 200, saved.text
    assert teacher.post(base + "/paper/issue").status_code == 409  # not approved yet
    assert approve_guide(teacher, exam["id"])["status"] == "ready"

    # Named papers, answered by hand and scanned as one stack.
    paper = teacher.get(base + "/paper").json()["settings"]
    named = teacher.put(base + "/paper", json={**paper, "mode": "named", "continuation_sheets": 0})
    assert named.status_code == 200, named.text
    assert teacher.post(base + "/paper/issue").status_code == 200
    assert teacher.put(base + "/stack", json={"mode": "f100c1"}).status_code == 200
    pile = ScanBuilder()
    printed = render_pdf_pages(teacher.get(base + "/paper.pdf").content)
    assert len(printed) == len(names)  # one page each
    for number, image in enumerate(printed):
        draw, mm = ImageDraw.Draw(image), image.width / 210
        for line in range(12):  # every student writes something different in every answer
            at = ((30 + 8 * number) * mm, (60 + 16 * line) * mm)
            draw.text(at, f"answer {number}{line}", fill="blue", font_size=4 * mm)
        pile.add(image)

    # What the simulated examiner sees, by the exact picture it is sent.
    seen: dict[str, tuple[str, str]] = {}

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        who, label = seen[body["input"][0]["content"][0]["image_url"].split(",", 1)[1]]
        schema = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        points = {}
        for key, attr in schema.items():
            wrong = (who, label) == ("Example One", "1(b)")
            unsure = (who, label) == ("Example Two", "2")
            row: dict[str, Any] = {
                "awarded_marks": 0 if wrong else 1,
                "confidence": 0.6 if unsure else 0.99,
                "error_category": "conceptual_error" if wrong else "correct",
                "evidence": "L1 simulated observation",
            }
            optional = {
                "relation": "contradicted" if wrong else "supported",
                "risk": "clear",
                "target": [1, 500, 500],
                "continues": "no",
            }
            row |= {k: v for k, v in optional.items() if k in attr["properties"]}
            points[key] = row
        return {
            "model": body["model"],
            "status": "completed",
            "error": None,
            "usage": {"input_tokens": 1000, "output_tokens": 200},
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": json.dumps({"points": points})}],
                }
            ],
        }

    paid = 0
    with patch("http.client.HTTPSConnection") as https:
        connection = https.return_value
        wire = connection.getresponse.return_value

        def respond() -> Any:
            nonlocal paid
            wire.status = 200
            if connection.request.call_args.args[0] == "GET":
                wire.read.return_value = b'{"id": "gpt-6-luna"}'
            else:
                paid += 1
                body = json.loads(connection.request.call_args.kwargs["body"])
                assert not any(name in json.dumps(body) for name in names)
                wire.read.return_value = json.dumps(reply(body)).encode()
            return wire

        connection.getresponse.side_effect = respond
        assert upload_pdf(teacher, exam["id"], pile.build()).status_code == 202
        with app.state.sessionmaker() as db:
            for script in db.scalars(select(Script)):
                for question in db.get_one(Exam, exam["id"]).questions:
                    crop = vision.regions(db, script, question, installed)[0]
                    key = base64.b64encode(crop).decode()
                    seen[key] = (str(script.student.display_name), question.label)
        assert len(seen) == 6
        for _ in range(3):
            automatic_marking.tick(app.state.sessionmaker, installed)
            run_jobs(app)

    with app.state.sessionmaker() as db:
        ids = {str(s.student.display_name): s.id for s in db.scalars(select(Script))}
    one, two = (f"/api/scripts/{ids[name]}" for name in names)

    # A clear script is finished; an uncertain answer waits for the teacher, without a mark.
    assert teacher.get(one + "/review").json()["script"]["status"] == "confirmed"
    waiting = teacher.get(two + "/review").json()
    assert waiting["script"]["status"] == "ai_marked"
    open_points = [p for q in waiting["questions"] for p in q["points"] if p["final_marks"] is None]
    assert len(open_points) == 1
    assert teacher.post(two + "/confirm").status_code == 409
    decided = teacher.put(
        f"{two}/decisions/{open_points[0]['id']}", json={"marks": 1, "category": "correct"}
    )
    assert decided.status_code == 200, decided.text
    confirmed = teacher.post(two + "/confirm")
    assert confirmed.status_code == 200, confirmed.text

    # The virtual pen plans ticks, a cross, scores and at most one short remark.
    assert f100c1.tick(app.state.sessionmaker, installed)
    assert f100c1.tick(app.state.sessionmaker, installed)
    drawn = {}
    for name, url in zip(names, (one, two), strict=True):
        plan = teacher.get(url + "/f100c1")
        assert plan.status_code == 200, plan.text
        drawn[name] = [item for page in plan.json()["pages"] for item in page["items"]]
    kinds = {n: [i["kind"] for i in items] for n, items in drawn.items()}
    assert kinds["Example One"].count("tick") == 3
    assert kinds["Example One"].count("cross") == 1
    assert kinds["Example Two"].count("tick") == 4
    assert "cross" not in kinds["Example Two"]
    remarks = [i for i in drawn["Example One"] if i["kind"] == "comment"]
    assert len(remarks) == 1
    assert remarks[0]["text"] == "Revisit this idea and check each step."

    # Results and exports.
    rows = teacher.get(base + "/results").json()
    text = json.dumps(rows)
    assert all(name in text for name in names)
    csv = teacher.get(base + "/results.csv")
    assert csv.status_code == 200
    assert "Example One" in csv.text
    for url in (one, two):
        assert teacher.get(url + "/marked.pdf").content.startswith(b"%PDF")

    # Every simulated paid request is in the ledger, at the approved prices, and nothing else.
    with app.state.sessionmaker() as db:
        ledger = list(
            db.scalars(select(ProviderRequest).where(ProviderRequest.scope == budget.CLOUD))
        )
    assert len(ledger) == paid > 0
    assert {r.status for r in ledger} == {"settled"}
    shown = admin.get("/api/cloud").json()
    assert shown["spent"] == pytest.approx(paid * (1000 * 0.125 + 200 * 0.5) / 1e6)
    assert shown["pending"] == shown["unconfirmed"] == 0
    assert KEY not in admin.get("/api/cloud").text


def test_a_drafted_guide_is_a_proposal_the_teacher_must_save_and_approve(
    installed: Settings,
) -> None:
    app = create_app(installed)
    admin = ApiUser(app, "admin")
    me = admin.get("/api/auth/me").json()["user"]
    school_class = admin.post(
        "/api/classes",
        json={"name": "Form 1", "academic_year": "2026/2027", "teacher_id": me["id"]},
    ).json()
    exam = admin.post(
        "/api/exams",
        json={"class_id": school_class["id"], "subject_code": "biology", "title": "Plants"},
    ).json()
    base = f"/api/exams/{exam['id']}"
    questions = {"questions": [{**q, "points": []} for q in GUIDE["questions"]]}
    assert admin.put(base + "/mark-scheme", json=questions).status_code == 200
    # Drafted by the school's own model, so it needs no cloud amount.
    requested = admin.post(base + "/paper/scheme-draft")
    assert requested.status_code == 202, requested.text
    run_jobs(app)
    draft = admin.get(base + "/scheme-documents").json()[0]
    assert (draft["kind"], draft["status"]) == ("scheme_draft", "ready")
    stored = admin.get(base).json()
    assert [q["points"] for q in stored["questions"]] == [[], [], []]  # nothing was saved
    assert stored["status"] == "draft"
    assert admin.put(base + "/mark-scheme", json=draft["proposal"]).status_code == 200
    assert admin.post(base + "/paper/issue").status_code == 409  # still not approved
    assert approve_guide(admin, exam["id"])["status"] == "ready"
    assert admin.post(base + "/paper/issue").status_code == 200
