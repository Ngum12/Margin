"""v10.1 G-D02-4: the teacher-approved guide decides, from the student's own words.

Pure decision tests on ``stacks.concern``: the hold rules that drive the board and the
worker. Each case is one verified, high-confidence point (two blind reads that agree, at or
above the 95 % threshold), so any hold comes from the guide-authority rules alone. All
"student" text is invented for the case; subjects vary to show no subject is special-cased.
"""

from typing import Any

import pytest

from app.db.models import ErrorCategory, Exam, MarkDecision, MarkSchemePoint, Question, Script
from app.services import stacks, vision


def _case(
    criterion: str,
    *,
    awarded: int,
    category: str,
    evidence: str,
    words: list[str] | None,
    method: str | None = None,
    alternatives: list[str] | None = None,
    marks: int = 1,
) -> tuple[Exam, Script, dict[tuple[int, int], MarkDecision]]:
    point = MarkSchemePoint(
        id=7,
        description=criterion,
        half_marks=2 * marks,
        alternatives=alternatives or [],
        rules={},
        position=0,
    )
    question = Question(
        id=3,
        label="1",
        prompt_text="Answer the question.",
        max_half_marks=2 * marks,
        position=0,
        groups=[],
        answer_space="lines",
        figure_path=None,
        points=[point],
    )
    exam = Exam(questions=[question])
    script = Script(id=11, manual_reason=None)
    trace: dict[str, Any] = {
        "status": "verified",
        "checks": [
            {"marks": awarded, "category": category, "confidence": 0.99},
            {"marks": awarded, "category": category, "confidence": 0.99},
            {"marks": awarded, "category": category, "confidence": 0.99},
        ],
    }
    if words is not None:
        trace["student_text"] = words
    if method is not None:
        trace["method"] = method
    decision = MarkDecision(
        script_id=11,
        mark_scheme_point_id=7,
        proposed_half_marks=2 * awarded,
        error_category=ErrorCategory(category),
        confidence=0.99,
        evidence=evidence,
        model_name="gpt-6-luna",
        model_version="openai:gpt-6-luna",
        prompt_version=vision.CLOUD_VERSION,
        verification=trace,
    )
    return exam, script, {(11, 7): decision}


def _hold(**kw: Any) -> str | None:
    found = stacks.concern(*_case(**kw))
    return found[0] if found else None


def test_silent_unit_deduction_is_held_physics() -> None:
    # The student's value is the guide's value; the criterion never asks for a unit.
    assert (
        _hold(
            criterion="Resultant force = 12 N",
            awarded=0,
            category="conceptual_error",
            evidence='L2 "F = 12" does not satisfy this criterion',
            words=["F = 12", "F = 12"],
        )
        == "unit"
    )


def test_unit_required_by_the_guide_and_stated_may_be_deducted_physics() -> None:
    assert (
        _hold(
            criterion="12 N with the unit newton stated",
            awarded=0,
            category="conceptual_error",
            evidence='L2 "F = 12": unit missing; the guide requires the unit',
            words=["F = 12", "F = 12"],
        )
        is None
    )


def test_wrong_value_may_be_deducted_without_unit_talk_mathematics() -> None:
    assert (
        _hold(
            criterion="x = 7",
            awarded=0,
            category="conceptual_error",
            evidence='L3 "x = 9" is not the required value',
            words=["x = 9", "x = 9"],
        )
        is None
    )


def test_guide_only_quotation_is_not_student_notation_chemistry() -> None:
    # R1 O-1: the explanation quotes the guide's "0.5 x 24"; the student wrote words.
    assert (
        _hold(
            criterion="Uses 0.5 x 24 to find the moles",
            awarded=1,
            category="correct",
            evidence='L1 half of 24 gives 12, matching "0.5 x 24"',
            words=["half of 24 = 12", "half of 24 = 12"],
        )
        is None
    )


def test_guide_quotation_without_student_words_is_stripped_for_older_reads() -> None:
    assert (
        _hold(
            criterion="Uses 0.5 x 24 to find the moles",
            awarded=1,
            category="correct",
            evidence='L1 half of 24 gives 12, matching "0.5 x 24"',
            words=None,
        )
        is None
    )


