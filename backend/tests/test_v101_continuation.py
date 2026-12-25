"""v10.1 G-D02-1: a script is complete before it is confirmed.

Real app, database, issued question paper, QR renderer, scan inbox and worker. Only the two
provider transports are replaced: the cloud marker (HTTPS, patched at http.client) and the
local reader (loopback FakeOllama). Every observation here is SIMULATED and generated from
the synthetic pages drawn in the test; nothing is a real student or a real model reply.

Student "Example One" writes part of the last answer on the issued continuation sheet; the
answer box itself says so. Student "Example Two" answers everything in the boxes.
"""

import base64
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import zxingcpp
from fastapi import FastAPI
from PIL import Image, ImageDraw, ImageStat
from pydantic import SecretStr
from sqlalchemy import select

from app.config import Settings
from app.db.models import (
    AnswerSheet,
    AuditEvent,
    Exam,
    IntakePage,
    MarkDecision,
    Script,
    ScriptStatus,
    Student,
)
from app.services import automatic_marking, stacks
from app.services.decisions import current_decisions
from app.sheets.tokens import parse_payload
from tests.conftest import World
from tests.factories import ApiUser, Factory, run_jobs
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages
from tests.test_papers import _ingest, _ready_paper_exam

DUMMY = "test-private-value"
ONE, TWO = "Example One", "Example Two"


def _cloud(settings: Settings, url: str) -> Settings:
    return settings.model_copy(
        update={
            "ai_backend": "ollama",
            "marking_provider": "openai",
            "openai_api_key": SecretStr(DUMMY),
            "model_base_url": url,
            "openai_parallel_questions": 1,
        }
    )


def _envelope(raw: str, model: str) -> dict[str, Any]:
    return {
        "model": model,
        "status": "completed",
        "error": None,
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": raw}],
            }
        ],
    }


def _means(body: dict[str, Any]) -> list[float]:
    out = []
    for part in body["input"][0]["content"]:
        data = base64.b64decode(part["image_url"].split(",", 1)[1])
        with Image.open(io.BytesIO(data)) as image:
            out.append(ImageStat.Stat(image.convert("L")).mean[0])
    return out


