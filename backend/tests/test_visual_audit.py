"""Shared visual check with synthetic responses, independent of a specific exam."""

import json
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image

from app.ai.openai_client import OpenAIClient
from app.ai.types import ExamSpec, PointSpec, QuestionSpec
from app.config import Settings
from app.services import vision
from app.subjects.registry import get_registry
from tests.test_openai_marking import configured, envelope

SUBJECTS = get_registry().for_curriculum("cm_gce_ol")


@pytest.mark.parametrize("idx", range(len(SUBJECTS)), ids=[s.names.en for s in SUBJECTS])
def test_visual_across_subjects(idx: int, settings: Settings) -> None:
    subject = SUBJECTS[idx]
    q = QuestionSpec(
        1,
        "1",
        "Trace both labels.",
        2,
        (PointSpec(1, "First label", 1), PointSpec(2, "Second label", 1)),
    )
    cfg = configured(settings)
    cloud = OpenAIClient(cfg)
    answer = vision._jpeg(Image.new("RGB", (180, 95), "white"), 1600)
    reference = vision._jpeg(Image.new("RGB", (70, 50), "silver"), 1600)
    images = [answer, reference] if idx % 2 else [answer]
    counts = []

    def fake(body: dict[str, Any]) -> dict[str, Any]:
        assert subject.names.en in body["instructions"]
        fields = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        spatial = "relation" in fields["p1"]["required"]
        items = body["input"][0]["content"]
        counts.append(len(items))
        if idx % 2:
            import base64

            assert items[-1]["image_url"].endswith(base64.b64encode(reference).decode())
        pts = {}
        for k in fields:
            pts[k] = {
                "awarded_marks": 1,
                "confidence": 0.99,
                "error_category": "correct",
                "evidence": "Trace visible",
                "target": [1, 370, 400],
                **(
                    {"risk": "clear", "relation": "ambiguous" if k == "p2" else "supported"}
                    if spatial
                    else {}
                ),
            }
        return envelope(json.dumps({"points": pts}))

    with patch.object(cloud, "_request", side_effect=fake):
        result = vision.assess_regions(
            cfg,
            ExamSpec(subject, (q,)),
            cloud.model,
            cloud,
            images,
            bool(idx % 2),
            drawing=not idx % 2,
        )
    assert counts == [len(images), len(images), len(images) + 2]
    a, b = (p.verification for p in result.questions[0].points)
    assert a
    assert a["visual_audit"]
    assert a["status"] == "verified"
    assert a["anchor"]["region"] == 1
    assert b
    assert b["status"] == "ambiguous"
    assert b["relation"] == "ambiguous"
    assert "anchor" not in b


def test_no_expansion_for_multiple_answer_images() -> None:
    images = [b"first", b"second", b"reference"]
    assert vision.detail_views(images, True) == (images, "")


def test_visual_conflict_cannot_verify_absent_but_correct() -> None:
    q = QuestionSpec(1, "1", "Draw an arrow.", 1, (PointSpec(1, "Arrow", 1),))
    raw = json.dumps(
        {
            "points": {
                "p1": {
                    "risk": "clear",
                    "relation": "absent",
                    "awarded_marks": 1,
                    "confidence": 1.0,
                    "error_category": "correct",
                    "evidence": "No arrow.",
                    "target": [1, 200, 300],
                }
            }
        }
    )
    p = vision.parse(raw, q, audit=True)[0]
    assert p.confidence == 0
    assert p.target is None


@pytest.mark.parametrize(
    ("risk", "evidence"),
    [
        (
            "clear",
            "The receiver has its opening at the top, above the water surface; "
            "its lower side ends are submerged. "
            "It is not shown inverted with its opening under water.",
        ),
        ("unclear_label", "Two label leaders cross here."),
        ("incomplete_view", "The frame ends at the missing endpoint."),
        ("competing_geometry", "The terminal could touch either edge."),
        ("occluded", "The junction is hidden behind a correction."),
    ],
)
def test_ambiguity_overrides_three_matching_scores(
    settings: Settings, risk: str, evidence: str
) -> None:
    cfg = configured(settings)
    client = OpenAIClient(cfg)
    q = QuestionSpec(
        1, "1", "Check each feature.", 2, (PointSpec(1, "Connection", 1), PointSpec(2, "Source", 1))
    )

    def response(body: dict[str, Any]) -> dict[str, Any]:
        fields = body["text"]["format"]["schema"]["properties"]["points"]["properties"]
        audit = "risk" in fields["p1"]["required"]
        return envelope(
            json.dumps(
                {
                    "points": {
                        key: {
                            "awarded_marks": int(key == "p2"),
                            "target": [1, 240, 250],
                            "evidence": evidence if key == "p1" else "visible source",
                            "confidence": 0.99,
                            "error_category": "correct" if key == "p2" else "conceptual_error",
                            **(
                                {
                                    "risk": risk if key == "p1" else "clear",
                                    "relation": "contradicted" if key == "p1" else "supported",
                                }
                                if audit
                                else {}
                            ),
                        }
                        for key in fields
                    }
                }
            )
        )

    with patch.object(client, "_request", side_effect=response):
        result = vision.assess_regions(
            cfg,
            ExamSpec(SUBJECTS[0], (q,)),
            client.model,
            client,
            [vision._jpeg(Image.new("RGB", (60, 60), "white"), 1600)],
            False,
            drawing=True,
        )
    first, second = result.questions[0].points
    assert first.verification
    assert first.verification["status"] == "ambiguous"
    assert "anchor" not in first.verification
    assert first.confidence == 0
    assert second.verification
    assert second.verification["status"] == "verified"
    assert "anchor" in second.verification