def test_student_written_ambiguous_notation_still_holds_mathematics() -> None:
    assert (
        _hold(
            criterion="Calculates 0.5 x 24 = 12",
            awarded=1,
            category="correct",
            evidence="L1 product computed",
            words=["0.5 x 24 = 12", "0.5 x 24 = 12"],
        )
        == "notation"
    )


def test_fraction_read_from_handwriting_is_judged_on_the_students_words() -> None:
    assert (
        _hold(
            criterion="Gives the probability 3/4",
            awarded=1,
            category="correct",
            evidence="L2 3/4 stated",
            words=["P = 3/4", "P = 3/4"],
        )
        is None
    )


def test_unreadable_handwriting_holds_geography() -> None:
    assert (
        _hold(
            criterion="Names the river delta",
            awarded=1,
            category="correct",
            evidence="L1 the name reads [?] delta",
            words=["[?] delta", "[?] delta"],
        )
        == "notation"
    )


def test_penalty_without_direct_evidence_is_held_biology() -> None:
    assert (
        _hold(
            criterion="States that enzymes are denatured above 40 degrees",
            awarded=0,
            category="conceptual_error",
            evidence="does not meet the criterion",
            words=["", ""],
        )
        == "evidence"
    )


def test_true_omission_is_not_an_evidence_hold_english() -> None:
    assert (
        _hold(
            criterion="Identifies the narrator's tone",
            awarded=0,
            category="omitted",
            evidence="L4 nothing written for this part",
            words=["", ""],
        )
        is None
    )


def test_negation_and_synonym_permitted_by_the_guide_are_accepted() -> None:
    assert (
        _hold(
            criterion="States that the reaction is not reversible",
            awarded=1,
            category="correct",
            evidence="L1 irreversible, a permitted synonym",
            words=["the reaction cannot be reversed", "the reaction cannot be reversed"],
            method="guide",
            alternatives=["irreversible"],
        )
        is None
    )


@pytest.mark.parametrize(
    "criterion",
    [
        "Solves the simultaneous equations by substitution",  # mathematics
        "Finds the moles from the balanced equation",  # chemistry
        "Explains the result using the energy transfer diagram",  # physics
    ],
)
def test_method_the_guide_does_not_cover_opens_a_clarification(criterion: str) -> None:
    # Full marks would be confirmed automatically in v10; the guide must decide instead.
    assert (
        _hold(
            criterion=criterion,
            awarded=1,
            category="correct",
            evidence="L2 correct result by a different valid method",
            words=["result by elimination", "result by elimination"],
            method="other",
        )
        == "clarification"
    )


def test_empty_student_words_never_switch_off_the_notation_check_physics() -> None:
    """A read that fills the field with nothing still quotes the page in its explanation:
    the notation check falls back to that quotation, exactly as for a read without the field."""
    assert (
        _hold(
            criterion="Work done 1500 J",
            awarded=1,
            category="correct",
            evidence='L3 "1,500 J" written as the result',
            words=["", ""],
        )
        == "notation"
    )


def test_empty_student_words_on_a_true_omission_add_no_hold() -> None:
    assert (
        _hold(
            criterion="Names the treaty of 1648",
            awarded=0,
            category="omitted",
            evidence="L4 no answer visible for this criterion",
            words=["", ""],
        )
        is None
    )


def test_an_expression_in_words_is_not_a_stated_value_physics() -> None:
    """ "3 divided by 40" restates the guide's numbers as a calculation, so the deduction is
    about the method, never only a unit: it may stand without a unit hold."""
    assert (
        _hold(
            criterion="Sets up 3 x 40",
            awarded=0,
            category="conceptual_error",
            evidence="L2 the division is inverted",
            words=["3 divided by 40", "3 divided by 40"],
        )
        is None
    )


def test_an_expression_in_french_words_is_not_a_stated_value_chemistry() -> None:
    assert (
        _hold(
            criterion="Pose 2,5 x 8",
            awarded=0,
            category="conceptual_error",
            evidence="L1 l'opération est inversée",
            words=["2,5 divisé par 8", "2,5 divisé par 8"],
        )
        is None
    )


def test_the_guides_value_alone_still_holds_for_the_unit_mathematics() -> None:
    assert (
        _hold(
            criterion="Area 40",
            awarded=0,
            category="conceptual_error",
            evidence="L3 incomplete",
            words=["40", "40"],
        )
        == "unit"
    )