class World101:
    """The issued paper, scanned piles and the simulated replies of one exam."""

    def __init__(self, app: FastAPI, world: World, factory: Factory, tmp_path: Path) -> None:
        self.app, self.world, self.tmp = app, world, tmp_path
        self.alice = ApiUser(app, "alice")
        factory.student(world.class_a, "AAAAAA", ONE)
        factory.student(world.class_a, "BBBBBB", TWO)
        self.exam_id = _ready_paper_exam(self.alice, world.class_a.id)["id"]
        self.base = f"/api/exams/{self.exam_id}"
        paper = self.alice.get(self.base + "/paper").json()["settings"]
        put = self.alice.put(
            self.base + "/paper", json={**paper, "mode": "named", "continuation_sheets": 1}
        )
        assert put.status_code == 200, put.text
        assert self.alice.post(self.base + "/paper/issue").status_code == 200
        self.pages = render_pdf_pages(self.alice.get(self.base + "/paper.pdf").content)
        with app.state.sessionmaker() as db:
            exam = db.get_one(Exam, self.exam_id)
            self.last = exam.questions[-1]
            self.last_points = [p.id for p in self.last.points]
            self.owner = {}
            for s in db.scalars(select(AnswerSheet).where(AnswerSheet.exam_id == exam.id)):
                student = db.get(Student, s.student_id) if s.student_id else None
                self.owner[s.token] = (student.display_name if student else None, s.page_number)
        self.name_read = ""
        self.requests: list[dict[str, Any]] = []

    def face(self, image: Image.Image) -> tuple[str | None, int]:
        codes = zxingcpp.read_barcodes(image)
        token = parse_payload(codes[0].text).token
        return self.owner[token or ""]

    def pile(self, *, who: set[str | None], continuation: bool) -> bytes:
        pile = ScanBuilder()
        for image in self.pages:
            name, number = self.face(image)
            if number == 0:
                if not continuation:
                    continue
                draw = ImageDraw.Draw(image)
                mm = image.width / 210
                # The continued answer: a large written block in the body, off the codes.
                draw.rectangle((30 * mm, 120 * mm, 170 * mm, 240 * mm), fill="black")
                pile.add(image)
                continue
            if name not in who:
                continue
            draw = ImageDraw.Draw(image)
            if name == ONE:
                # Dense hatched writing: darker on average than the other student's boxes.
                # Kept clear of the header (40 mm) and of the foot code (from 273 mm).
                mm = image.width / 210
                y = 50 * mm
                while y < 262 * mm:
                    draw.line((15 * mm, y, 175 * mm, y), fill=(110, 110, 110), width=round(mm))
                    y += 2 * mm
            draw.line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
            pile.add(image)
        return pile.build()

    def reply(self, body: dict[str, Any]) -> dict[str, Any]:
        """SIMULATED cloud read of the crops actually sent."""
        self.requests.append(body)
        schema = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        means = _means(body)
        one = means[0] < 235
        with_sheet = any(m < 170 for m in means[1:])
        points = {}
        for key, attr in schema.items():
            maximum = attr["properties"]["awarded_marks"]["enum"][-1]
            pid = int(key[1:])
            row: dict[str, Any] = {
                "awarded_marks": maximum,
                "evidence": "L1 visible working [SIMULATED]",
                "confidence": 0.99,
                "error_category": "correct",
            }
            if one and pid == self.last_points[-1] and not with_sheet:
                row.update(
                    awarded_marks=0,
                    error_category="omitted",
                    evidence='L1 reads "continued on extra sheet"; nothing more here [SIMULATED]',
                )
            if "relation" in attr["required"]:
                row["relation"] = "supported" if row["awarded_marks"] else "absent"
                row["risk"] = "clear"
            if "target" in attr["properties"]:
                row["target"] = [1, 500, 500]
            if "continues" in attr["properties"]:
                row["continues"] = "elsewhere" if one and pid == self.last_points[-1] else "no"
            points[key] = row
        return _envelope(json.dumps({"points": points}), body["model"])

    def local(self, body: dict[str, Any]) -> str:
        """SIMULATED local reader: transcriptions and the name strip of a continuation."""
        props = body.get("format", {}).get("properties", {})
        if "candidate_number" in props:
            return json.dumps({"candidate_number": "", "name": self.name_read})
        if "name" in props:
            return json.dumps({"name": self.name_read})
        return json.dumps({"text": "local transcription"})

    def run(self, settings: Settings, pdf: bytes, name: str) -> Settings:
        def response() -> Any:
            method, _ = connection.request.call_args.args
            if method == "GET":
                reply: dict[str, Any] = {"id": "gpt-6-luna"}
            else:
                reply = self.reply(json.loads(connection.request.call_args.kwargs["body"]))
            wire.status = 200
            wire.read.return_value = json.dumps(reply).encode()
            return wire

        with FakeOllama() as fake, patch("http.client.HTTPSConnection") as conn:
            connection = conn.return_value
            wire = connection.getresponse.return_value
            connection.getresponse.side_effect = response
            fake.default_reply = self.local
            cloud = _cloud(settings, fake.url)
            self.app.state.settings = cloud
            if self.alice.get(self.base + "/stack").json()["mode"] != "pdf":
                assert self.alice.put(self.base + "/stack", json={"mode": "pdf"}).status_code == 200
            _ingest(self.app, self.world, cloud, self.tmp / name, pdf)
            for _ in range(4):
                automatic_marking.tick(self.app.state.sessionmaker, cloud)
                run_jobs(self.app)
        return cloud

    def script(self, name: str) -> tuple[Script, dict[int, int | None]]:
        with self.app.state.sessionmaker() as db:
            student = db.scalars(select(Student).where(Student.display_name == name)).one()
            script = db.scalars(select(Script).where(Script.student_id == student.id)).one()
            rows = current_decisions(db, [script.id])
            finals = {pid: d.final_half_marks for (_, pid), d in rows.items()}
            db.expunge(script)
            return script, finals


