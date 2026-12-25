"""v10.2 (D02 R3): a stored pen plan passes the product's own guard again. The planner checks the
strokes exactly as stored (rounded to 0.001 mm), so a re-check on the same scan can never find ink
within the clearance that the planner did not see."""

import math
from itertools import pairwise

from PIL import Image, ImageDraw

from app.redpen import plotter
from app.redpen.plotter import CLEARANCE_MM, Surface


def _page() -> Image.Image:
    image = Image.new("L", (1260, 1782), 255)
    draw = ImageDraw.Draw(image)
    # Handwriting-like strokes: dark, faint and antialiased-looking edges.
    for i in range(8):
        y = 600 + 44 * i
        draw.line([(500, y), (760, y + 7)], fill=40 if i % 3 else 150, width=3)
        draw.arc([(780, y - 9), (800, y + 9)], 0, 300, fill=120, width=2)
    return image


def _placements() -> list[list[list[list[float]]]]:
    surface = Surface(_page())
    out: list[list[list[list[float]]]] = []
    # Dense enough that checking unrounded strokes and storing them rounded (v10.2 before
    # this fix) leaves a stored plan its own guard refuses (1 of 1372 placements here).
    for i in range(3600):
        surface.used.clear()  # one item at a time: only the scan can refuse it
        x = 76 + (i % 240) * 0.2897
        y = 96 + (i // 240) * 0.9113
        item = surface.place("cross" if i % 2 else "tick", "1", "", [(x, y)])
        if item:
            out.append(item["lines"])
    return out


def test_every_stored_stroke_passes_the_guard_again() -> None:
    placed = _placements()
    assert len(placed) > 1000  # the grid reaches clear space as well as the writing
    check = Surface(_page())
    for lines in placed:
        assert check.clear([[(a, b) for a, b in line] for line in lines])


def test_stored_strokes_keep_the_full_clearance_from_ink() -> None:
    guard = Surface(_page()).guard
    for lines in _placements():
        xs = [x for line in lines for x, _ in line]
        ys = [y for line in lines for _, y in line]
        ink = [
            ((u + 0.5) / 6, (v + 0.5) / 6)
            for v in range(math.floor(6 * min(ys)) - 12, math.ceil(6 * max(ys)) + 13)
            for u in range(math.floor(6 * min(xs)) - 12, math.ceil(6 * max(xs)) + 13)
            if guard.getpixel((u, v))
        ]
        samples = [
            (a[0] + (b[0] - a[0]) * t / 20, a[1] + (b[1] - a[1]) * t / 20)
            for line in lines
            for a, b in pairwise(line)
            for t in range(21)
        ]
        assert all(math.dist(p, q) >= CLEARANCE_MM for p in samples for q in ink)


def test_stored_rounds_to_a_thousandth_of_a_millimetre() -> None:
    assert plotter.stored([[(1.00049, 2.0006)]]) == [[(1.0, 2.001)]]
