"""Translate corroborated crop observations into collision-checked page positions.

A location is advisory. Only Margin creates strokes. Unsupported locations use
the question margin, never an unrelated part of the student's work.
"""

import hashlib
import itertools
import math
import re
from dataclasses import replace
from typing import Any

from PIL import Image

from app.db.models import ErrorCategory, MarkDecision, PaperBox
from app.redpen.layout import Mark, PageLayout
from app.redpen.plotter import CLEARANCE_MM, Point, Surface, shape
from app.services import handwriting, vision, visual_features
from app.services.box_reading import _mapping

SCALE = 6
# Trial envelope for point signs only. Allow for the collision guard (CLEARANCE_MM).
SIGN_BORDER = 10.0
# v10.2: 1.0 mm round guard with faint ink; line-end crosses; strokes checked as stored.
POSITION_VERSION = 11
ANGLES = (
    0,
    -45,
    45,
    -90,
    90,
    180,
    -135,
    135,
    -22,
    22,
    -68,
    68,
    -112,
    112,
    -158,
    158,
    *range(10, 360, 15),
)
DIRECTIONS = tuple((math.cos(math.radians(a)), math.sin(math.radians(a))) for a in ANGLES)
HALF = {"tick": 2.25, "cross": 1.8}


def _paper(
    image: Image.Image, mapping: tuple[complex, complex], box: PaperBox, x: float, y: float
) -> Point:
    a, b = mapping
    z = b + a * complex(box.x_mm + box.width_mm * x, box.y_mm + box.height_mm * y)
    return 210 * z.real / image.width, 297 * z.imag / image.height


def _inside(
    image: Image.Image, mapping: tuple[complex, complex], box: PaperBox, x: float, y: float
) -> bool:
    a, b = mapping
    for dx in (-3.4, 3.4):
        for dy in (-3.4, 3.4):
            pos = (complex(image.width * (x + dx) / 210, image.height * (y + dy) / 297) - b) / a
            if not (
                box.x_mm < pos.real < box.x_mm + box.width_mm
                and box.y_mm < pos.imag < box.y_mm + box.height_mm
            ):
                return False
    return True


def _anchor(d: MarkDecision, mark: Mark) -> dict[str, Any] | None:
    trace = d.verification or {}
    target = trace.get("anchor")
    if (
        not isinstance(target, dict)
        or trace.get("status") != "verified"
        or trace.get("risk", "clear") != "clear"
        or (
            mark.kind == "cross"
            and d.error_category
            not in (ErrorCategory.CONCEPTUAL_ERROR, ErrorCategory.LANGUAGE_EXPRESSION)
        )
        or d.confidence is None
        or d.confidence < 0.95
        or not d.evidence.strip()
        or d.proposed_half_marks is None
        or (d.final_half_marks is not None and d.final_half_marks != d.proposed_half_marks)
        or (d.final_category is not None and d.final_category != d.error_category)
        or d.error_category in (None, ErrorCategory.OMITTED, ErrorCategory.TRANSCRIPTION_UNCERTAIN)
        or (d.error_category == ErrorCategory.CORRECT) != (mark.kind == "tick")
        or target.get("region") != 1
        or type(target.get("limit")) is not int
        or not 512 <= target["limit"] <= 4000
        or not vision.valid_target([1, target.get("x"), target.get("y")])
    ):
        return None
    return target


def _reads(target: dict[str, Any]) -> list[tuple[int, int]]:
    """Independent read coordinates in the crop frame. Malformed geometry is discarded."""
    value = target.get("reads")
    if not isinstance(value, list) or not 2 <= len(value) <= 3:
        return []
    out = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2 or not vision.valid_target([1, *item]):
            return []
        out.append((item[0], item[1]))
    return out


def _quoted(target: dict[str, Any], evidence: str) -> list[list[str]]:
    """Each reading's quotes, as stored by the v9 trace. Earlier traces use the evidence."""
    value = target.get("quotes")
    if (
        isinstance(value, list)
        and len(value) == len(target.get("reads") or [])
        and all(isinstance(qs, list) and all(isinstance(q, str) for q in qs) for qs in value)
    ):
        return value
    return [handwriting.quotes(evidence)]


