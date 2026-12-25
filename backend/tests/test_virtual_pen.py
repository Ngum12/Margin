"""Virtual device safety, independent of the marking model."""

from dataclasses import replace

import pytest
from PIL import Image, ImageDraw

from app.db.models import ErrorCategory
from app.redpen.layout import Mark
from app.redpen.plotter import PenHoldError, Surface, score, shape
from app.schemas.review import ReviewPointOut, ReviewQuestionOut
from app.services.f100c1 import symbols


def test_collision_and_empty_margin() -> None:
    paper = Image.new("RGB", (1260, 1782), "white")
    ImageDraw.Draw(paper).rectangle((560, 545, 640, 655), fill="navy")
    original = paper.tobytes()
    surface = Surface(paper)
    assert not surface.reserve(shape("tick", "", 100, 100))
    assert not surface.reserve(shape("tick", "", 2, 100))
    assert surface.reserve(shape("tick", "", 125, 100))
    assert not surface.reserve(shape("cross", "", 125, 100))
    assert original == paper.tobytes()
    with pytest.raises(PenHoldError, match="penSpace"):
        score(Surface(Image.new("RGB", paper.size, "black")), "1", "2/3", 18, 82, 125)


def test_mixed_marks_and_ambiguous_error() -> None:
    paper = Image.new("RGB", (1260, 1782), "white")
    pts = []
    marks = []
    for i, n in enumerate([1, 0, 1], 1):
        pts.append(
            ReviewPointOut(
                id=i,
                position=i,
                description="A criterion",
                alternatives=[],
                max_marks=1,
                decision_id=10 + i,
                proposed_marks=n,
                evidence="A line",
                confidence=0.99,
                error_category=ErrorCategory.CORRECT if n else ErrorCategory.CONCEPTUAL_ERROR,
                deducted=1 - n,
                final_marks=n,
                final_category=ErrorCategory.CORRECT if n else ErrorCategory.CONCEPTUAL_ERROR,
                decided_at=None,
                model_name="local",
                model_version="1",
                prompt_version="1",
            )
        )
        marks.append(
            Mark(
                "tick" if n else "cross",
                0.6,
                0.25 + 0.03 * i,
                0.01,
                question_id=1,
                point_id=i,
                evidence_aligned=True,
            )
        )
    q = ReviewQuestionOut(
        id=1,
        label="1(a)",
        prompt_text="Explain",
        max_marks=3,
        points=pts,
        comment="",
        proposed_total=2,
        final_total=2,
        deductions=1,
        marks_deducted=1,
    )
    anchor = Mark("score", 0.12, 0.28, 0.01, "2/3", question_id=1)
    draws, skipped = symbols(Surface(paper), q, marks, anchor, 135)
    assert skipped == 0
    assert [m["kind"] for m in draws] == ["tick", "cross", "tick", "score"]
    assert draws[1]["decision"] == 12
    marks[1] = replace(marks[1], evidence_aligned=False)
    draws, skipped = symbols(Surface(paper), q, marks, anchor, 135)
    assert skipped == 1
    assert [m["kind"] for m in draws] == ["tick", "tick", "score"]
    with pytest.raises(PenHoldError, match="penCheck"):
        symbols(Surface(paper), q, [*marks, marks[0]], anchor, 135)
    with pytest.raises(PenHoldError, match="penCheck"):
        symbols(Surface(paper), q, marks, replace(anchor, text="3/3"), 135)


def test_shifted_labels_require_full_ordered_recovery() -> None:
    from app.redpen.layout import QuestionMarks
    from app.redpen.printed import PrintedAnswer, _template, register

    contrast = Image.new("L", (900, 1272), 0)
    items = []
    for i, (expected, actual) in enumerate([(204, 206), (589, 712), (779, 893)]):
        label = f"3({chr(97 + i)})"
        q = QuestionMarks(i + 1, label, "1/1", (), "")
        items.append(PrintedAnswer(q, expected * 297 / 1272 + 7.4, 40, "lines", 10))
        tpl = _template(label)
        assert tpl is not None
        contrast.paste(tpl, (110, actual))
    boxes, _ = register(contrast, items)
    assert [b[1] for b in boxes] == [206, 712, 893]
    ImageDraw.Draw(contrast).rectangle((95, 705, 160, 750), fill=0)
    assert not register(contrast, items)[0]


def test_withheld_signs_are_recorded_with_a_reason() -> None:
    """v9: pen up on an unsafe cross, and the plan says which criterion and why."""
    paper = Image.new("RGB", (1260, 1782), "white")
    point = ReviewPointOut(
        id=4,
        position=0,
        description="A criterion",
        alternatives=[],
        max_marks=1,
        decision_id=40,
        proposed_marks=0,
        evidence="A line",
        confidence=0.99,
        error_category=ErrorCategory.CONCEPTUAL_ERROR,
        deducted=1,
        final_marks=0,
        final_category=ErrorCategory.CONCEPTUAL_ERROR,
        decided_at=None,
        model_name="local",
        model_version="1",
        prompt_version="1",
    )
    q = ReviewQuestionOut(
        id=1,
        label="1(a)",
        prompt_text="Explain",
        max_marks=1,
        points=[point],
        comment="",
        proposed_total=0,
        final_total=0,
        deductions=1,
        marks_deducted=1,
    )
    mark = Mark("cross", 0.6, 0.3, 0.01, question_id=1, point_id=4, evidence_aligned=False)
    anchor = Mark("score", 0.12, 0.28, 0.01, "0/1", question_id=1)
    held: list[dict[str, object]] = []
    draws, skipped = symbols(Surface(paper), q, [mark], anchor, 135, held)
    assert skipped == 1
    assert [m["kind"] for m in draws] == ["score"]
    assert held == [
        {"point": 4, "decision": 40, "criterion": 1, "sign": "cross", "reason": "not_exact"}
    ]
