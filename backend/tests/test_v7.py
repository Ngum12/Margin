"""Blind rechecks must preserve disagreements, occlusion and original evidence."""

import json
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from app.ai.openai_client import OpenAIClient
from app.ai.types import ExamSpec, PointSpec, QuestionSpec
from app.config import Settings
from app.db.models import MarkDecision
from app.redpen.plotter import Surface
from app.services import pen_position, stacks, verification, vision
from tests.test_openai_marking import configured, envelope
from tests.test_visual_audit import SUBJECTS


@pytest.mark.parametrize(
    ("scenario", "expected", "calls"),
    [
        ("agree", "verified", 5),
        ("weaker", "confidence", 3),
        ("fourth-weak", "confidence", 4),
        ("hidden", "ambiguous", 5),
        ("split", "split", 5),
        ("disconnected", "ambiguous", 3),
    ],
)
def test_contact_rechecks(settings: Settings, scenario: str, expected: str, calls: int) -> None:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    rule = "The switch connects both contacts and completes the circuit."
    q = QuestionSpec(1, "1", "Draw.", 1, (PointSpec(1, rule, 1),))
    replies = 0

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        nonlocal replies
        replies += 1
        wrong = replies == 5 and scenario == "split"
        conf = [
            0.89 if scenario == "weaker" else 0.91,
            0.95,
            0.92,
            0.94 if scenario == "fourth-weak" else 0.97,
            0.98,
        ][replies - 1]
        p: dict[str, Any] = {
            "awarded_marks": int(not wrong),
            "confidence": conf,
            "target": [1, 753, 512],
            "error_category": "conceptual_error" if wrong else "correct",
            "evidence": "Two contacts with gap" if wrong else "The contacts touch.",
        }
        if replies >= 3:
            field = body["text"]["format"]["schema"]["properties"]["points"]["properties"]["p1"]
            assert "contact_path" in field["required"]
            p.update(
                relation="contradicted" if wrong else "supported",
                risk="clear",
                contact_path="gap"
                if wrong or scenario == "disconnected"
                else "obscured"
                if replies == 5 and scenario == "hidden"
                else "joined_loop",
            )
        return envelope(json.dumps({"points": {"p1": p}}))

    with patch.object(marker, "_request", side_effect=reply):
        out = vision.assess_regions(
            cfg,
            ExamSpec(SUBJECTS[0], (q,)),
            marker.model,
            marker,
            [vision._jpeg(Image.new("RGB", (600, 300), "white"), 1600)],
            False,
            drawing=True,
        )
    p = out.questions[0].points[0]
    assert replies == calls
    trace = p.verification
    assert trace
    assert trace["status"] == expected
    assert len(trace["checks"]) == calls
    assert "anchor" not in trace
    d = MarkDecision(
        proposed_half_marks=2,
        confidence=p.confidence,
        error_category=p.error_category,
        verification=trace,
        model_name="gpt-6-luna",
        model_version="openai:gpt-6-luna",
        prompt_version=vision.CLOUD_VERSION,
        evidence=p.evidence,
    )
    assert stacks.verified(d, spatial=True) == (expected == "verified")
    if expected == "verified":
        assert not stacks.verified(d, spatial=False)
        trace["checks"][3]["confidence"] = 0.94
        assert not stacks.verified(d, spatial=True)


def test_localized_error_needs_two_matching_explicit_observations() -> None:
    zero = {"marks": 0, "category": "conceptual_error", "confidence": 0.99}
    absent = {**zero, "category": "omitted"}
    for checks, allow in [
        ([zero, absent, zero], True),
        ([zero, absent, absent], False),
        ([zero, absent, {**zero, "confidence": 0.94}], False),
    ]:
        trace: dict[str, Any] = {"status": "verified", "checks": checks}
        verification.refine_error(trace, [(1, 403, 123), None, (1, 404, 125)], "The unit is wrong.")
        assert ("anchor" in trace) == allow
    for risk in ["occluded", "competing_geometry"]:
        trace = {
            "status": "verified",
            "checks": [zero, absent, zero],
            "visual_audit": True,
            "relation": "contradicted",
            "risk": risk,
        }
        verification.refine_error(
            trace, [(1, 403, 123), None, (1, 404, 125)], "The angle is wrong."
        )
        assert "anchor" not in trace


def test_no_placement_across_a_gap_or_unrelated_work() -> None:
    page = Image.new("RGB", (1260, 1782), "white")
    ink = ImageDraw.Draw(page)
    ink.rectangle((200, 300, 219, 318), fill="black")
    ink.rectangle((246, 300, 268, 318), fill="black")
    surface = Surface(page)
    assert not pen_position._written_run(surface, (35, 51), (43, 51), phrase=True)
    assert not pen_position._formula_end(surface, (35, 51))
    assert not pen_position._equation_left(surface, 27, 45, 195, (43, 51), 3)
    assert not pen_position._enclosed(surface, 209, 308)
