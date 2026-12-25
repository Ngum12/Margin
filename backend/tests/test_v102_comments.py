"""v10.2 (D02 R3) automatic comments: silence is allowed, at most one specific hint per script,
the same wording is never written twice, and English and French behave alike. Teacher notes keep
their precedence (test_feedback_comments)."""

import pytest

from app.db.models import ErrorCategory
from app.services import feedback_comments
from app.services.feedback_comments import plan
from tests.test_feedback_comments import _point, _question, _right, _sides, _wrong


@pytest.mark.parametrize("language", ["en", "fr"])
def test_nothing_useful_to_say_means_silence(language: str) -> None:
    small = [_question(1, [_point(10, 1, 1, ErrorCategory.CORRECT)])]
    result = plan(small, "selective", language, _sides(small))
    assert result.comments == []


@pytest.mark.parametrize("language", ["en", "fr"])
def test_one_specific_hint_for_the_largest_loss(language: str) -> None:
    questions = [
        _wrong(1, lost=1, category=ErrorCategory.OMITTED),
        _wrong(2, lost=3, category=ErrorCategory.CONCEPTUAL_ERROR),
        _wrong(3, lost=2, category=ErrorCategory.OMITTED),
    ]
    result = plan(questions, "selective", language, _sides(questions))
    hints = [c for c in result.comments if c.kind == "hint"]
    assert len(hints) == feedback_comments.MAX_HINTS_PER_SCRIPT == 1
    assert hints[0].question_id == 2  # the largest deduction, with its own category's wording
    expected = {
        "en": "Revisit this idea and check each step.",
        "fr": "Revoyez cette notion et chaque étape.",
    }[language]
    assert hints[0].text == expected
    assert {s["question"] for s in result.suppressed} == {1, 3}
    assert all(s["reason"] in ("hint_cap", "repeat") for s in result.suppressed)


@pytest.mark.parametrize("language", ["en", "fr"])
def test_the_same_wording_is_never_written_twice(language: str) -> None:
    questions = [_wrong(i, lost=1) for i in range(1, 4)] + [_right(4), _right(5), _right(6)]
    result = plan(questions, "selective", language, _sides(questions))
    texts = [c.text.casefold() for c in result.comments]
    assert len(texts) == len(set(texts)) == 2
    assert [c.kind for c in result.comments] == ["hint", "positive"]
    reasons = {(s["question"], s["reason"]) for s in result.suppressed}
    assert {(2, "repeat"), (3, "repeat"), (5, "repeat"), (6, "repeat")} <= reasons


def test_english_and_french_choose_the_same_comments() -> None:
    questions = [_wrong(1, lost=2, category=ErrorCategory.OMITTED), _wrong(2), _right(3)]
    sides = _sides(questions)
    en = plan(questions, "selective", "en", sides)
    fr = plan(questions, "selective", "fr", sides)
    assert [(c.question_id, c.kind) for c in en.comments] == [
        (c.question_id, c.kind) for c in fr.comments
    ]
    assert en.suppressed == fr.suppressed
    assert all(a.text != b.text for a, b in zip(en.comments, fr.comments, strict=True))


def test_a_teachers_note_is_never_counted_as_a_repeat_or_capped() -> None:
    note = "Show the working for each step."
    questions = [_wrong(1, comment=note), _wrong(2, comment=note), _wrong(3)]
    result = plan(questions, "selective", "en", _sides(questions))
    manual = [c for c in result.comments if c.kind == "manual"]
    assert [c.question_id for c in manual] == [1, 2]
