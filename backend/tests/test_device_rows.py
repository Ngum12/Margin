"""Red pen row placement for a mixed three-mark answer."""

from PIL import Image

from app.redpen.layout import Mark, PointMark, QuestionMarks
from app.redpen.printed import PrintedAnswer, _signs


def test_mixed_three_mark_rows() -> None:
    ink = Image.new("L", (900, 1272), 0)
    rows = [(200, y, 510, y + 22) for y in (210, 275, 340)]

    def layout(refs: list[tuple[int, ...]], kind: str = "working") -> list[Mark]:
        pts = tuple(
            PointMark(i, sign, "", ref)
            for i, (sign, ref) in enumerate(zip(["tick", "cross", "tick"], refs, strict=True))
        )
        q = QuestionMarks(1, "1(a)", "2/3", pts, earned_any=True)
        marks: list[Mark] = []
        _signs(ink, marks, PrintedAnswer(q, 20, 100, kind, 10), rows, 190, 420)
        return marks

    valid: list[tuple[int, ...]] = [(1,), (2,), (3,)]
    marks = layout(valid)
    assert [m.kind for m in marks] == ["tick", "cross", "tick"]
    assert [round(m.y * ink.height) for m in marks] == [221, 286, 351]
    assert all(m.evidence_aligned for m in marks)
    invalid: list[list[tuple[int, ...]]] = [
        [(1,), (), (3,)],
        [(1,), (1,), (3,)],
        [(1,), (3,), (4,)],
    ]
    for refs in invalid:
        assert not any(m.evidence_aligned for m in layout(refs))
    assert not any(m.evidence_aligned for m in layout(valid, "drawing"))