@pytest.fixture
def w101(app: FastAPI, world: World, factory: Factory, tmp_path: Path) -> World101:
    return World101(app, world, factory, tmp_path)


def test_continuation_note_with_unreadable_sheet_is_held_never_deducted(
    w101: World101, settings: Settings
) -> None:
    """R1's premature deduction: the box says "continued", the sheet's name is unreadable."""
    w101.name_read = ""
    w101.run(settings, w101.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, finals = w101.script(ONE)
    two, _ = w101.script(TWO)
    # The complete script continues; the incomplete one is never confirmed with a zero.
    assert two.status == ScriptStatus.CONFIRMED
    assert two.automatic
    assert one.status != ScriptStatus.CONFIRMED
    assert finals[w101.last_points[-1]] is None  # never prepared as zero
    board = w101.alice.get(w101.base + "/stack").json()
    held = [f for f in board["flags"] if f["id"] == one.id]
    assert held, board["flags"]
    assert held[0]["reason"] == "continuation", board["flags"]


def test_identified_continuation_links_itself_and_scores_once(
    w101: World101, settings: Settings
) -> None:
    """Name read matches one student whose answer says it continues: linked automatically,
    the continued question re-read with the sheet, the other questions not asked again."""
    w101.name_read = ONE
    w101.run(settings, w101.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, finals = w101.script(ONE)
    assert one.status == ScriptStatus.CONFIRMED, one.status
    assert one.automatic
    # The continued criterion is scored from the linked sheet, once, like every other one.
    assert all(v is not None and v > 0 for v in finals.values()), finals
    with w101.app.state.sessionmaker() as db:
        actions = [
            e.action
            for e in db.scalars(
                select(AuditEvent).where(
                    AuditEvent.entity_type == "script", AuditEvent.entity_id == one.id
                )
            )
        ]
        assert actions.count("continuation_linked") == 1
        assert actions.count("stack_auto_confirm") == 1
        # The re-read sent the continuation crop with the continued question only.
        sheet = db.scalars(select(AnswerSheet).where(AnswerSheet.continues.is_not(None))).one()
        assert sheet.continues == [w101.last.id]
        reread = [r for r in w101.requests if any(m < 170 for m in _means(r)[1:])]
        keys = {
            k
            for r in reread
            for k in r["text"]["format"]["schema"]["properties"]["points"]["properties"]
        }
        assert keys == {f"p{p}" for p in w101.last_points}
        # Identity never reaches the cloud request.
        assert all(ONE not in json.dumps(r) and TWO not in json.dumps(r) for r in w101.requests)


def test_late_continuation_after_confirmation_blocks_output_and_needs_follow_up(
    w101: World101, settings: Settings
) -> None:
    """An unexpected sheet with no closure arrives after a complete script was confirmed."""
    w101.name_read = TWO
    w101.run(settings, w101.pile(who={TWO}, continuation=False), "first.pdf")
    two, finals = w101.script(TWO)
    assert two.status == ScriptStatus.CONFIRMED
    w101.run(settings, w101.pile(who=set(), continuation=True), "late.pdf")
    after, finals_after = w101.script(TWO)
    assert after.status == ScriptStatus.CONFIRMED
    assert finals_after == finals  # never edited
    board = w101.alice.get(w101.base + "/stack").json()
    assert {f["reason"] for f in board["flags"] if f["id"] == two.id} == {"late_continuation"}
    with w101.app.state.sessionmaker() as db:
        assert db.scalar(
            select(AuditEvent.id).where(
                AuditEvent.entity_id == two.id, AuditEvent.action == "late_continuation"
            )
        )


def test_second_finaliser_cannot_confirm_twice(
    w101: World101, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two workers hold the same marked script and finalise it one after the other, each
    from its own (by then stale) session: exactly one confirmation is recorded."""
    w101.name_read = ""
    original = stacks.finish
    monkeypatch.setattr(stacks, "finish", lambda *a, **k: None)  # leave it marked
    cloud = w101.run(settings, w101.pile(who={TWO}, continuation=False), "stack.pdf")
    monkeypatch.setattr(stacks, "finish", original)
    two, _ = w101.script(TWO)
    assert two.status == ScriptStatus.AI_MARKED
    factory = w101.app.state.sessionmaker
    with factory() as first, factory() as second:
        both = [
            (s, s.get_one(Exam, w101.exam_id), s.get_one(Script, two.id)) for s in (first, second)
        ]
        for session, exam, script in both:
            stacks.finish(session, exam, script, cloud)
            session.commit()
    with factory() as db:
        assert db.get_one(Script, two.id).status == ScriptStatus.CONFIRMED
        confirmations = db.scalars(
            select(AuditEvent.id).where(
                AuditEvent.entity_id == two.id, AuditEvent.action == "stack_auto_confirm"
            )
        ).all()
        assert len(confirmations) == 1


def test_second_batch_during_review_blocks_confirmation_until_placed(
    w101: World101, settings: Settings
) -> None:
    """A teacher is reviewing; the student's continuation arrives in a later batch."""
    w101.name_read = ""
    cloud = w101.run(settings, w101.pile(who={ONE}, continuation=False), "first.pdf")
    one, _ = w101.script(ONE)
    assert one.status != ScriptStatus.CONFIRMED  # its answer says it continues
    w101.name_read = ONE
    w101.run(settings, w101.pile(who=set(), continuation=True), "second.pdf")
    one, finals = w101.script(ONE)
    assert one.status == ScriptStatus.CONFIRMED, one.status  # linked and re-read
    assert all(v for v in finals.values()), finals
    del cloud


def test_teacher_places_unreadable_continuation_with_a_narrow_action(
    w101: World101, settings: Settings
) -> None:
    w101.name_read = ""
    cloud = w101.run(settings, w101.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, _ = w101.script(ONE)
    with w101.app.state.sessionmaker() as db:
        item = db.scalars(
            select(IntakePage).where(IntakePage.page_id.is_(None), IntakePage.exam_id.is_not(None))
        ).one()
        student = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        item_id, student_id = item.id, student.id
    with FakeOllama() as fake, patch("http.client.HTTPSConnection") as conn:
        connection = conn.return_value
        wire = connection.getresponse.return_value

        def response() -> Any:
            body = json.loads(connection.request.call_args.kwargs["body"])
            wire.status = 200
            wire.read.return_value = json.dumps(w101.reply(body)).encode()
            return wire

        connection.getresponse.side_effect = response
        fake.default_reply = w101.local
        cloud = cloud.model_copy(update={"model_base_url": fake.url})
        w101.app.state.settings = cloud
        placed = w101.alice.post(
            f"/api/intake/{item_id}/assign",
            json={"exam_id": w101.exam_id, "student_id": student_id, "re_mark": True},
        )
        assert placed.status_code == 204, placed.text
        for _ in range(3):
            automatic_marking.tick(w101.app.state.sessionmaker, cloud)
            run_jobs(w101.app)
    with w101.app.state.sessionmaker() as db:
        sheet = db.scalars(select(AnswerSheet).where(AnswerSheet.continues.is_not(None))).one()
        assert sheet.continues == [w101.last.id]
        script = db.get_one(Script, one.id)
        rows = current_decisions(db, [script.id])
        proposed = rows[script.id, w101.last_points[-1]]
        assert isinstance(proposed, MarkDecision)
        assert proposed.proposed_half_marks
        # A teacher placement is an identity action: the script goes to the teacher.
        assert script.status == ScriptStatus.AI_MARKED
