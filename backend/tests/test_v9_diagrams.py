"""Margin v9 component-level visual reasoning across subjects, in English and French.

Synthetic parts and mocked transports only. No key, network or recorded readings. A
hidden part is never assumed correct. Parts can make a reading stricter; they relax a
holistic "occluded" only for a hidden part the criterion does not need.
"""

import json
from typing import Any
from unittest.mock import patch

import pytest
from PIL import Image

from app.ai.openai_client import OpenAIClient
from app.ai.types import ExamSpec, PointSpec, QuestionSpec
from app.config import Settings
from app.services import verification, vision
from app.services import visual_features as vf
from tests.test_openai_marking import configured, envelope
from tests.test_visual_audit import SUBJECTS


def part(
    name: str,
    visibility: str = "visible",
    meets: str = "yes",
    *,
    needed: bool = True,
    connectivity: str = "not_applicable",
    confidence: float = 0.99,
    contradictions: tuple[str, ...] = (),
    ambiguity: str | None = None,
) -> vf.Feature:
    return vf.Feature(
        name,
        needed,
        visibility,
        meets,
        confidence,
        connectivity,
        contradictions=contradictions,
        ambiguity=ambiguity,
    )


CASES: list[tuple[str, list[vf.Feature], bool, str, str]] = [
    # (case, parts, full credit?, holistic risk, combined risk)
    (
        "biology_leader_line_to_nucleus",
        [part("label nucleus"), part("leader line ends on nucleus", connectivity="joined")],
        True,
        "clear",
        "clear",
    ),
    ("biology_incorrect_label", [part("label on cell wall", meets="no")], False, "clear", "clear"),
    (
        "biology_wrong_label_yet_full_score",
        [part("label on cell wall", meets="no")],
        True,
        "clear",
        "competing_geometry",
    ),
    ("biology_missing_vacuole", [part("vacuole", "absent", "no")], False, "clear", "clear"),
    (
        "geography_north_arrow_visible_river_centre_hidden",
        [
            part("north arrow labelled N"),
            part("river runs roughly north-south"),
            part("river centre course", "hidden", "unknown", needed=False),
        ],
        True,
        "occluded",
        "clear",
    ),
    (
        "geography_bridge_hidden",
        [part("bridge over the river", "hidden", "unknown")],
        True,
        "occluded",
        "occluded",
    ),
    (
        "geography_relative_position_reversed",
        [part("school west of river", meets="no"), part("clinic east of river", meets="no")],
        False,
        "clear",
        "clear",
    ),
    (
        "mathematics_graph_axes_and_scale",
        [part("labelled axes"), part("even scale")],
        True,
        "clear",
        "clear",
    ),
    (
        "mathematics_hidden_boundary_symbol",
        [part("open circle at 2", "hidden", "unknown")],
        True,
        "occluded",
        "occluded",
    ),
    (
        "mathematics_ray_direction_with_hidden_symbol",
        [
            part("ray points right"),
            part("ray starts at the boundary position 2"),
            part("open or closed symbol", "hidden", "unknown", needed=False),
        ],
        True,
        "occluded",
        "clear",
    ),
    (
        "mathematics_ray_origin_hidden",
        [part("ray points right"), part("ray starts at the boundary", "hidden", "unknown")],
        True,
        "occluded",
        "occluded",
    ),
    (
        "mathematics_inequality_points_the_wrong_way",
        [
            part("ray points right", meets="no"),
            part("open or closed symbol", "hidden", "unknown", needed=False),
        ],
        False,
        "occluded",
        "clear",
    ),
    (
        "mathematics_faint_construction_arcs",
        [part("intersecting arcs", "partial", "unknown", ambiguity="faint")],
        True,
        "clear",
        "occluded",
    ),
    (
        "physics_wire_crossing_or_junction",
        [part("junction dot at the crossing", meets="unknown", connectivity="unknown")],
        True,
        "clear",
        "competing_geometry",
    ),
    (
        "physics_open_switch_gap",
        [part("switch contacts", meets="no", connectivity="gap")],
        False,
        "clear",
        "clear",
    ),
    (
        "physics_closed_switch_claimed_over_a_gap",
        [part("switch contacts", connectivity="gap")],
        True,
        "clear",
        "competing_geometry",
    ),
    (
        "physics_force_arrow",
        [part("arrow points down"), part("labelled weight")],
        True,
        "clear",
        "clear",
    ),
    (
        "chemistry_delivery_tube_under_a_blot",
        [part("delivery tube ends under water", "hidden", "unknown")],
        True,
        "clear",
        "occluded",
    ),
    (
        "contradictory_observations",
        [part("switch blade", contradictions=("open in one view, closed in another",))],
        True,
        "clear",
        "competing_geometry",
    ),
    (
        "relax_never_overrides_competing_geometry",
        [part("ray points right"), part("symbol", "hidden", "unknown", needed=False)],
        True,
        "competing_geometry",
        "competing_geometry",
    ),
    (
        "relax_needs_a_genuinely_unneeded_hidden_part",
        [part("ray points right")],
        True,
        "occluded",
        "occluded",
    ),
    (
        "low_part_confidence_left_to_the_score_cutoff",
        [part("label", confidence=0.8)],
        True,
        "clear",
        "clear",
    ),
]


