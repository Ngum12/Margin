"""v10.1 G-D02-5: comments follow regrades. Synthetic review views only, no scan or model."""

import pytest

from app.db.models import ErrorCategory, Exam
from app.services.f100c1 import signature
from app.services.feedback_comments import plan
from tests.test_feedback_comments import _point, _question, _right, _sides, _wrong


@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_regrade_to_full_marks_removes_the_hint(language: str) -> None:
    before = [_wrong(1, category=ErrorCategory.OMITTED), _right(2)]
    hinted = plan(before, "selective", language, _sides(before)).comments
    assert (1, "hint") in [(c.question_id, c.kind) for c in hinted]
    after = [_right(1), _right(2)]  # the teacher regrades question 1 to full marks
    comments = plan(after, "selective", language, _sides(after)).comments
    assert all(c.kind != "hint" for c in comments)
    assert all(c.text not in {h.text for h in hinted if h.kind == "hint"} for c in comments)


@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_regrade_changes_the_hint_to_the_new_category(language: str) -> None:
    omitted = plan([_wrong(1, category=ErrorCategory.OMITTED)], "selective", language, {1: 1})
    conceptual = plan(
        [_wrong(1, category=ErrorCategory.CONCEPTUAL_ERROR)], "selective", language, {1: 1}
    )
    assert omitted.comments[0].text != conceptual.comments[0].text


def test_a_regrade_to_undecided_withdraws_the_comment() -> None:
    reopened = _question(1, [_point(10, 1, None, None), _point(11, 1, 1, ErrorCategory.CORRECT)])
    assert plan([reopened], "selective", "en", {1: 1}).comments == []


def test_a_regrade_makes_the_drawn_plan_stale() -> None:
    class View:
        def __init__(self, text: str) -> None:
            self.text = text

        def model_dump_json(self, exclude: object = None) -> str:
            return self.text

    exam = Exam(comment_mode="selective", approved_guide_revision_id=1)
    drawn = signature(View('{"final": 1}'), exam, "selective")  # type: ignore[arg-type]
    assert signature(View('{"final": 2}'), exam, "selective") != drawn  # type: ignore[arg-type]
