"""Virtual F100C1. Absolute paths in mm, pen up between polylines. No hardware I/O."""

import math
import re
from collections.abc import Iterable
from typing import Any

from PIL import Image, ImageChops, ImageDraw

type Point = tuple[float, float]
type Lines = list[list[Point]]
type Item = dict[str, Any]

# v10.2 (D02 R3): the collision guard is the pen's nominal half-width (0.4 mm) plus the
# registration allowance between a plan and the paper (0.5 mm), plus one mask cell rounded up
# (0.1 mm). v10 and v10.1 used 0.76 mm, which let strokes pass within 0.77-0.96 mm of student
# ink. Plans carry no measured pen width, so the nominal value is an assumption.
PEN_HALF_WIDTH_MM = 0.4
REGISTRATION_MM = 0.5
CLEARANCE_MM = 1.0
# Grey below which a pixel is ink. Faint handwriting edges and pencil (grey 92-170) are ink as
# well when they are not part of the printed sheet; see Surface.
DARK_INK = 92
FAINT_INK = 170

# Numeric stroke font from Margin's original F100C1 simulator.
GLYPHS: dict[str, list[list[float] | None]] = {
    "0": [
        [0.55, 0],
        [0.2, 0.1],
        [0, 0.52],
        [0.06, 0.88],
        [0.35, 1],
        [0.76, 0.93],
        [0.99, 0.53],
        [0.99, 0.18],
        [0.8, 0.02],
        [0.55, 0],
    ],
    "1": [[0.12, 0.28], [0.68, 0], [0.57, 1]],
    "2": [
        [0, 0.22],
        [0.26, 0.04],
        [0.68, 0],
        [0.94, 0.11],
        [0.95, 0.33],
        [0.72, 0.5],
        [0, 0.99],
        [1, 0.98],
    ],
    "3": [
        [0.02, 0.09],
        [0.83, 0],
        [0.36, 0.44],
        [0.79, 0.43],
        [0.99, 0.57],
        [0.93, 0.8],
        [0.59, 0.98],
        [0.25, 1],
        [0, 0.9],
    ],
    "4": [[0.56, 0], [0.02, 0.66], [1, 0.6], None, [0.8, 0.22], [0.68, 1]],
    "5": [
        [0.98, 0],
        [0.19, 0.02],
        [0.04, 0.46],
        [0.55, 0.38],
        [0.96, 0.53],
        [0.9, 0.8],
        [0.49, 1],
        [0.05, 0.96],
    ],
    "6": [
        [0.91, 0.02],
        [0.48, 0.08],
        [0.1, 0.42],
        [0, 0.8],
        [0.2, 0.98],
        [0.65, 0.98],
        [0.96, 0.74],
        [0.89, 0.53],
        [0.51, 0.45],
        [0.05, 0.59],
    ],
    "7": [[0, 0.08], [1, 0], [0.24, 1]],
    "8": [
        [0.49, 0.48],
        [0, 0.21],
        [0.3, 0],
        [0.74, 0],
        [1, 0.21],
        [0.49, 0.48],
        [0, 0.8],
        [0.25, 1],
        [0.7, 0.98],
        [1, 0.77],
        [0.49, 0.48],
    ],
    "9": [
        [0.93, 0.38],
        [0.48, 0.55],
        [0.08, 0.44],
        [0, 0.24],
        [0.27, 0.04],
        [0.76, 0],
        [0.97, 0.18],
        [0.91, 0.56],
        [0.65, 0.93],
        [0.22, 1],
    ],
    "/": [[1, -0.04], [0, 1.05]],
}


class PenHoldError(Exception):
    """A safe, translatable reason. A held script has no drawable plan."""


def check(ok: object, code: str = "penCheck") -> None:
    if not ok:
        raise PenHoldError(code)


def shape(kind: str, text: str, x: float, y: float) -> Lines:
    if kind == "tick":
        return [[(x - 2.25, y), (x - 0.85, y + 1.55), (x + 2.35, y - 2.2)]]
    if kind == "cross":
        return [[(x - 1.8, y + d), (x + 1.8, y - d)] for d in (-1.8, 1.8)]
    check(kind in ("score", "total") and re.fullmatch(r"[0-9]{1,3}/[0-9]{1,3}", text))
    big = kind == "total"
    step, h = (3.95, 5.9) if big else (3.25, 4.6)
    paths: Lines = []
    for i, digit in enumerate(text):
        paths.append([])
        for pt in GLYPHS[digit]:
            if pt is None:
                paths.append([])
            else:
                u, v = pt
                paths[-1].append(
                    (
                        x + (i - (len(text) - 1) / 2 + (u - 0.5) * 0.72 + (0.5 - v) * 0.12) * step,
                        y + h * (v - 0.5),
                    )
                )
    if big:
        paths.append(
            [
                (
                    x + (step * len(text) * 0.5 + 2.35) * math.cos(i * math.pi / 40),
                    y + 5.45 * math.sin(i * math.pi / 40),
                )
                for i in range(81)
            ]
        )
    return paths