@pytest.mark.parametrize(("case", "parts", "full", "holistic", "expected"), CASES)
def test_component_risk(
    case: str, parts: list[vf.Feature], full: bool, holistic: str, expected: str
) -> None:
    assert vf.component_risk(holistic, parts, full) == expected, case


def test_without_parts_the_holistic_risk_stands() -> None:
    for risk in vision.RISKS:
        assert vf.component_risk(risk, None, True) == risk


def test_assessment_reasons() -> None:
    assert vf.assess([part("vacuole", "absent", "no")]).reason == "missing_component"
    assert vf.assess([part("switch", connectivity="gap", meets="no")]).reason == (
        "broken_connection"
    )
    hidden = vf.assess([part("bridge", "hidden", "unknown")])
    assert hidden.decidable is False
    assert hidden.blocking == ("bridge",)
    assert vf.assess([part("label", confidence=0.9)]).reason == "low_confidence"
    assert vf.assess([part("x", needed=False)]).reason == "missing_information"
    # A visible, confident failure decides the point even beside a hidden part.
    mixed = vf.assess([part("direction", meets="no"), part("symbol", "hidden", "unknown")])
    assert (mixed.decidable, mixed.satisfied) == (True, False)
    # A hidden needed part is never credited, however confident the rest is.
    assert vf.assess([part("direction"), part("symbol", "hidden", "unknown")]).satisfied is None


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        "ray",
        [{"name": "ray"}],
        [{**dict.fromkeys(vf.COMPONENT_ITEM["required"], "x")}],  # type: ignore[call-overload]
        [
            {
                "name": "ray",
                "needed": True,
                "visibility": "visible",
                "meets": "yes",
                "connectivity": "joined",
                "confidence": 1.5,
            }
        ],
        [
            {
                "name": "",
                "needed": True,
                "visibility": "visible",
                "meets": "yes",
                "connectivity": "joined",
                "confidence": 0.9,
            }
        ],
        [
            {
                "name": "ray",
                "needed": "yes",
                "visibility": "visible",
                "meets": "yes",
                "connectivity": "joined",
                "confidence": 0.9,
            }
        ],
        [{"name": f"p{i}"} for i in range(7)],
    ],
)
def test_malformed_parts_are_ignored(value: object) -> None:
    assert vf.parse_components(value) is None


# --- End to end through the shared visual reader, mocked transport -------------------------


def _component(name: str, visibility: str, meets: str, needed: bool) -> dict[str, Any]:
    return {
        "name": name,
        "needed": needed,
        "visibility": visibility,
        "meets": meets,
        "connectivity": "not_applicable",
        "confidence": 0.99,
    }


