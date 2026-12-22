import io
import json
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from app.ai.openai_client import OpenAIClient
from app.ai.types import ExamSpec, PointSpec, QuestionSpec
from app.config import Settings
from app.services import diagram, verification, vision
from tests.test_openai_marking import configured, envelope
from tests.test_visual_audit import SUBJECTS

RULE = "Depot west of the highway and library east."


@pytest.mark.parametrize(
    ("sides", "marks", "conflict"),
    [
        ("west_east", 1, False),
        ("east_west", 1, True),
        ("east_west", 0, False),
        ("east_east", 1, True),
        ("unclear", 0, True),
        (None, 1, True),
    ],
)
def test_compass_observations(sides: str | None, marks: int, conflict: bool) -> None:
    assert diagram.conflict(RULE, "Read the two labels.", sides, bool(marks)) == conflict
    assert diagram.conflict(RULE, "Library is left (west) of the road", "west_east", True)
    assert not diagram.conflict("Draw the western bank.", "Bank", None, True)


def test_covered_drawing_cannot_be_graded_as_missing(settings: Settings) -> None:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    im = Image.new("RGB", (520, 330), "white")
    ImageDraw.Draw(im).ellipse((165, 85, 300, 220), fill="black")
    jpg = vision._jpeg(im, 1600)
    assert diagram.dense_patch(jpg)
    q = QuestionSpec(1, "1", "Sketch.", 2, (PointSpec(1, "Draw a link.", 1), PointSpec(2, RULE, 1)))

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        fields = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        result = {}
        for key in fields:
            credit = key == "p2"
            row: dict[str, Any] = {
                "awarded_marks": int(credit),
                "confidence": 0.99,
                "target": [1, 300, 400] if credit else [0, 0, 0],
                "error_category": "correct" if credit else "omitted",
                "evidence": "Depot east of the highway" if credit else "No visible link",
            }
            if "risk" in fields[key]["required"]:
                row.update(risk="clear", relation="supported" if credit else "absent")
                if credit:
                    assert "observed_sides" in fields[key]["required"]
                    row.update(observed_sides="east_west")
            result[key] = row
        return envelope(json.dumps({"points": result}))

    with patch.object(marker, "_request", side_effect=reply):
        result = vision.assess_regions(
            cfg, ExamSpec(SUBJECTS[0], (q,)), marker.model, marker, [jpg], False, drawing=True
        )
    for p, risk in zip(result.questions[0].points, ("occluded", "competing_geometry"), strict=True):
        assert p.verification
        assert p.verification["status"] == "ambiguous"
        assert p.confidence == 0
        assert "anchor" not in p.verification
        assert p.verification["risk"] == risk


def test_extra_detail_view_never_changes_weak_votes(settings: Settings) -> None:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    q = QuestionSpec(1, "1", "Draw.", 1, (PointSpec(1, "Arrow", 1),))
    jpg = vision._jpeg(Image.new("RGB", (520, 300), "white"), 1600)
    tile = vision.focus_view(jpg, (1, 2, 998))
    assert tile
    assert Image.open(io.BytesIO(tile)).size == (612, 612)
    assert not vision.focus_view(jpg, (2, 20, 300))
    counts = []

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        counts.append(len(body["input"][0]["content"]))
        point: dict[str, Any] = {
            "confidence": 0.88,
            "evidence": "Arrow drawn",
            "awarded_marks": 1,
            "error_category": "correct",
            "target": [1, 500, 400],
        }
        if len(counts) == 3:
            point.update(risk="clear", relation="supported")
        return envelope(json.dumps({"points": {"p1": point}}))

    with patch.object(marker, "_request", side_effect=reply):
        result = vision.assess_regions(
            cfg, ExamSpec(SUBJECTS[0], (q,)), marker.model, marker, [jpg], False, drawing=True
        )
    trace = result.questions[0].points[0].verification
    assert counts == [1, 2, 4]
    assert trace
    assert trace["extra_view"]
    assert trace["status"] == "confidence"
    assert "anchor" not in trace


def test_audit_pair_is_only_for_unanimous_ticks() -> None:
    check = {"category": "correct", "confidence": 0.99, "marks": 1}
    base: dict[str, Any] = {
        "checks": [check] * 3,
        "visual_audit": True,
        "relation": "supported",
        "risk": "clear",
        "status": "verified",
    }
    targets = [(1, 200, 200), (1, 850, 200), (1, 201, 199)]
    for override in (
        {"status": "split"},
        {"risk": "occluded"},
        {"relation": "contradicted"},
        {"checks": [check, check, dict(check, marks=0)]},
    ):
        trace = base | override
        verification.diagram_anchor(trace, list(targets))
        assert "anchor" not in trace
    verification.diagram_anchor(base, [(1, 200, 200), (1, 201, 199), (1, 850, 200)])
    assert "anchor" not in base
    verification.diagram_anchor(base, list(targets))
    assert base["anchor"]["x"] == 201


def test_quoted_guide_is_not_a_second_observation() -> None:
    rule = "School west of the river and clinic east."
    actual = "On image 1, the school is east of the river and the clinic is west. "
    quote = "These positions are reversed from the required school-west, clinic-east arrangement."
    assert not diagram.conflict(rule, actual + quote, "east_west", False)
    assert diagram.conflict(rule, actual + quote, "east_west", True)
    assert diagram.conflict(rule, actual + quote, "west_east", True)
    assert diagram.conflict(rule, actual + quote, None, False)
    assert diagram.conflict(rule, quote, "east_west", False)
    assert diagram.conflict(rule, actual + quote + " School west.", "east_west", False)
    assert diagram.conflict(rule, actual + "School-west, clinic-east.", "east_west", False)
    assert not diagram.conflict(
        RULE,
        "Depot east. Library west. Expected depot-west, library-east layout.",
        "east_west",
        False,
    )
