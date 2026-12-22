"""Decision safeguards, corroborated text crosses and bounded parallel checks."""

import json
from threading import Barrier
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from app.ai.openai_client import OpenAIClient
from app.ai.types import ExamSpec, PointSpec, QuestionSpec
from app.config import Settings
from app.db.models import ErrorCategory, MarkDecision
from app.redpen.plotter import Surface
from app.services import pen_position, stacks, verification, vision
from tests.test_openai_marking import configured, envelope
from tests.test_visual_audit import SUBJECTS


@pytest.mark.parametrize(
    ("confidence", "fourth", "status", "calls"),
    [
        (0.93, "agree", "verified", 4),
        (0.87, "agree", "verified", 4),
        (0.87, "split", "split", 4),
        (0.9, "weak", "confidence", 4),
        (0.90, "occluded", "ambiguous", 4),
        (0.75, "agree", "confidence", 3),
        (0.99, "agree", "verified", 3),
    ],
)
def test_only_clear_positive_can_be_resolved(
    settings: Settings, confidence: float, fourth: str, status: str, calls: int
) -> None:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    q = QuestionSpec(1, "1", "Trace both ends.", 2, (PointSpec(1, "A", 1), PointSpec(2, "B", 1)))
    n = 0

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        nonlocal n
        n += 1
        fields = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        if n == 4:
            assert list(fields) == ["p1"]
            assert "fresh blind" in body["instructions"].lower()
        pts = {}
        for key in fields:
            low = n == 3 and key == "p1"
            c = confidence if low else (0.91 if n == 4 and fourth == "weak" else 0.99)
            wrong = n == 4 and fourth == "split"
            hidden = (n == 3 and key == "p2") or (n == 4 and fourth == "occluded")
            pts[key] = {
                "awarded_marks": 0 if wrong else 1,
                "evidence": "Visible end of the arrow",
                "target": [1, 200, 300],
                "confidence": c,
                "error_category": "conceptual_error" if wrong else "correct",
                **(
                    {
                        "risk": "occluded" if hidden else "clear",
                        "relation": "contradicted" if wrong else "supported",
                    }
                    if n >= 3
                    else {}
                ),
            }
        return envelope(json.dumps({"points": pts}))

    with patch.object(marker, "_request", side_effect=reply):
        result = vision.assess_regions(
            cfg,
            ExamSpec(SUBJECTS[0], (q,)),
            marker.model,
            marker,
            [vision._jpeg(Image.new("RGB", (220, 160), "white"), 1600)],
            False,
            drawing=True,
        )
    assert n == calls
    a, b = result.questions[0].points
    assert b.verification
    assert b.verification["status"] == "ambiguous"
    assert a.verification
    assert len(a.verification["checks"]) == calls
    assert a.verification["status"] == status
    if calls == 4:
        assert "anchor" not in a.verification
    d = MarkDecision(
        proposed_half_marks=2,
        confidence=a.confidence,
        error_category=a.error_category,
        verification=a.verification,
        model_name="gpt-6-luna",
        model_version="openai:gpt-6-luna",
        prompt_version=vision.CLOUD_VERSION,
        evidence=a.evidence,
    )
    assert stacks.verified(d, spatial=True) == (status == "verified")
    if calls == 4 and status == "verified":
        assert not stacks.verified(d, spatial=False)
        a.verification["checks"][0]["marks"] = 0
        assert not stacks.verified(d, spatial=True)


def test_spare_reader_overlaps_on_separate_client(settings: Settings) -> None:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    q = QuestionSpec(1, "1", "Write a word.", 1, (PointSpec(1, "A", 1),))
    barrier = Barrier(2, timeout=8)

    def reply(client: OpenAIClient, body: dict[str, Any]) -> dict[str, Any]:
        barrier.wait()
        return envelope(
            json.dumps(
                {
                    "points": {
                        "p1": {
                            "awarded_marks": 1,
                            "evidence": "Visible word",
                            "target": [1, 100, 300],
                            "confidence": 0.99,
                            "error_category": "correct",
                        }
                    }
                }
            )
        )

    with patch.object(OpenAIClient, "_request", autospec=True, side_effect=reply) as mock:
        vision.assess_regions(
            cfg, ExamSpec(SUBJECTS[0], (q,)), marker.model, marker, [b"example"], False, paired=True
        )
    assert mock.call_count == 2
    assert mock.call_args_list[0].args[0] is not mock.call_args_list[1].args[0]


def test_cross_needs_connected_ink_and_consistent_error() -> None:
    im = Image.new("RGB", (1260, 1782), "white")
    brush = ImageDraw.Draw(im)
    brush.rectangle((599, 590, 625, 610), fill="black")
    assert pen_position._ink_bridge(Surface(im), (100, 100), (104, 100))
    brush.rectangle((607, 580, 617, 620), fill="white")
    assert not pen_position._ink_bridge(Surface(im), (100, 100), (104, 100))
    c = {"marks": 0, "category": ErrorCategory.CONCEPTUAL_ERROR.value, "confidence": 0.99}
    for label, expected in [
        ("language_expression", True),
        ("omitted", False),
        ("transcription_uncertain", False),
    ]:
        tr: dict[str, Any] = {"status": "verified", "checks": [c, c, {**c, "category": label}]}
        verification.compact_error(tr, [(1, 230, 400), (1, 234, 400), (1, 236, 405)])
        assert ("anchor" in tr) == expected
    for other in [None, (1, 290, 400), (1, 230, 450), (2, 230, 400)]:
        tr = {"status": "verified", "checks": [c, c]}
        verification.compact_error(tr, [(1, 230, 400), other])
        assert "anchor" not in tr
