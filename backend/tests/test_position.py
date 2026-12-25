"""Exercise the packaged stack via HTTP and the worker. No external network or real marks."""

import base64
import json
import math
import os
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select

import practice
from app.ai.openai_client import OpenAIClient
from app.config import Settings
from app.db.models import Exam, Script
from app.db.models.hardware import PenRun
from app.services import automatic_marking, f100c1, vision
from tests.factories import PASSWORD, ApiUser, run_jobs, upload_pdf
from tests.test_openai_marking import configured, envelope

# Hand-labelled test observations in normalised crop coordinates. Never loaded by the app.
# An empty coordinate means that the criterion has no localisable supporting ink.
CASES = {
    "C": (
        "110 0 10 101 1110 1011 00 1",
        [
            "295,500 526,500 758,500",
            "-",
            "540,466 -",
            "527,512 309,507 763,520",
            "521,263 427,447 519,591 -",
            "216,390 414,680 - 762,416",
            "347,484 725,477",
            "543,265",
        ],
    ),
    "D": (
        "111 1 11 110 0110 1100 10 0",
        [
            "170,507 247,507 325,505",
            "486,465",
            "554,418 470,420",
            "485,476 254,479 -",
            "495,317 441,459 412,577 546,693",
            "350,386 652,487 658,400 -",
            "258,500 823,500",
            "-",
        ],
    ),
    "E": (
        "111 1 11 111 1111 1111 11 1",
        [
            "201,491 518,482 661,501",
            "360,569",
            "551,606 811,605",
            "588,514 293,498 834,508",
            "377,489 315,491 422,477 544,509",
            "221,321 648,631 610,653 750,255",
            "390,420 382,602",
            "564,371",
        ],
    ),
    "F": (
        "000 0 00 000 0001 0000 00 0",
        [
            "336,539 607,530 922,536",
            "297,551",
            "518,481 -",
            "670,515 - -",
            "- - - 188,511",
            "285,281 - 788,382 790,576",
            "- 682,564",
            "630,415",
        ],
    ),
    "G": (
        "101 1 00 110 1100 0011 01 1",
        [
            "275,524 - 793,527",
            "279,510",
            "- -",
            "683,488 335,476 -",
            "545,231 520,416 623,624 607,788",
            "- - 379,673 440,360",
            "- 393,524",
            "493,445",
        ],
    ),
    "H": (
        "111 1 11 111 1111 1000 11 0",
        [
            "222,559 402,547 627,549",
            "285,573",
            "420,390 666,607",
            "621,565 333,542 888,559",
            "405,362 587,368 504,534 764,560",
            "211,377 365,270 - -",
            "516,392 366,660",
            "530,554",
        ],
    ),
}