def _ink_bridge(surface: Surface, first: Point, last: Point) -> bool:
    """Short text spans must stay on a compact ink run, without a word-sized gap."""
    x0, y0 = first
    x1, y1 = last
    if abs(y1 - y0) > 1.35 or abs(x1 - x0) > 8.3 or (abs(x1 - x0) > 5.5 and abs(y1 - y0) > 0.45):
        return False
    left, right = sorted((round(x0 * SCALE), round(x1 * SCALE)))
    mid = round((y0 + y1) * SCALE / 2)
    strip = surface.ink.crop((left - 3, mid - 8, right + 4, mid + 9))
    columns, rows = strip.getprojection()
    if not any(columns[:7]) or not any(columns[-7:]) or sum(rows) < 4:
        return False
    wide = abs(x1 - x0) > 5.5
    if wide and sum(columns[3:-3]) < 0.94 * len(columns[3:-3]):
        return False
    gap = 0
    for col in columns[3:-3]:
        gap = 0 if col else gap + 1
        if gap >= (2 if wide else 6):
            return False
    return True


def _written_run(surface: Surface, first: Point, last: Point, *, phrase: bool) -> bool:
    """Allow small spaces in a quoted expression. Refuse empty rows or split clusters."""
    left, top = first
    right, bottom = last
    if abs(top - bottom) > 1.55 or abs(left - right) > (25 if phrase else 8.3):
        return False
    x, u = sorted((round(left * SCALE), round(right * SCALE)))
    mid = round((top + bottom) * SCALE / 2)
    cols, rows = surface.ink.crop((x - 6, mid - 10, u + 7, mid + 11)).getprojection()
    if not any(cols[:13]) or not any(cols[-13:]) or sum(rows) < 5:
        return False
    run = "".join("1" if c else "0" for c in cols)
    return (
        "0" * 17 not in run
        and sum(cols) >= 0.40 * len(cols)
        and sum(cols[: len(cols) // 2]) >= 3
        and sum(cols[len(cols) // 2 :]) >= 3
    )


def _span_ok(
    target: dict[str, Any],
    kind: str,
    surface: Surface,
    image: Image.Image,
    mapping: tuple[complex, complex],
    box: PaperBox,
) -> bool:
    phrase = "phrase" in target
    if "ink_span" not in target and not phrase:
        return True
    span = target["phrase" if phrase else "ink_span"]
    if (
        box.kind == "drawing"
        or kind != "cross"
        or not isinstance(span, list)
        or len(span) != 4
        or any(type(v) is not int or v < 0 or v > 1000 for v in span)
    ):
        return False
    x, y, u, v = span
    if not (
        0 <= u - x <= (145 if phrase else 49)
        and 0 <= v - y <= (36 if phrase else 6 if u - x > 32 else 26)
        and x <= target["x"] <= u
        and y <= target["y"] <= v
    ):
        return False
    first = _paper(image, mapping, box, x / 1000, y / 1000)
    last = _paper(image, mapping, box, u / 1000, v / 1000)
    if not phrase and _ink_bridge(surface, first, last):
        return True
    return bool(
        (phrase or target.get("expression")) and _written_run(surface, first, last, phrase=phrase)
    )


def _enclosed(surface: Surface, u: int, v: int) -> bool:
    """Require a compact surrounding rim in every direction, away from the centre dot."""
    px = surface.ink.load()
    if px is None or not (52 <= u < surface.ink.width - 52 and 52 <= v < surface.ink.height - 52):
        return False
    for angle in range(0, 360, 15):
        dx, dy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        if not any(px[round(u + i * dx), round(v + i * dy)] for i in range(19, 49)):
            return False
    return True


def _runs(projection: list[int]) -> list[tuple[int, int]]:
    runs = []
    start = None
    for i, occupied in enumerate([*projection, 0]):
        if occupied and start is None:
            start = i
        if not occupied and start is not None:
            runs.append((start, i))
            start = None
    return runs


def _formula_end(surface: Surface, centre: Point) -> Point | None:
    """Find the right rim of a short last term. Do not jump over a blank word space."""
    x, y = centre
    a, b = round(x * SCALE), round(y * SCALE)
    strip = surface.ink.crop((a - 4, b - 12, a + 87, b + 13))
    runs = _runs(strip.getprojection()[0])
    if (
        not runs
        or runs[0][0] > 5
        or runs[-1][1] > 53
        or len(runs) > 4
        or any(n[0] - p[1] > 11 for p, n in itertools.pairwise(runs))
    ):
        return None
    return ((a - 4 + runs[-1][1]) / SCALE + 2.95, y)


def _line_end(
    surface: Surface,
    image: Image.Image,
    mapping: tuple[complex, complex],
    box: PaperBox,
    kind: str,
    centre: Point,
) -> Point | None:
    """v10.2: after the written run that holds the agreed location, on the same line.

    Used only when no clear space was found around the location itself. The run is the ink
    in a 3 mm band around the location, followed to the right until a blank of at least
    3.5 mm (wider than a word space); it must be line-shaped (at most 6 mm of contiguous ink
    at the location). The sign goes just after it, collision-checked and inside the answer box.
    The page mask is local: no labels or expected locations enter here.
    """
    x, y = centre
    u, v = round(x * SCALE), round(y * SCALE)
    strip = surface.guard.crop((u - 12, v - 9, u + 361, v + 10))
    profile = strip.getprojection()[0]
    if not any(profile[:25]):
        return None  # the location is not on written ink
    last = None
    gap = 0
    for i, inked in enumerate(profile):
        if inked:
            last, gap = i, 0
        elif last is not None:
            gap += 1
            if gap >= 21:
                break
    else:
        return None  # the run does not end within 60 mm
    if last is None:
        return None
    # A line of writing, not a block: the ink holding the location is at most 6 mm tall.
    column = surface.guard.crop((u - 12, v - 48, u - 11 + last, v + 49)).getprojection()[1]
    top = bottom = 48
    while top > 0 and column[top - 1]:
        top -= 1
    while bottom < len(column) - 1 and column[bottom + 1]:
        bottom += 1
    if not column[48] or bottom - top + 1 > 36 or top == 0 or bottom == len(column) - 1:
        return None
    end = (u - 12 + last + 1) / SCALE
    for offset in (0.3, 0.6, 1.0, 1.5, 2.0):
        cx = end + CLEARANCE_MM + HALF[kind] + offset
        if not SIGN_BORDER + 3.2 <= cx <= 210 - SIGN_BORDER - 3.2:
            return None
        for dy in (0.0, -0.5, 0.5, -1.0, 1.0):
            if _inside(image, mapping, box, cx, y + dy) and surface.reserve(
                shape(kind, "", cx, y + dy)
            ):
                return cx, y + dy
    return None


def _equation_left(
    surface: Surface, left: float, top: float, right: float, result: Point, count: int
) -> Point | None:
    """Find one isolated first-line calculation immediately left of an observed wrong result."""
    rx, ry = result
    if not (4 <= ry - top <= 10 and 10 <= rx - left <= 65 and rx + 4 < right):
        return None
    base = round((left + 2) * SCALE)
    y0 = round((top + 2) * SCALE)
    band = surface.ink.crop((base, y0, round((rx + 4) * SCALE), round((ry + 4) * SCALE)))
    runs = _runs(band.getprojection()[0])
    signs = []
    for i, (a, b) in enumerate(runs):
        if not 9 <= b - a <= 29:
            continue
        glyph = band.crop((a, 0, b, band.height))
        rows = _runs(glyph.getprojection()[1])
        if (
            len(rows) == 2
            and 1 <= rows[1][0] - rows[0][1] <= 9
            and all(
                2 <= d - c <= 7
                and sum(glyph.crop((0, c, b - a, d)).getprojection()[0]) >= 0.78 * (b - a)
                for c, d in rows
            )
        ):
            signs.append(i)
    if signs != [count] or len(runs) <= count + 1 or runs[0][0] < 5:
        return None
    eq = runs[count]
    if not (
        2 < rx - (base + eq[1]) / SCALE < 12
        and any(base + a - 4 <= rx * SCALE <= base + b + 4 for a, b in runs[count + 1 :])
    ):
        return None
    lhs = runs[:count]
    if any(b - a < 4 or b - a > 38 for a, b in lhs) or any(
        n[0] - p[1] > 18 for p, n in itertools.pairwise(runs[: count + 2])
    ):
        return None
    mark = lhs[count // 2]
    glyph_box = band.crop((mark[0], 0, mark[1], band.height)).getbbox()
    if not glyph_box:
        return None
    return (base + sum(mark) / 2) / SCALE, (y0 + (glyph_box[1] + glyph_box[3]) / 2) / SCALE


def _method_target(d: MarkDecision, peers: list[MarkDecision]) -> tuple[MarkDecision, int] | None:
    """A failed method with an explicit equation, independently corroborated by its result.
    Missing material alone has no location. This never changes the category or grade.
    """
    trace = d.verification or {}
    checks = trace.get("checks", [])
    if (
        trace.get("status") != "verified"
        or trace.get("visual_audit")
        or trace.get("anchor")
        or d.error_category != ErrorCategory.OMITTED
        or d.proposed_half_marks != 0
        or d.final_half_marks not in (0, None)
        or d.final_category not in (None, d.error_category)
        or (d.confidence or 0) < 0.95
        or len(checks) != 3
        or sorted(c["category"] for c in checks) != ["conceptual_error", "omitted", "omitted"]
        or any(c["marks"] != 0 or c["confidence"] < 0.95 for c in checks)
    ):
        return None
    match = re.match(
        r'^L1[: ]+[^"“]{0,50}["“](\d{1,3})\s*([\u00d7+*/÷\u2212-])'
        r'\s*(\d{1,3})\s*=\s*(\d{1,4})["”][^\n]*\b(?:formula|method|calculation)\b',
        d.evidence,
        re.I,
    )
    if not match:
        return None
    rhs = match[4]
    found = []
    for peer in peers:
        other = peer.verification or {}
        anchor = other.get("anchor")
        if (
            other.get("status") == "verified"
            and other.get("risk", "clear") == "clear"
            and peer.error_category == ErrorCategory.CONCEPTUAL_ERROR
            and peer.proposed_half_marks == 0
            and peer.final_half_marks in (0, None)
            and peer.final_category in (None, peer.error_category)
            and (peer.confidence or 0) >= 0.95
            and anchor
            and anchor.get("region") == 1
            and not other.get("visual_audit")
            and len(other.get("checks", [])) >= 2
            and all(
                c["category"] == "conceptual_error" and c["marks"] == 0 and c["confidence"] >= 0.95
                for c in other["checks"]
            )
            and re.match(r'^L1[: ]+[^"“]{0,60}["“]' + rhs + r'["”]', peer.evidence)
        ):
            found.append(peer)
    if len(found) != 1:
        return None
    return found[0], len(match[1]) + 1 + len(match[3])


def _near(
    surface: Surface,
    image: Image.Image,
    mapping: tuple[complex, complex],
    box: PaperBox,
    kind: str,
    centre: Point,
) -> Point | None:
    x, y = centre
    # Reject a blank target. Printed features can still resemble student ink.
    u, v = round(x * SCALE), round(y * SCALE)
    if surface.ink.crop((u - 10, v - 10, u + 11, v + 11)).histogram()[255] < 5:
        return None
    # Rank nearby gaps before reserving space. Penalise paths past unrelated ink.
    # The scan mask is local to this page. No test labels or expected locations enter here.
    pixels = surface.ink.load()
    if pixels is None:
        return None
    best: tuple[float, float, float] | None = None
    # Dense writing often leaves a narrow pocket above or below the wrong glyph.
    text_cross = kind == "cross" and box.kind != "drawing"
    rim = kind == "cross" and box.kind == "drawing" and _enclosed(surface, u, v)
    for distance in (
        3.35,
        3.6,
        3.8,
        4.1,
        4.4,
        4.7,
        5,
        5.3,
        5.6,
        5.9,
        6.2,
        6.5,
        6.8,
        7.1,
        7.4,
        7.7,
        8,
        8.4,
        8.8,
        9.2,
        9.5,
    ):
        # A label or circuit may need extra clearance. Avoid reaching across text lines.
        if box.kind != "drawing" and distance > (8.0 if text_cross else 7.4):
            break
        if best and distance > best[0]:
            break
        for dx, dy in DIRECTIONS:
            xt, yt = x + distance * dx, y + distance * dy
            if text_cross and distance > 6.5 and abs(dy) < 0.80:
                continue
            if not SIGN_BORDER + 3.2 <= xt <= 210 - SIGN_BORDER - 3.2:
                continue
            if not _inside(image, mapping, box, xt, yt):
                continue
            if not surface.reserve(shape(kind, "", xt, yt)):
                continue
            surface.used.pop()  # Probe only. Commit once after comparing free gaps.
            # A second ink run after a clear gap can belong to another line or label.
            gap = 0
            crossing = False
            for step in range(3, round(distance * SCALE) - 1):
                if pixels[round(u + dx * step), round(v + dy * step)]:
                    if gap >= 6:
                        crossing = True
                        break
                    gap = 0
                else:
                    gap += 1
            if crossing and kind == "cross":
                if not rim or distance > 8.8:
                    continue
                segment = [
                    j
                    for j in range(step, round(distance * SCALE))
                    if pixels[round(u + dx * j), round(v + dy * j)]
                ]
                if not segment or segment[-1] - segment[0] > 7:
                    continue
            # Prefer above/below a written error so a cross does not point at
            # a neighbouring word. In a diagram prefer the nearest vacant side.
            bias = 0.9 * abs(dx) if text_cross else 0.45 * abs(dy)
            cost = distance + (3 if crossing else 0) + bias + (0.18 if dx < 0 else 0)
            if text_cross:
                # Avoid putting a cross halfway to the next handwritten line.
                xx, yy = round(xt * SCALE), round(yt * SCALE)
                if surface.ink.crop((xx - 13, yy - 26, xx + 14, yy + 27)).getbbox():
                    far = round(yt * SCALE) + (22 if dy >= 0 else -22)
                    if surface.ink.crop((xx - 12, far - 6, xx + 13, far + 7)).getbbox():
                        cost += 2.5
            if best is None or cost < best[0]:
                best = (cost, xt, yt)
    if best and surface.reserve(shape(kind, "", best[1], best[2])):
        return best[1], best[2]
    return None


def _rect_gap(rect: tuple[float, float, float, float], x: float, y: float) -> float:
    x0, y0, x1, y1 = rect
    return math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))


def _beside(
    surface: Surface,
    image: Image.Image,
    mapping: tuple[complex, complex],
    box: PaperBox,
    kind: str,
    found: handwriting.Located,
) -> Point | None:
    """v8: rank clear space by its distance to the agreed token, not to a single point.

    A position nearer to any other written word than to the token is refused, so the
    sign never points at neighbouring correct work. Positions stay inside the answer box.
    """
    if found.rect is None:
        return None

    def paper(rect: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
        corners = [
            _paper(image, mapping, box, u / 1000, v / 1000)
            for u in (rect[0], rect[2])
            for v in (rect[1], rect[3])
        ]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        return min(xs), min(ys), max(xs), max(ys)

    token = paper(found.rect)
    others = [paper(r) for r in found.others]
    x0, y0, x1, y1 = token
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    half = HALF[kind] if kind == "cross" else 2.4
    inner = [x for x in (cx, (x0 + cx) / 2, (cx + x1) / 2) if x0 <= x <= x1]
    # Clear pockets inside the token's outline, above short letters or below the line.
    pockets = [x0 + (x1 - x0) * k / 6 for k in range(1, 6)]
    steps = max(0, math.floor((cy - y0 + half) / 0.35))
    candidates = [
        *[(x, y0 - half + i * 0.35, 0.0) for i in range(steps) for x in pockets],
        *[(x, y1 + half - i * 0.35, 0.6) for i in range(steps) for x in pockets],
    ]
    for gap in (0.3, 0.6, 1.0, 1.4, 1.8, 2.3, 2.8, 3.4):
        offset = gap + half
        candidates += [
            *[(x, y0 - offset, 0.0) for x in inner],  # above the token
            *[(x1 + offset, y, 0.3) for y in (cy, cy - 1, cy + 1)],  # after it
            *[(x, y1 + offset, 0.6) for x in inner],  # below it
            *[(x0 - offset, y, 0.9) for y in (cy, cy - 1, cy + 1)],  # before it
        ]
    best: tuple[float, float, float] | None = None
    for x, y, side in candidates:
        if not SIGN_BORDER + 3.2 <= x <= 210 - SIGN_BORDER - 3.2:
            continue
        if not _inside(image, mapping, box, x, y):
            continue
        near = _rect_gap(token, x, y)
        # Unambiguous association: at least 1 mm and twice as close to the token.
        if others and max(near + 1.0, 2 * near) > min(_rect_gap(r, x, y) for r in others):
            continue
        if not surface.reserve(shape(kind, "", x, y)):
            continue
        surface.used.pop()  # Probe only.
        cost = near + side
        if best is None or cost < best[0]:
            best = (cost, x, y)
    if best and surface.reserve(shape(kind, "", best[1], best[2])):
        return best[1], best[2]
    return None


def margin(
    surface: Surface, kind: str, left: float, top: float, bottom: float, score_y: float
) -> Point | None:
    # A separate, ordered key below or above the score. Never infer a wrong word here.
    columns = [x for x in (SIGN_BORDER + 4, SIGN_BORDER + 11, SIGN_BORDER + 18) if x + 3.5 < left]
    for y in (
        score_y + 7,
        score_y + 14,
        score_y - 7,
        score_y - 14,
        *range(math.ceil(top + 3), math.floor(bottom - 2), 3),
    ):
        if top + 2.5 <= y <= bottom - 2.5:
            for x in columns:
                if surface.reserve(shape(kind, "", x, y)):
                    return x, y
    return None


def position(
    image: Image.Image,
    layout: PageLayout,
    boxes: list[PaperBox],
    token: str,
    decisions: dict[tuple[int, int], MarkDecision],
    sid: int,
) -> None:
    """Shared by teacher review, marked PDFs and the virtual machine."""
    if not layout.placed or abs(image.height / image.width - 297 / 210) >= 0.095:
        return
    candidates = {
        pid: d for (script, pid), d in decisions.items() if script == sid and d.verification
    }
    if not candidates:
        return
    mapping = _mapping(image, {token})
    if not mapping or not mapping[0]:
        layout.placed = False
        return
    surface = Surface(image)
    scores = {m.question_id: m for m in layout.marks if m.kind == "score"}
    for m in layout.marks:
        if m.point_id in candidates and m.kind in HALF:
            continue
        x, y = m.x * 210, m.y * 297
        if m.kind == "score":
            surface.used.append((x - 4 * len(m.text) - 3, y - 4, x + 2, y + 4))
        elif m.kind == "comment":
            surface.used.append((x - 1, y - 6, x + m.width * 210 + 1, y + 6))
        elif m.kind != "total":
            surface.used.append((x - 1, y - 5, x + max(8, m.size * 297 * 2), y + 5))
    hashes: dict[tuple[int, int], tuple[str, bytes]] = {}
    for box in boxes:
        qid = box.question_id
        left, top = _paper(image, mapping, box, 0, 0)
        bottom = _paper(image, mapping, box, 0, 1)[1]
        score = scores.get(qid)
        y = score.y * 297 if score else top + 3
        if not (top - 5 <= y <= bottom + 5 and 35 <= top < bottom <= 278 and 12 <= left <= 48):
            layout.placed = False
            return
        for i, m in enumerate(layout.marks):
            if m.question_id != qid or m.point_id not in candidates or m.kind not in HALF:
                continue
            d = candidates[m.point_id]
            target = _anchor(d, m)
            pos = None
            count = 0
            if not target and m.kind == "cross" and box.kind != "drawing":
                method = _method_target(
                    d,
                    [
                        candidates[item.point_id]
                        for item in layout.marks
                        if item.question_id == qid
                        and item.point_id in candidates
                        and item.kind == "cross"
                    ],
                )
                if method:
                    peer, count = method
                    target = _anchor(peer, m)
            reason = "no_location"
            if target:
                key = (qid, target["limit"])
                if key not in hashes:
                    crop = vision.crop_box(image, mapping, box)
                    raw = vision._jpeg(crop, key[1]) if crop else b""
                    hashes[key] = (hashlib.sha256(raw).hexdigest() if raw else "", raw)
                fresh = bool(hashes[key][0]) and hashes[key][0] == target.get("crop")
                reason = "consensus" if fresh else "stale_crop"
                # A reads-only candidate never uses its raw median as a position.
                legacy = target.get("source") != "reads"
                if fresh and legacy and _span_ok(target, m.kind, surface, image, mapping, box):
                    centre = _paper(image, mapping, box, target["x"] / 1000, target["y"] / 1000)
                    if count:
                        method_pos = _equation_left(
                            surface, left, top, _paper(image, mapping, box, 1, 0)[0], centre, count
                        )
                        if method_pos:
                            pos = _near(surface, image, mapping, box, m.kind, method_pos)
                            reason = "method_link"
                    else:
                        pos = _near(surface, image, mapping, box, m.kind, centre)
                        if (
                            not pos
                            and m.kind == "cross"
                            and box.kind != "drawing"
                            and re.search(
                                r'["“][^"”]{1,6}=\s*[^"”]{1,4}[/÷\u00d7*][^"”]{1,3}["”]', d.evidence
                            )
                        ):
                            end = _formula_end(surface, centre)
                            if (
                                end
                                and _inside(image, mapping, box, *end)
                                and surface.reserve(shape("cross", "", *end))
                            ):
                                pos = end
                reads = _reads(target)
                if fresh and not pos and not count and reads and m.kind == "cross":
                    # v8: resolve independent reads to one handwritten token in the
                    # exact crop the readers saw. Refusal keeps the cross in the margin.
                    if box.kind != "drawing":
                        found = handwriting.locate_jpeg(
                            hashes[key][1],
                            box.width_mm,
                            reads,
                            handwriting.quoted_words(d.evidence),
                            _quoted(target, d.evidence),
                        )
                        reason = found.reason
                        if found.rect:
                            pos = _beside(surface, image, mapping, box, m.kind, found)
                    elif target.get("feature") is True:
                        # v9: one inked feature agreed by connectivity in millimetres.
                        feature = visual_features.locate_feature_jpeg(
                            hashes[key][1],
                            box.width_mm,
                            reads,
                            relation=target.get("relation_pair") is True,
                        )
                        reason = feature.reason
                        if feature.centre:
                            centre = _paper(
                                image,
                                mapping,
                                box,
                                feature.centre[0] / 1000,
                                feature.centre[1] / 1000,
                            )
                            pos = _near(surface, image, mapping, box, m.kind, centre)
                    else:
                        reason = "drawing_needs_feature"
                elif fresh and not pos:
                    reason = (
                        "invalid_geometry"
                        if not legacy
                        else "no_clear_space"
                        if _span_ok(target, m.kind, surface, image, mapping, box)
                        else "pixels_disagree"
                    )
                    if reason == "no_clear_space" and m.kind == "cross" and box.kind != "drawing":
                        centre = _paper(image, mapping, box, target["x"] / 1000, target["y"] / 1000)
                        pos = _line_end(surface, image, mapping, box, m.kind, centre)
                        if pos:
                            reason = "line_end"
                if fresh and not pos and reason.startswith(("agreed", "relation")):
                    reason = "no_clear_space"
            aligned = bool(pos)
            if not pos:
                pos = margin(surface, m.kind, left, top, bottom, y)
            if not pos:
                layout.placed = False
                return
            layout.marks[i] = replace(
                m,
                x=(pos[0] - HALF[m.kind]) / 210,
                y=pos[1] / 297,
                size=(4.8 if m.kind == "tick" else 6) / 297,
                evidence_aligned=aligned,
                placement="detail" if aligned else "margin",
                reason=reason,
            )
