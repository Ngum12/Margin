"""Locate the printed question numbers of an issued paper, independently of OCR.

We know the typeface, page, labels and boxes from the issued sheet. Find the
labels again on the actual photograph, then look for free space beside the
answer. No student text, identity, decision or source image is changed here.
"""

from cmath import phase
from dataclasses import dataclass, replace
from functools import lru_cache
from math import ceil, degrees, isfinite

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

from app.exports import fonts
from app.redpen.layout import Mark, PageLayout, PointMark, QuestionMarks

WIDTH = 900
LEFT_EDGE = 210
Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class PrintedAnswer:
    question: QuestionMarks
    top_mm: float
    height_mm: float
    kind: str
    prompt_mm: float
    complete: bool = True


@dataclass(frozen=True)
class MappedAnswer:
    """An answer box in registered page millimetres (origin top left)."""

    question: QuestionMarks
    left_mm: float
    top_mm: float
    height_mm: float
    kind: str
    complete: bool = True


def _components(contrast: Image.Image) -> list[Rect]:
    """Small connected ink shapes in the printed label column."""
    h = contrast.height
    buf = bytearray(
        contrast.crop((0, 0, LEFT_EDGE, h)).point(lambda v: 1 if v > 42 else 0).tobytes()
    )
    rects = []
    for i in range(int(h * 0.11) * LEFT_EDGE, int(h * 0.91) * LEFT_EDGE):
        if not buf[i]:
            continue
        buf[i] = 0
        todo = [i]
        top, left = divmod(i, LEFT_EDGE)
        bottom, right = top, left
        for j in todo:
            y, x = divmod(j, LEFT_EDGE)
            left = min(left, x)
            right = max(right, x)
            top = min(top, y)
            bottom = max(bottom, y)
            for r in range(max(0, y - 1), min(y + 2, h)):
                for col in range(max(0, x - 1), min(x + 2, LEFT_EDGE)):
                    k = r * LEFT_EDGE + col
                    if buf[k]:
                        buf[k] = 0
                        todo.append(k)
        if 6 <= bottom - top <= 21 and right - left < 70 and len(todo) > 8:
            rects.append((left, top, right + 1, bottom + 1))
            if len(rects) > 900:
                return []
    return rects


def _norm(im: Image.Image) -> float:
    return float(ImageStat.Stat(im).sum2[0] ** 0.5)


@lru_cache(maxsize=256)
def _template(label: str) -> Image.Image | None:
    font = ImageFont.truetype(str(fonts.FONT_DIR / "NotoSans-Bold.ttf"), 60)
    raw = Image.new("L", (1500, 130))
    ImageDraw.Draw(raw).text((0, 0), label, font=font, fill=255)
    area = raw.getbbox()
    if not area:
        return None
    glyph = raw.crop(area)
    w, h = (max(1, round(v * 16.6 / 60)) for v in glyph.size)
    return glyph.resize((w, h)).filter(ImageFilter.GaussianBlur(0.6))


