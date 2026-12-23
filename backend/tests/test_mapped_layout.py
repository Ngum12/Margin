"""Public regression tests for printed.mapped_layout: sign placement from registered box
millimetres (pixel = a * mm + b) instead of from printed labels.

Every fixture is a blank DUMMY A4 page generated here. No scan, no key, no network.
"""

import pytest
from PIL import Image, ImageDraw

from app.redpen.layout import Mark, PageLayout, PointMark, QuestionMarks
from app.redpen.printed import MappedAnswer, mapped_layout

PX = 4  # pixels per millimetre of the dummy page
A4 = (210 * PX, 297 * PX)
SIGNS = ("tick", "cross", "partial")


def _question(qid: int, signs: list[str]) -> QuestionMarks:
    earned = sum(s == "tick" for s in signs)
    points = tuple(PointMark(i + 1, s, "", ()) for i, s in enumerate(signs))
    return QuestionMarks(qid, str(qid), f"{earned}/{len(signs)}", points)


def _boxes() -> list[MappedAnswer]:
    return [
        MappedAnswer(_question(1, ["tick", "cross", "tick"]), 27, 62, 92, "working"),
        MappedAnswer(_question(2, ["cross", "cross", "tick"]), 27, 176, 92, "drawing"),
    ]


def _page(size: tuple[int, int] = A4) -> Image.Image:
    return Image.new("RGB", size, "white")


def _mm(mark: Mark) -> tuple[float, float]:
    """Mark centre in page millimetres (A4 frame)."""
    return mark.x * 210, mark.y * 297


def _signs(layout: PageLayout, qid: int) -> list[Mark]:
    return [m for m in layout.marks if m.kind in SIGNS and m.question_id == qid]


def test_every_point_gets_its_own_sign_inside_its_box() -> None:
    layout = mapped_layout(_page(), _boxes(), (PX + 0j, 0j))
    assert layout.placed
    for box in _boxes():
        q = box.question
        signs = _signs(layout, q.question_id)
        assert [(m.point_id, m.kind) for m in signs] == [(p.point_id, p.sign) for p in q.points]
        for mark in signs:
            x, y = _mm(mark)
            assert box.top_mm <= y <= box.top_mm + box.height_mm
            assert box.left_mm <= x <= 210 - box.left_mm
        scores = [m for m in layout.marks if m.kind == "score" and m.question_id == q.question_id]
        assert [m.text for m in scores] == [q.score]


def test_placement_follows_millimetres_not_pixels() -> None:
    four = mapped_layout(_page(), _boxes(), (PX + 0j, 0j))
    six = mapped_layout(_page((210 * 6, 297 * 6)), _boxes(), (6 + 0j, 0j))
    assert [(m.kind, m.point_id) for m in four.marks] == [(m.kind, m.point_id) for m in six.marks]
    for a, b in zip(four.marks, six.marks, strict=True):
        assert _mm(a) == pytest.approx(_mm(b), abs=0.5)


def test_a_shifted_mapping_moves_every_mark_by_the_same_distance() -> None:
    base = mapped_layout(_page(), _boxes(), (PX + 0j, 0j))
    moved = mapped_layout(_page(), _boxes(), (PX + 0j, 40j))  # the page sits 40 px lower
    assert len(base.marks) == len(moved.marks)
    for a, b in zip(base.marks, moved.marks, strict=True):
        assert _mm(b)[0] == pytest.approx(_mm(a)[0], abs=0.5)
        assert _mm(b)[1] - _mm(a)[1] == pytest.approx(40 / PX, abs=0.5)


def test_input_order_does_not_change_the_layout() -> None:
    forward = mapped_layout(_page(), _boxes(), (PX + 0j, 0j))
    backward = mapped_layout(_page(), list(reversed(_boxes())), (PX + 0j, 0j))
    assert forward.marks == backward.marks


def test_a_following_box_caps_the_one_above_it() -> None:
    tall = MappedAnswer(_question(1, ["tick", "tick", "tick"]), 27, 62, 200, "working")
    below = MappedAnswer(_question(2, ["cross"]), 27, 120, 60, "working")
    layout = mapped_layout(_page(), [tall, below], (PX + 0j, 0j))
    assert layout.placed
    assert all(_mm(m)[1] < below.top_mm for m in _signs(layout, 1))
    assert all(_mm(m)[1] >= below.top_mm for m in _signs(layout, 2))


def test_signs_avoid_ink_already_on_the_page() -> None:
    page = _page()
    blot = (36, 63, 58, 72)  # mm: where the first signs would otherwise go
    ImageDraw.Draw(page).rectangle(tuple(v * PX for v in blot), fill="black")
    layout = mapped_layout(page, _boxes()[:1], (PX + 0j, 0j))
    assert layout.placed
    for mark in _signs(layout, 1):
        x, y = _mm(mark)
        assert not (blot[0] <= x <= blot[2] and blot[1] <= y <= blot[3])


def test_a_total_is_added_when_given() -> None:
    layout = mapped_layout(_page(), _boxes(), (PX + 0j, 0j), total="9/12")
    assert [m.text for m in layout.marks if m.kind == "total"] == ["9/12"]


@pytest.mark.parametrize("ratio", [1.12, 1.88])  # just inside the accepted 1.1 to 1.9
def test_pages_inside_the_aspect_bounds_are_placed(ratio: float) -> None:
    page = _page((A4[0], round(A4[0] * ratio)))
    assert mapped_layout(page, _boxes(), (PX + 0j, 0j)).placed


@pytest.mark.parametrize(
    ("case", "size", "mapping", "boxes"),
    [
        ("no boxes", A4, (PX + 0j, 0j), []),
        ("landscape page", (A4[1], A4[0]), (PX + 0j, 0j), None),
        ("too wide (1.08)", (A4[0], round(A4[0] * 1.08)), (PX + 0j, 0j), None),
        ("too tall (1.92)", (A4[0], round(A4[0] * 1.92)), (PX + 0j, 0j), None),
        ("mapping puts boxes above the page", A4, (PX + 0j, -400j), None),
        ("mapping puts boxes below the page", A4, (PX + 0j, 900j), None),
        ("mapping with zero scale", A4, (0j, 0j), None),
        (
            "box too short to hold a sign",
            A4,
            (PX + 0j, 0j),
            [MappedAnswer(_question(1, ["tick"]), 27, 62, 3, "working")],
        ),
    ],
)
def test_invalid_geometry_is_refused_without_marks(
    case: str,
    size: tuple[int, int],
    mapping: tuple[complex, complex],
    boxes: list[MappedAnswer] | None,
) -> None:
    layout = mapped_layout(_page(size), _boxes() if boxes is None else boxes, mapping)
    assert not layout.placed, case
    assert layout.marks == [], case