def _run(
    settings: Settings,
    rule: str,
    audit: dict[str, Any],
    *,
    question: str = "Draw the solution set on the number line.",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cfg = configured(settings)
    marker = OpenAIClient(cfg)
    q = QuestionSpec(1, "1", question, 1, (PointSpec(1, rule, 1),))
    bodies: list[dict[str, Any]] = []

    def reply(body: dict[str, Any]) -> dict[str, Any]:
        bodies.append(body)
        p: dict[str, Any] = {
            "awarded_marks": 1,
            "confidence": 0.99,
            "target": [1, 848, 396],
            "error_category": "correct",
            "evidence": "The ray extends right from 2 with an arrow.",
        }
        if len(bodies) >= 3:
            p.update(audit)
        return envelope(json.dumps({"points": {"p1": p}}, ensure_ascii=False))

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
    trace = out.questions[0].points[0].verification
    assert trace is not None
    return trace, bodies


RAY = "The solution ray points right from the chosen boundary."
RAY_FR = "Le rayon solution pointe vers la droite depuis la borne choisie."


@pytest.mark.parametrize("rule", [RAY, RAY_FR])
def test_visible_ray_is_decided_beside_a_hidden_symbol(settings: Settings, rule: str) -> None:
    audit = {
        "relation": "supported",
        "risk": "occluded",
        "evidence": "The ray points right from 2; ink hides whether the circle is open.",
        "components": [
            _component("ray points right", "visible", "yes", True),
            _component("ray starts at 2", "visible", "yes", True),
            _component("open or closed circle", "hidden", "unknown", False),
        ],
    }
    trace, bodies = _run(settings, rule, audit)
    assert len(bodies) == 3
    audit_schema = bodies[2]["text"]["format"]["schema"]["properties"]["points"]["properties"]
    assert "components" in audit_schema["p1"]["required"]
    first_schema = bodies[0]["text"]["format"]["schema"]["properties"]["points"]["properties"]
    assert "components" not in first_schema["p1"]["properties"]
    assert vf.COMPONENT_PROMPT in bodies[2]["instructions"] + json.dumps(bodies[2]["input"])
    assert trace["status"] == "verified"
    assert trace["risk"] == "clear"
    assert "Not credited" in trace["spatial_evidence"]
    assert [c["name"] for c in trace["components"]][-1] == "open or closed circle"
    assert verification.hold_reason(trace) is None


def test_hidden_ray_origin_is_held_and_explained(settings: Settings) -> None:
    audit = {
        "relation": "supported",
        "risk": "occluded",
        "evidence": "Ink hides where the ray begins.",
        "components": [
            _component("ray points right", "visible", "yes", True),
            _component("ray starts at the boundary", "hidden", "unknown", True),
        ],
    }
    trace, _ = _run(settings, RAY, audit)
    assert trace["status"] == "ambiguous"
    assert verification.hold_reason(trace) == "obscured_evidence"
    assert "anchor" not in trace


def test_parts_never_override_the_readings_own_ambiguity(settings: Settings) -> None:
    audit = {
        "relation": "ambiguous",
        "risk": "occluded",
        "evidence": "The blob conceals where the ray begins.",
        "components": [
            _component("ray points right", "visible", "yes", True),
            _component("open or closed circle", "hidden", "unknown", False),
        ],
    }
    trace, _ = _run(settings, RAY, audit)
    assert trace["status"] == "ambiguous"


def test_recorded_v8_reading_without_parts_keeps_the_v8_hold(settings: Settings) -> None:
    audit = {"relation": "supported", "risk": "occluded", "evidence": "Hidden circle."}
    trace, _ = _run(settings, RAY, audit)
    assert trace["status"] == "ambiguous"
    assert "components" not in trace


def test_needed_hidden_part_overrides_a_clear_holistic_risk(settings: Settings) -> None:
    audit = {
        "relation": "supported",
        "risk": "clear",
        "evidence": "Le tube semble se terminer sous l'eau.",
        "components": [_component("extrémité du tube", "hidden", "unknown", True)],
    }
    trace, _ = _run(
        settings,
        "Le tube de dégagement se termine sous l'eau dans l'éprouvette.",
        audit,
        question="Dessinez l'appareil pour recueillir le gaz.",
    )
    assert trace["status"] == "ambiguous"
    assert trace["risk"] == "occluded"


@pytest.mark.parametrize(
    ("trace", "reason"),
    [
        ({"status": "verified"}, None),
        ({"status": "ambiguous", "risk": "occluded"}, "obscured_evidence"),
        ({"status": "ambiguous", "risk": "competing_geometry"}, "ambiguous_geometry"),
        ({"status": "ambiguous", "risk": "unclear_label"}, "ambiguous_geometry"),
        ({"status": "ambiguous", "risk": "incomplete_view"}, "cropping_problem"),
        ({"status": "unreadable"}, "illegible_handwriting"),
        ({"status": "split"}, "contradictory_decisions"),
        ({"status": "reason"}, "contradictory_decisions"),
        ({"status": "confidence", "risk": "clear"}, "low_confidence"),
        ({"status": "zero"}, "missing_information"),
        ({"status": "unexpected"}, "incomplete_model_response"),
        (None, None),
    ],
)
def test_hold_reasons(trace: dict[str, Any] | None, reason: str | None) -> None:
    assert verification.hold_reason(trace) == reason
    assert reason is None or reason in verification.HOLD_REASONS