def _locate(
    item: PrintedAnswer, contrast: Image.Image, rects: list[Rect], *, recover: bool = False
) -> Rect | None:
    target = _template(item.question.label)
    if target is None:
        return None
    w, h = target.size
    expected = contrast.height * (item.top_mm - item.prompt_mm + 2.6) / 297
    window = contrast.height * (0.135 if recover else 0.071)
    candidates = [b for b in rects if abs((b[1] + b[3]) / 2 - expected) < window]
    if len(candidates) > (380 if recover else 180):
        return None
    norm = _norm(target)
    hits: dict[Rect, float] = {}
    for left, t, _, b in candidates:
        if left > 175:
            continue
        row = [r for r in candidates if abs(r[1] + r[3] - t - b) < 10 and r[0] >= left]
        for _, t2, right, b2 in row:
            if not 0.72 * w <= right - left <= w * 1.25 or abs(t2 + b2 - t - b) >= 8:
                continue
            block = [r for r in row if r[2] <= right]
            top = min(r[1] for r in block)
            bottom = max(r[3] for r in block)
            if not 0.65 * h <= bottom - top <= 1.32 * h:
                continue
            box = left, top, right, bottom
            patch = contrast.crop(box).resize((w, h)).filter(ImageFilter.GaussianBlur(0.5))
            # Normalised correlation accommodates faded ink and shadows.
            scale = _norm(patch)
            if not scale or not norm:
                continue
            cost = _norm(ImageChops.difference(target, patch)) ** 2
            hits[box] = (norm**2 + scale**2 - cost) / (2 * norm * scale)
    if not hits:
        return None
    best = max(hits, key=lambda key: hits[key])
    threshold = 0.865 if len(item.question.label) < 3 else 0.835
    if hits[best] < (max(threshold, 0.87) if recover else threshold):
        return None
    if any(abs(r[1] - best[1]) > 18 and v > hits[best] - 0.036 for r, v in hits.items()):
        return None
    return best


def _space(ink: Image.Image, box: Rect) -> bool:
    left, t, r, b = box
    if left < 4 or t < 4 or r > WIDTH - 4 or b > ink.height - 4 or left >= r or t >= b:
        return False
    return ink.crop(box).histogram()[255] <= 3


def _rows(ink: Image.Image, top: int, bottom: int) -> list[Rect]:
    """Ink runs inside the answer area, ignoring rules, paper edges and grid dots."""
    left, right = 136, 797
    rows: list[Rect] = []
    for y in range(top, bottom):
        line = ink.crop((left, y, right, y + 1))
        n = line.histogram()[255]
        if n < 3 or n > 242:
            continue
        bounds = line.getbbox()
        if not bounds:
            continue
        x0, r = left + bounds[0], left + bounds[2]
        if rows and y - rows[-1][3] <= 2:
            a, b, c, _ = rows.pop()
            rows.append((min(x0, a), b, max(c, r), y + 1))
        else:
            rows.append((x0, y, r, y + 1))
    return [v for v in rows if v[3] - v[1] >= 6 and v[2] - v[0] >= 10]


def _signs(
    ink: Image.Image,
    marks: list[Mark],
    item: PrintedAnswer,
    rows: list[Rect],
    top: int,
    bottom: int,
) -> None:
    q = item.question
    if not q.points:
        return
    # Use a group of scheme signs for the whole answer. Only align individual
    # ticks to particular rows when the evidence establishes that correspondence.
    refs = sorted({n for pt in q.points for n in pt.refs})
    # Mixed scores may be anchored only with one distinct, consecutive
    # evidence line per point and exactly as many visible answer rows.
    distinct_rows = (
        len(refs) == len(rows) == len(q.points)
        and len(refs) > 1
        and all(len(pt.refs) == 1 for pt in q.points)
        and refs[-1] - refs[0] == len(refs) - 1
        and item.kind != "drawing"
    )
    by_line = distinct_rows or (
        len(rows) == len(refs) > 1
        and all(pt.refs and pt.sign == "tick" for pt in q.points)
        and item.kind != "drawing"
    )
    groups: dict[int, list[PointMark]] = {}
    for pt in q.points:
        index = refs.index(max(pt.refs)) if by_line else len(rows) - 1
        groups.setdefault(index, []).append(pt)
    for index, points in groups.items():
        if item.kind == "drawing":
            end, mid = 688, top + 38
        elif rows:
            _, start, end, stop = rows[index]
            mid = (start + stop) // 2
        else:
            end, mid = 154, top + 23
        for size in (29, 24, 19):
            widths = [
                ceil(size * (1.1 if pt.sign != "partial" else 1.25 + 0.35 * len(pt.earned)))
                for pt in points
            ]
            span = sum(widths)
            starts = [
                (min(end + 13, WIDTH - span - 14), mid + offset) for offset in (0, -6, 6, -11)
            ]
            if not by_line:
                # Prefer empty space at the answer's end, then the next free line.
                starts.extend(
                    (x, y)
                    for y in [mid, mid + size, mid - size, *range(top + size, bottom, 10)]
                    for x in [max(166, 765 - span), min(770, WIDTH - span - 65), 172, 366, 536]
                )
            position = next(
                (
                    (x, y)
                    for x, y in starts
                    if x >= 145
                    and y >= top + size * 0.4
                    and y < bottom - 7
                    and _space(
                        ink, (x - 4, y - round(0.72 * size), x + span + 3, y + round(0.48 * size))
                    )
                ),
                None,
            )
            if position is None:
                continue
            x, y = position
            for pt, dx in zip(points, widths, strict=True):
                marks.append(
                    Mark(
                        pt.sign,
                        x / WIDTH,
                        y / ink.height,
                        size / ink.height,
                        pt.earned,
                        question_id=q.question_id,
                        point_id=pt.point_id,
                        pending=pt.pending,
                        evidence_aligned=distinct_rows and abs(y - mid) <= 6,
                    )
                )
                x += dx
            break