class Surface:
    def __init__(self, image: Image.Image):
        check(abs(image.height / image.width - 297 / 210) < 0.095, "penLayout")
        gray = image.convert("L").resize((1260, 1782))
        # Same 6 pixels/mm mask as the virtual device. ``ink`` (dark ink and sharp edges) drives
        # the placement heuristics; ``guard`` adds faint ink and is what a stroke may not touch.
        occupied = gray.point(lambda v: 255 if v < DARK_INK else 0)
        for dx, dy in ((6, 0), (-6, 0), (0, 6), (0, -6)):
            delta = ImageChops.subtract(ImageChops.offset(gray, dx, dy), gray)
            occupied = ImageChops.lighter(occupied, delta.point(lambda v: 255 if v > 49 else 0))
        self.ink = occupied
        # v10.2: light handwriting, pencil and antialiased glyph edges are ink too. Printed
        # rules and grids on issued sheets are lighter than FAINT_INK.
        self.guard = ImageChops.lighter(occupied, gray.point(lambda v: 255 if v < FAINT_INK else 0))
        self.used: list[tuple[float, float, float, float]] = []

    def clear(self, paths: Lines) -> bool:
        """True when no ink lies within CLEARANCE_MM of the stroke centrelines (the pen's
        footprint plus registration allowance, drawn round as the pen moves)."""
        xs = [x for line in paths for x, _ in line]
        ys = [y for line in paths for _, y in line]
        m = CLEARANCE_MM
        box = (
            math.floor(6 * (min(xs) - m)) - 1,
            math.floor(6 * (min(ys) - m)) - 1,
            math.ceil(6 * (max(xs) + m)) + 2,
            math.ceil(6 * (max(ys) + m)) + 2,
        )
        crop = self.guard.crop(box)
        if not crop.getbbox():
            return True
        mask = Image.new("L", crop.size, 0)
        draw = ImageDraw.Draw(mask)
        r = 6 * m + 0.5  # whole mask cells, rounded outwards
        for line in paths:
            pts = [(6 * x - box[0], 6 * y - box[1]) for x, y in line]
            if len(pts) > 1:
                draw.line(pts, fill=255, width=math.ceil(2 * r))
            for u, v in pts:
                draw.ellipse([u - r, v - r, u + r, v + r], fill=255)
        return not ImageChops.multiply(crop, mask).getbbox()

    def reserve(self, paths: Lines) -> bool:
        """Claim the strokes if they are clear. They are judged as a plan stores them, so every
        caller (planner probes and the final plan) reaches the same verdict for one stroke."""
        paths = stored(paths)
        xs = [x for line in paths for x, _ in line]
        ys = [y for line in paths for _, y in line]
        m = CLEARANCE_MM
        a, b, c, d = min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m
        if a < 4 or b < 4 or c > 206 or d > 281:
            return False
        if any(a < r and c > left and b < bottom and d > t for left, t, r, bottom in self.used):
            return False
        if not self.clear(paths):
            return False
        self.used.append((a, b, c, d))
        return True

    def place(self, kind: str, label: str, text: str, positions: Iterable[Point]) -> Item | None:
        for x, y in positions:
            # v10.2: check exactly the stored (rounded) strokes, so a stored plan always
            # passes this guard again; rounding afterwards could move a stroke onto ink.
            lines = stored(shape(kind, text, x, y))
            if self.reserve(lines):
                return {
                    "kind": kind,
                    "label": label,
                    "text": text,
                    "lines": [[[a, b] for a, b in line] for line in lines],
                }
        return None


def stored(lines: Lines) -> Lines:
    """Strokes as a plan stores them (0.001 mm)."""
    return [[(round(a, 3), round(b, 3)) for a, b in line] for line in lines]


def offsets(span: int) -> list[int]:
    return [0] + [s for i in range(1, span + 1) for s in (i, -i)]


def score(
    surface: Surface, label: str, text: str, x: float, y: float, end: float, *, total: bool = False
) -> Item:
    check(total or (0 < x <= 45 and 38 <= y < 276), "penLayout")
    item = surface.place(
        "total" if total else "score",
        label,
        text,
        (
            (x + dx, y + dy)
            for dy in [0, 1, -1, 2, -2, 3, -3, 4, 5, 6, 7]
            for dx in offsets(8)
            if (9 if total else y - 3) <= y + dy <= end and (total or x + dx <= 43)
        ),
    )
    if not item:
        raise PenHoldError("penSpace")
    return item


def sign(
    surface: Surface,
    label: str,
    kind: str,
    x: float,
    y: float,
    margin: float,
    top: float,
    end: float,
) -> Item | None:
    item = surface.place(
        kind,
        label,
        "",
        (
            (x + dx, y + dy)
            for dy in (0, -0.6, 0.6, -1.2, 1.2)
            for dx in offsets(4 if kind == "cross" else 15)
            if max(35, top - 3) <= y + dy <= end + 2
        ),
    )
    if item or kind == "cross":
        return item
    # Only earned ticks may move to the same question's clear margin.
    item = surface.place(
        kind,
        label,
        "",
        (
            (margin + dx, yy)
            for yy in [y, *(top + i * 7.5 for i in range(1, 32))]
            if top - 3 <= yy <= end
            for dx in (0, -7, 7, -3, 3, -4, 4)
            if margin + dx <= 43
        ),
    )
    if not item:
        raise PenHoldError("penSpace")
    return item
