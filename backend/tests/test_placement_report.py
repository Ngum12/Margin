"""v10 workstream 2: every deduction falls in exactly one reported category."""

from app.services.f100c1 import placement_report


def _cross(point: int, placement: str) -> dict[str, object]:
    return {"kind": "cross", "point": point, "placement": placement, "lines": []}


def test_categories_are_separate_and_add_up() -> None:
    pages = [
        {
            "items": [
                _cross(1, "detail"),
                _cross(2, "margin"),
                _cross(3, "line"),
                {"kind": "tick", "point": 4, "placement": "detail", "lines": []},
                {"kind": "score", "label": "1", "text": "1/4", "lines": []},
            ]
        }
    ]
    suppressed = [
        {"point": 5, "sign": "cross", "reason": "no_space"},
        {"point": 6, "sign": "cross", "reason": "unsafe_detail"},
        {"point": 7, "sign": "cross", "reason": "not_exact"},
    ]
    report = placement_report(pages, suppressed)
    assert report == {
        "deductions": 6,
        "detail": 1,
        "margin": 1,
        "beside_answer": 1,
        "no_safe_location": 2,
        "no_reference": 1,
        "localisation_error": None,
    }
    parts = ("detail", "margin", "beside_answer", "no_safe_location", "no_reference")
    assert sum(report[k] for k in parts) == report["deductions"]


def test_a_plan_never_claims_a_localisation_error() -> None:
    # Only the external scorer holds reference coordinates.
    assert placement_report([], [])["localisation_error"] is None
    assert placement_report([], [])["deductions"] == 0