def _note(ink: Image.Image, marks: list[Mark], q: QuestionMarks, top: int, bottom: int) -> bool:
    if not q.comment:
        return True
    size = 23
    width = ceil(fonts.text_width(q.comment, fonts.HANDWRITING, size)) + 26
    if width > 625:
        size = 19
        width = ceil(fonts.text_width(q.comment, fonts.HANDWRITING, size)) + 26
    if width > 625 or "\n" in q.comment:
        return False
    for y in range(top, bottom - size - 4, 5):
        for x in (156, 200, 278):
            if x + width > 842:
                continue
            if any(m.kind != "score" and abs(m.y * ink.height - (y + 10)) < 36 for m in marks):
                continue
            if _space(ink, (x - 4, y - 3, x + width, y + size + 5)):
                marks.append(
                    Mark(
                        "comment",
                        x / WIDTH,
                        y / ink.height,
                        size / ink.height,
                        q.comment,
                        width=width / WIDTH,
                        question_id=q.question_id,
                    )
                )
                return True
    return False


def _total(ink: Image.Image, marks: list[Mark], total: str, pending: bool) -> None:
    for size in (36, 30, 25):
        length = ceil(fonts.text_width(total, fonts.HANDWRITING, size))
        for x in (WIDTH - length - 48, WIDTH - length - 80, WIDTH - length - 119):
            for y in range(51, int(ink.height * 0.15), 7):
                if _space(ink, (x - 16, y - 26, x + length + 16, y + 26)):
                    marks.append(
                        Mark(
                            "total",
                            x / WIDTH,
                            y / ink.height,
                            size / ink.height,
                            total,
                            pending=pending,
                        )
                    )
                    return


def register(contrast: Image.Image, ordered: list[PrintedAnswer]) -> tuple[list[Rect], list[float]]:
    """Use template spacing first. Recover only a full set of distinct, strong labels.

    Copies can have different answer space heights. A recovered gap cannot establish
    the scale of the prompt, so use page scale and clamp to the next printed label.
    """
    rects = _components(contrast)
    scale = contrast.height / 297
    for recover in (False, True):
        if recover and (
            len(ordered) < 2 or len({i.question.label for i in ordered}) != len(ordered)
        ):
            break
        boxes = [r for item in ordered if (r := _locate(item, contrast, rects, recover=recover))]
        if len(boxes) != len(ordered) or not boxes:
            continue
        scales = []
        for i in range(1, len(boxes)):
            mm = (ordered[i].top_mm - ordered[i].prompt_mm) - (
                ordered[i - 1].top_mm - ordered[i - 1].prompt_mm
            )
            gap = boxes[i][1] - boxes[i - 1][1]
            if mm <= 0 or abs(boxes[i][0] - boxes[i - 1][0]) > 65:
                break
            ratio = gap / mm
            if recover:
                if not 0.58 * scale <= ratio <= 1.48 * scale or gap < 3 * (
                    boxes[i - 1][3] - boxes[i - 1][1]
                ):
                    break
            elif not 0.73 * scale <= ratio <= 1.28 * scale:
                break
            scales.append(scale if recover else ratio)
        else:
            return boxes, scales
    return [], []


