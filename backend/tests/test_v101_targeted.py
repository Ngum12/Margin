"""v10.1 G-D02-4: inconsistent deduction evidence gets one targeted read, then a hold.

Pure: a fake reader stands in for the cloud transport; every reply is SIMULATED.
"""

from typing import Any

from app.ai.types import PointProposal, PointSpec, QuestionSpec
from app.db.models import ErrorCategory
from app.services import evidence_rules
from app.services.vision import _targeted_unit_check

UNIT = PointSpec(7, "154 cm2 (unit required)", 1)
NO_UNIT = PointSpec(8, "x = 4", 1)
QUESTION = QuestionSpec(3, "2", "Find the area.", 2, (UNIT, NO_UNIT))


def _deduction(
    point: PointSpec, words: str, evidence: str = "L3 does not satisfy"
) -> PointProposal:
    return PointProposal(
        point.id,
        0,
        evidence,
        0.97,
        ErrorCategory.CONCEPTUAL_ERROR,
        verification={"status": "verified", "student_text": [words, words]},
        student_text=words,
        method="guide",
    )


class Reader:
    def __init__(self, reply: dict[int, PointProposal]) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str, list[int]]] = []

    def __call__(self, instruction: str, **kw: Any) -> tuple[PointProposal, ...]:
        self.calls.append((instruction, kw["purpose"], [p.id for p in kw["scope"].points]))
        return tuple(self.reply[p.id] for p in kw["scope"].points if p.id in self.reply)


def _issue(p: PointProposal, point: PointSpec) -> str | None:
    return evidence_rules.deduction_issue(
        p.verification, p.evidence, p.error_category.value, point.description, []
    )


def test_a_targeted_read_naming_the_missing_unit_lets_the_deduction_stand() -> None:
    before = _deduction(UNIT, "154")
    assert _issue(before, UNIT) == "unit"  # held in v10.1 first pass (R2 dev2: MAT C02)
    reader = Reader({UNIT.id: _deduction(UNIT, "154", "value 154 correct, unit missing (cm2)")})
    (after,) = _targeted_unit_check(QUESTION, (before,), reader)
    assert reader.calls == [(reader.calls[0][0], "targeted_unit", [UNIT.id])]
    assert "p7" in reader.calls[0][0] or "7" in reader.calls[0][0]
    assert "L3 does not satisfy" not in reader.calls[0][0]  # blind: no earlier evidence sent
    assert (after.verification or {})["targeted"] == {"reason": "unit", "confirmed": True}
    assert _issue(after, UNIT) is None
    assert (after.awarded_marks, after.error_category) == (0, ErrorCategory.CONCEPTUAL_ERROR)


def test_a_targeted_read_that_disagrees_keeps_the_hold_and_never_awards() -> None:
    before = _deduction(UNIT, "154")
    award = PointProposal(
        UNIT.id,
        1,
        "154 cm2 seen",
        0.98,
        ErrorCategory.CORRECT,
        student_text="154 cm2",
        method="guide",
    )
    (after,) = _targeted_unit_check(QUESTION, (before,), Reader({UNIT.id: award}))
    assert (after.verification or {})["targeted"] == {"reason": "unit", "confirmed": False}
    assert after.awarded_marks == 0  # the targeted read never changes the mark itself
    assert _issue(after, UNIT) == "unit"


def test_a_targeted_read_without_the_unit_reason_keeps_the_hold() -> None:
    before = _deduction(UNIT, "154")
    vague = _deduction(UNIT, "154", "does not satisfy this criterion")
    (after,) = _targeted_unit_check(QUESTION, (before,), Reader({UNIT.id: vague}))
    assert (after.verification or {})["targeted"]["confirmed"] is False
    assert _issue(after, UNIT) == "unit"


def test_no_targeted_read_for_a_unit_the_guide_does_not_require() -> None:
    before = _deduction(NO_UNIT, "x = 4")
    reader = Reader({})
    assert _targeted_unit_check(QUESTION, (before,), reader) == (before,)
    assert reader.calls == []
    assert _issue(before, NO_UNIT) == "unit"  # held: never deducted for an unrequired unit


def test_no_targeted_read_for_a_clear_deduction() -> None:
    before = _deduction(UNIT, "77", "77 is the radius squared halved, not the area")
    reader = Reader({})
    assert _targeted_unit_check(QUESTION, (before,), reader) == (before,)
    assert reader.calls == []


def test_an_expression_of_the_guides_numbers_is_not_a_stated_value() -> None:
    """R2 dev2 PHY C02: "8 / 120" against "Substitutes 120 and 8" is a supported deduction,
    not a value-equals-guide case (which would hold it as a unit question)."""
    point = PointSpec(9, "Substitutes 120 and 8", 1)
    assert _issue(_deduction(point, "8 / 120"), point) is None
    # Several reads are judged one by one: joining them never forms an expression.
    joined = _deduction(UNIT, "154")
    assert joined.verification is not None
    joined.verification["student_text"] = ["154", "154 cm2"]
    assert _issue(joined, UNIT) == "unit"