def test_positioned_papers(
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
    teacher = ApiUser(app, "teacher")
    path = "/api/exams/1/stack"
    assert teacher.put(path, json={"mode": "f100c1"}).status_code == 200
    uploaded = upload_pdf(teacher, 1, (tmp_path / "Practice-stack.pdf").read_bytes())
    assert uploaded.is_success, uploaded.text
    fixtures = {}
    with app.state.sessionmaker() as db:
        for script in db.scalars(select(Script)):
            letter = script.student.display_name[-1]
            bits, coordinates = CASES[letter]
            for i, q in enumerate(db.get_one(Exam, 1).questions):
                jpg = vision.regions(db, script, q, cfg)[0]
                fixtures[base64.b64encode(jpg).decode()] = (bits.split()[i], coordinates[i].split())
    assert len(fixtures) == 48

    def response(client: OpenAIClient, body: dict[str, Any]) -> dict[str, Any]:
        content = body["input"][0]["content"]
        audit = "Independently audit spatial evidence" in body["instructions"]
        assert len(content) == (3 if audit else 1)
        key = content[0]["image_url"].split(",")[1]
        marks, targets = fixtures[key]
        props = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        points = {}
        for k, digit, coords in zip(props, marks, targets, strict=True):
            assert "target" in props[k]["required"]
            points[k] = {
                **(
                    {
                        "risk": "clear",
                        "relation": "supported"
                        if digit == "1"
                        else ("absent" if coords == "-" else "contradicted"),
                    }
                    if audit
                    else {}
                ),
                "awarded_marks": int(digit),
                "confidence": 0.99,
                "error_category": "correct"
                if digit == "1"
                else ("omitted" if coords == "-" else "conceptual_error"),
                "evidence": "Controlled image location fixture",
                "target": [0, 0, 0] if coords == "-" else [1, *map(int, coords.split(","))],
            }
        return envelope(json.dumps({"points": points}))

    monkeypatch.setattr(OpenAIClient, "_request", response)
    assert automatic_marking.tick(app.state.sessionmaker, cfg) == 6
    run_jobs(app)
    assert teacher.get(path).json()["counts"]["received"] == 6
    for _ in range(6):
        assert f100c1.tick(app.state.sessionmaker, cfg)
    assert not f100c1.tick(app.state.sessionmaker, cfg)
    with app.state.sessionmaker() as db:
        for script in db.scalars(select(Script)):
            letter = script.student.display_name[-1]
            plan = db.get_one(PenRun, script.id)

            assert not plan.reason
            data = plan.plan
            assert data["total"] == str(CASES[letter][0].count("1")) + "/20"
            assert len(data["pages"]) == 3
            marks = [m for p in data["pages"] for m in p["items"] if m["kind"] in ("tick", "cross")]

            export = os.environ.get("MARGIN_PEN_EXAMPLES")
            if export:
                dest = Path(export)
                dest.mkdir(exist_ok=True)
                pdf = teacher.get(f"/api/scripts/{script.id}/marked.pdf")
                assert pdf.content.startswith(b"%PDF")
                (dest / f"Paper-{letter}.pdf").write_bytes(pdf.content)
                for page in data["pages"]:
                    image = teacher.get(f"/api/pages/{page['id']}/image?size=full")
                    assert image.is_success
                    page["image"] = base64.b64encode(image.content).decode()
                (dest / f"{letter}.json").write_text(json.dumps(data))
            assert len(marks) == 20
            assert data["omitted"] == 0
            # v9: a persistent per-criterion record, with no answer text or identity.
            assert data["suppressed"] == []
            assert data["frame"].startswith("upright page, mm from top left")
            for page in data["pages"]:
                reg = page["registration"]
                assert set(reg) == {"sheet", "page_number", "token"}
                assert len(reg["token"]) == 16
            located = [m for m in marks if "reason" in m]
            assert located
            for m in located:
                assert m["sign"] == m["kind"]
                assert m["status"] == "verified"
                assert re.fullmatch(r"[0-9a-f]{16}", m["evidence"])
                assert len(m["target"]) == 2
                assert m["placement"] in ("detail", "margin")
            assert len({m["point"] for m in marks}) == 20
            for label, expected in zip(practice.LABELS, CASES[letter][0].split(), strict=True):
                group = [m for m in marks if m["label"] == label]
                assert [m["criterion"] for m in group] == list(range(1, len(expected) + 1))
                assert "".join("1" if m["kind"] == "tick" else "0" for m in group) == expected
                coords = CASES[letter][1][practice.LABELS.index(label)].split()
                for item, expected_target in zip(group, coords, strict=True):
                    if expected_target == "-":
                        assert item["placement"] == "margin"
                if label == "3(a)":
                    assert any(m["placement"] == "detail" for m in group)
                    if letter in "CDH":
                        assert any(
                            m["placement"] == "detail" and m["kind"] == "cross" for m in group
                        )
        # A previous release can have grades but no locations. A fresh blind
        # check can restore a corroborated location without changing the grade.
        from app.services.decisions import current_decisions
        from locate import locate

        rows = current_decisions(db, [1])
        row = next(d for d in rows.values() if (d.verification or {}).get("anchor"))
        old = (row.final_half_marks, row.proposed_half_marks, row.evidence, row.decided_at)
        row.verification = {
            k: v for k, v in (row.verification or {}).items() if k in {"checks", "status"}
        }
        db.commit()
        locate(db, cfg)
        assert (row.verification or {}).get("anchor")
        assert old == (row.final_half_marks, row.proposed_half_marks, row.evidence, row.decided_at)
        assert db.get(PenRun, 1) is None
        run = db.get_one(PenRun, 2)
        run.plan = {k: v for k, v in run.plan.items() if k != "positioning"}
        db.commit()
    assert f100c1.tick(app.state.sessionmaker, cfg)
    assert f100c1.tick(app.state.sessionmaker, cfg)
    assert not f100c1.tick(app.state.sessionmaker, cfg)
    # v9: a plan is stale once its page is no longer registered to the same sheet.
    from app.db.models import AnswerSheet

    plan_path = "/api/scripts/3/f100c1"
    assert teacher.get(plan_path).status_code == 200
    with app.state.sessionmaker() as db:
        sheet = db.get_one(AnswerSheet, db.get_one(Script, 3).pages[0].answer_sheet_id)
        original, sheet.token = sheet.token, "REPLACEDSHEETTOKEN"
        db.commit()
    assert teacher.get(plan_path).status_code == 409
    with app.state.sessionmaker() as db:
        db.get_one(AnswerSheet, sheet.id).token = original
        db.commit()
    assert teacher.get(plan_path).status_code == 200


def test_targets_are_optional_and_conservative() -> None:
    from dataclasses import replace

    from app.ai.types import PointProposal
    from app.db.models import ErrorCategory
    from app.services.verification import verify

    for value in (
        True,
        [1, 0, 5],
        [1, 300, 1001],
        [0, 0, 0],
        [True, 400, 400],
        [1, 2],
        [1, 3.4, 2],
    ):
        assert vision.valid_target(value) is None
    p = PointProposal(1, 1, "visible text", 0.97, ErrorCategory.CORRECT, target=(1, 500, 500))
    for other in (None, (2, 500, 500), (1, 526, 500), (1, 500, 541)):
        result = verify((p,), (replace(p, target=other),), lambda: (p,))[0]
        assert result.verification
        assert result.verification["status"] == "verified"
        assert "anchor" not in result.verification
    omitted = replace(p, awarded_marks=0, error_category=ErrorCategory.OMITTED)
    assert "anchor" not in (
        verify((omitted,), (omitted,), lambda: (omitted,))[0].verification or {}
    )
    wrong = replace(omitted, error_category=ErrorCategory.CONCEPTUAL_ERROR)
    result = verify((wrong,), (wrong,), lambda: (replace(wrong, target=(1, 300, 500)),))[0]
    assert "anchor" not in (result.verification or {})


@pytest.mark.parametrize("risk", ["valid", "blank", "edited", "stale", "unreadable", "blocked"])
def test_localisation_guards(risk: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    from PIL import Image, ImageDraw

    from app.db.models import ErrorCategory, MarkDecision, PaperBox
    from app.redpen.layout import Mark, PageLayout
    from app.services import pen_position

    page = Image.new("RGB", (1260, 1782), "white")
    mapping = (6 + 0j, 0j)
    monkeypatch.setattr(pen_position, "_mapping", lambda *_: mapping)
    box = PaperBox(question_id=1, x_mm=30, y_mm=90, width_mm=160, height_mm=60)
    if risk != "blank":
        ImageDraw.Draw(page).line((654, 714, 666, 726), "black", width=4)
    if risk == "blocked":
        ImageDraw.Draw(page).rectangle((552, 612, 768, 828), "black")
    crop = vision.crop_box(page, mapping, box)
    assert crop
    sha = hashlib.sha256(vision._jpeg(crop, 1600)).hexdigest()
    mark = Mark("cross", 0.7, 0.4, 0.02, question_id=1, point_id=1)
    layout = PageLayout(placed=True, marks=[mark])
    d = MarkDecision(
        confidence=0.99,
        proposed_half_marks=0,
        final_half_marks=2 if risk == "edited" else 0,
        error_category=ErrorCategory.CONCEPTUAL_ERROR,
        evidence="open receiver",
        verification={
            "status": "unreadable" if risk == "unreadable" else "verified",
            "anchor": {
                "region": 1,
                "x": 500,
                "y": 500,
                "limit": 1600,
                "crop": sha if risk != "stale" else "old",
            },
        },
    )
    pen_position.position(page, layout, [box], "token", {(1, 1): d}, 1)
    placed = layout.marks[0]
    assert placed.placement == ("detail" if risk == "valid" else "margin")
    if risk == "valid":
        # v10.2: the guard is the stroke's round footprint (CLEARANCE_MM), so a pocket 3.35 mm
        # (the planner's nearest trial) from the location can be clear. Check the clearance
        # itself: every stroke stays CLEARANCE_MM from every drawn ink pixel (6 px per mm).
        from app.redpen.plotter import CLEARANCE_MM, shape

        cx, cy = placed.x * 210 + 1.8, placed.y * 297
        assert 3.35 <= ((cx - 110) ** 2 + (cy - 120) ** 2) ** 0.5 <= 9.51
        gray = page.convert("L")
        ink = [
            (u / 6, v / 6)
            for u in range(640, 680)
            for v in range(700, 740)
            if isinstance(value := gray.getpixel((u, v)), int) and value < 92
        ]
        samples = [
            (x0 + (x1 - x0) * i / 50, y0 + (y1 - y0) * i / 50)
            for (x0, y0), (x1, y1) in shape("cross", "", cx, cy)
            for i in range(51)
        ]
        assert ink
        assert min(math.dist(s, q) for s in samples for q in ink) >= CLEARANCE_MM
    else:
        assert placed.x * 210 < 30