def printed_layout(
    image: Image.Image,
    items: list[PrintedAnswer],
    total: str | None,
    *,
    pending_total: bool = False,
) -> PageLayout:
    """Render only a coherent, ordered match. Otherwise fall back to the result summary."""
    if not items or not 1.1 <= image.height / image.width <= 1.9:
        return PageLayout(placed=False)
    h = round(WIDTH * image.height / image.width)
    gray = image.convert("L").resize((WIDTH, h))
    contrast = ImageChops.subtract(gray.filter(ImageFilter.GaussianBlur(6)), gray)
    ordered = sorted(items, key=lambda item: item.top_mm)
    boxes, scales = register(contrast, ordered)
    if not boxes:
        return PageLayout(placed=False)
    spans: list[tuple[int, int, int]] = []
    for i, (item, box) in enumerate(zip(ordered, boxes, strict=True)):
        _, t, r, b = box
        scale = scales[min(i, len(scales) - 1)] if scales else h / 297
        start = round((t + b) / 2 + (item.prompt_mm - 2.6) * scale)
        bottom = min(
            round(start + item.height_mm * scale),
            boxes[i + 1][1] - 14 if i + 1 < len(boxes) else int(0.92 * h),
        )
        spans.append((start, bottom, r))
    return _place(gray, contrast, ordered, spans, total, pending_total)


MAX_TILT_DEGREES = 10.0  # mapped spans assume an upright page; registration allows about 6
PAGE_MM = (210.0, 297.0)


def _finite(*values: float) -> bool:
    return all(isfinite(v) for v in values)


def _usable_mapping(
    image: Image.Image, items: list[MappedAnswer], mapping: tuple[complex, complex]
) -> bool:
    """v10: validate the page, every box and the transform before any arithmetic or rounding.
    A non-finite, degenerate, overflowing, implausibly scaled or strongly rotated mapping, an
    invalid box, or a box whose corner falls off the scan is refused (no ink), never guessed."""
    if not items or image.width < 1 or image.height < 1:
        return False
    if not 1.1 <= image.height / image.width <= 1.9:
        return False
    try:
        a, b = (complex(v) for v in mapping)
    except (TypeError, ValueError):
        return False
    if not _finite(a.real, a.imag, b.real, b.imag):
        return False
    scale = abs(a)  # pixels per millimetre
    if not isfinite(scale) or scale <= 0:
        return False
    if not 0.5 <= scale * PAGE_MM[0] / image.width <= 2.0:
        return False
    if abs(degrees(phase(a))) > MAX_TILT_DEGREES:
        return False
    for item in items:
        values = (item.left_mm, item.top_mm, item.height_mm)
        if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
            return False
        if not _finite(*values) or item.height_mm <= 0:
            return False
        if not (0 <= item.left_mm < PAGE_MM[0] and 0 <= item.top_mm < PAGE_MM[1]):
            return False
        for corner in (
            b + a * complex(item.left_mm, item.top_mm),
            b + a * complex(item.left_mm, item.top_mm + item.height_mm),
        ):
            if not _finite(corner.real, corner.imag):
                return False
        top = b + a * complex(item.left_mm, item.top_mm)
        if not (0 <= top.real < image.width and 0 <= top.imag < image.height):
            return False
    return True


def mapped_layout(
    image: Image.Image,
    items: list[MappedAnswer],
    mapping: tuple[complex, complex],
    total: str | None = None,
) -> PageLayout:
    """v9: the same sign placement, with each answer box taken from the page's two codes
    (pixel = a * mm + b) instead of from the printed labels. For papers whose boxes are
    known in registered millimetres but whose printed prompts are not."""
    if not _usable_mapping(image, items, mapping):
        return PageLayout(placed=False)
    a, b = mapping
    h = round(WIDTH * image.height / image.width)
    k = WIDTH / image.width
    gray = image.convert("L").resize((WIDTH, h))
    contrast = ImageChops.subtract(gray.filter(ImageFilter.GaussianBlur(6)), gray)
    ordered = sorted(items, key=lambda item: item.top_mm)
    spans: list[tuple[int, int, int]] = []
    for i, item in enumerate(ordered):
        top = b + a * complex(item.left_mm, item.top_mm)
        foot = b + a * complex(item.left_mm, item.top_mm + item.height_mm)
        start, bottom = round(top.imag * k), round(foot.imag * k)
        if i + 1 < len(ordered):
            following = b + a * complex(ordered[i + 1].left_mm, ordered[i + 1].top_mm)
            bottom = min(bottom, round(following.imag * k) - 2)
        spans.append((start, min(bottom, int(0.97 * h)), round(top.real * k) - 14))
    printed = [
        PrintedAnswer(item.question, item.top_mm, item.height_mm, item.kind, 2.6, item.complete)
        for item in ordered
    ]
    return _place(gray, contrast, printed, spans, total, False)


def _place(
    gray: Image.Image,
    contrast: Image.Image,
    ordered: list[PrintedAnswer],
    spans: list[tuple[int, int, int]],
    total: str | None,
    pending_total: bool,
) -> PageLayout:
    layout = PageLayout(placed=False)
    h = gray.height
    if any(start < 0 or bottom - start < 16 for start, bottom, _ in spans):
        return layout
    ink = contrast.point(lambda v: 255 if v > 48 else 0)
    strokes = ImageChops.darker(ink, ImageChops.offset(ink, 0, 2))
    # Treat very dark borders and shadows as occupied, even on a uniform background.
    ink = ImageChops.lighter(ink, gray.point(lambda v: 255 if v < 85 else 0))
    note_ink = ImageChops.lighter(strokes, gray.point(lambda v: 255 if v < 85 else 0))
    for item, (start, bottom, r) in zip(ordered, spans, strict=True):
        q = item.question
        rows = _rows(strokes, start, bottom) if item.kind != "drawing" else []
        y = min((rows[0][1] + rows[0][3]) // 2, rows[0][1] + 17) if rows else start + 23
        if q.score and item.complete:
            for size in (30, 26, 22):
                length = ceil(fonts.text_width(q.score, fonts.HANDWRITING, size))
                pos = next(
                    (
                        (x, yy)
                        for yy in [y, start + 24, y + 23, y + 42]
                        if yy <= bottom and yy >= start + 7
                        for x in [r + 6, r + 20, 115, 95, 76]
                        if x <= 157 and _space(ink, (x - length - 5, yy - 16, x + 4, yy + 17))
                    ),
                    None,
                )
                if pos:
                    x, yy = pos
                    layout.marks.append(
                        Mark(
                            "score",
                            x / WIDTH,
                            yy / h,
                            size / h,
                            q.score,
                            question_id=q.question_id,
                            pending=any(pt.pending for pt in q.points),
                        )
                    )
                    break
        before = len(layout.marks)
        _signs(ink, layout.marks, item, rows, start, bottom)
        if len(layout.marks) - before < len(q.points) and all(pt.sign == "tick" for pt in q.points):
            # If any row is crowded, retry all earned ticks as one question group.
            del layout.marks[before:]
            grouped = replace(q, points=tuple(replace(pt, refs=()) for pt in q.points))
            _signs(ink, layout.marks, replace(item, question=grouped), rows, start, bottom)
        if not _note(note_ink, layout.marks, q, rows[-1][3] + 5 if rows else start + 36, bottom):
            layout.unplaced_comments.append(q)
    if total:
        _total(ink, layout.marks, total, pending_total)
    layout.placed = bool(layout.marks)
    return layout
