"""Local handwriting geometry for pen placement. Never used for grading.

Input is one approved answer crop, exactly as the reader saw it, plus the coordinates
that independent readings reported in that crop's 0..1000 frame. Output is a word or
short phrase rectangle in the same frame, or a reason for refusing one. No rubric,
expected answer, script identity or reference region enters here.
"""

import io
import itertools
import re
import statistics
from dataclasses import dataclass

from PIL import Image

INK = 140  # Handwriting is dark. Printed guides on the issued sheet are light grey.
MAX_PHRASE = 5
MAX_RUN = 3  # A short phrase: at most three written words carry one sign.
PHRASE_MM = 50.0  # Safety cap, e.g. against several words merged into one blob.


@dataclass(frozen=True)
class Word:
    x0: int
    y0: int
    x1: int
    y1: int


@dataclass(frozen=True)
class Row:
    y0: int
    y1: int
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Located:
    """A rectangle in the crop's 0..1000 frame, or None with the reason for refusal."""

    rect: tuple[int, int, int, int] | None
    kind: str  # word, phrase or none
    reason: str
    words: int = 0
    # Every other written word in the crop, so a sign can avoid implicating them.
    others: tuple[tuple[int, int, int, int], ...] = ()


def _runs(values: list[float], minimum: float) -> list[list[int]]:
    out: list[list[int]] = []
    start = None
    for i, v in enumerate([*values, 0.0]):
        if v >= minimum and start is None:
            start = i
        elif v < minimum and start is not None:
            out.append([start, i])
            start = None
    return out


def _profile(mask: Image.Image, horizontal: bool) -> list[float]:
    """Ink pixel counts per row (horizontal) or per column."""
    w, h = mask.size
    if horizontal:
        line = mask.resize((1, h), Image.Resampling.BOX)
        return [v * w / 255 for v in line.tobytes()]
    line = mask.resize((w, 1), Image.Resampling.BOX)
    return [v * h / 255 for v in line.tobytes()]


def _otsu(gaps: list[int]) -> float | None:
    """Split gap widths into letter spacing and word spacing, if both are present."""
    if len(gaps) < 4:
        return None
    best: tuple[float, float] | None = None
    for cut in sorted(set(gaps))[:-1]:
        low = [g for g in gaps if g <= cut]
        high = [g for g in gaps if g > cut]
        score = len(low) * len(high) * (statistics.mean(high) - statistics.mean(low)) ** 2
        if best is None or score > best[0]:
            best = (score, cut + 0.5)
    if best is None:
        return None
    low = [g for g in gaps if g <= best[1]]
    high = [g for g in gaps if g > best[1]]
    if not low or not high or statistics.mean(high) < 2 * max(1.0, statistics.mean(low)):
        return None
    return best[1]


def segment(gray: Image.Image, px_per_mm: float) -> list[Row]:
    """Rows of handwriting and the words inside each, in crop pixels."""
    gray = gray.convert("L")
    w, h = gray.size
    mm = max(1.0, px_per_mm)
    inset = max(3, round(0.5 * mm))  # The printed box outline lies on the crop edge.
    if w <= 4 * inset or h <= 4 * inset:
        return []
    mask = gray.crop((inset, inset, w - inset, h - inset)).point(lambda v: 255 if v < INK else 0)
    width = mask.width
    density = _profile(mask, True)
    bands = _runs(density, 2)
    merged: list[list[int]] = []
    for band in bands:
        # Dots and accents sit just above the letters they belong to.
        if merged and band[0] - merged[-1][1] < 0.6 * mm:
            merged[-1][1] = band[1]
        else:
            merged.append(band)
    lines: list[tuple[int, int, int, int]] = []
    for y0, y1 in merged:
        if y1 - y0 < mm:
            continue
        local = density[y0:y1]
        peak = max(local)
        cores = _runs(local, 0.35 * peak)
        joined: list[list[int]] = []
        for c in cores:
            if joined and c[0] - joined[-1][1] <= 0.4 * mm:
                joined[-1][1] = c[1]
            else:
                joined.append(c)
        joined = [c for c in joined if c[1] - c[0] >= 0.6 * mm] or [[0, y1 - y0]]
        # Touching lines: split at the lowest valley between two dense cores.
        cuts = [0]
        for a, b in itertools.pairwise(joined):
            between = local[a[1] : b[0]]
            if not between:
                continue
            low = min(between)
            if low <= 0.5 * min(max(local[a[0] : a[1]]), max(local[b[0] : b[1]])):
                cuts.append(a[1] + between.index(low))
        cuts.append(y1 - y0)
        for top, bottom in itertools.pairwise(cuts):
            core = [c for c in joined if top <= c[0] < bottom]
            c0 = core[0][0] if core else top
            c1 = core[-1][1] if core else bottom
            lines.append((y0 + top, y0 + bottom, y0 + c0, y0 + c1))
    # Word spacing is learned from this crop's own core zones, clamped in millimetres.
    pieces = []
    gaps: list[int] = []
    for _top, _bottom, c0, c1 in lines:
        runs = _runs(_profile(mask.crop((0, c0, width, c1)), False), 0.5)
        pieces.append(runs)
        gaps.extend(b[0] - a[1] for a, b in itertools.pairwise(runs))
    cut = _otsu(gaps)
    threshold = min(2.5 * mm, max(0.8 * mm, cut if cut is not None else 1.3 * mm))
    rows: list[Row] = []
    for (top, bottom, _c0, _c1), runs in zip(lines, pieces, strict=True):
        spans: list[list[int]] = []
        for lo, hi in runs:
            if spans and lo - spans[-1][1] < threshold:
                spans[-1][1] = hi
            else:
                spans.append([lo, hi])
        words = []
        for lo, hi in spans:
            if hi - lo < 0.5 * mm:
                continue
            box = mask.crop((lo, top, hi, bottom)).getbbox()
            if box:
                words.append(
                    Word(lo + inset, top + box[1] + inset, hi + inset, top + box[3] + inset)
                )
        if words:
            rows.append(Row(min(x.y0 for x in words), max(x.y1 for x in words), tuple(words)))
    return rows


_QUOTE = re.compile(r"[\"“«„]\s*([^\"“”«»„\n]{1,80}?)\s*[\"”»“]")


def phrase_words(text: str) -> int:
    """Written glyph groups in one quoted text. Operators such as "=" count separately."""
    words = [t for t in text.split() if re.search(r"\w", t)]
    operators = [t for t in text.split() if not re.search(r"\w", t)]
    return max(1, min(MAX_PHRASE, len(words) + len(operators)))


def quotes(evidence: str) -> list[str]:
    """Every quoted student text in one reading's evidence, in order (at most six)."""
    return [m.strip() for m in _QUOTE.findall(evidence) if m.strip()][:6]


def quoted_words(evidence: str) -> int:
    """Words in the first quoted student text, the token the deduction is about."""
    match = _QUOTE.search(evidence)
    return phrase_words(match.group(1)) if match else 1


def span_supported(span: int, hit: int, quoted: list[list[str]]) -> bool:
    """v9: a multi-word span must be named by the readings themselves.

    Either one reading quotes a phrase of exactly that many words, or every reading quotes
    a single, different word and together they hit each word of the span. A span shorter
    than the quoted phrase is ambiguous: the readings disagree on where that phrase starts.
    """
    if span == 1:
        return True
    if span in {phrase_words(q) for qs in quoted for q in qs}:
        return True
    if quoted and all(len(qs) == 1 and phrase_words(qs[0]) == 1 for qs in quoted):
        distinct = {qs[0].casefold().strip(".,;:!?'\u2019") for qs in quoted}
        return len(distinct) == span == hit
    return False


def locate(
    rows: list[Row],
    size: tuple[int, int],
    reads: list[tuple[int, int]],
    quote: int,
    *,
    max_phrase_px: float | None = None,
    quoted: list[list[str]] | None = None,
) -> Located:
    """Agree on one written token from independent read coordinates, or refuse.

    ``quoted`` holds the quoted texts of each reading. Without it the span must not exceed
    ``quote`` words, the v8 rule kept for earlier traces.
    """
    w, h = size
    if len(reads) < 2:
        return Located(None, "none", "single_read")
    if not rows:
        return Located(None, "none", "no_handwriting")
    chosen: list[tuple[int, int]] = []
    for rx, ry in reads:
        x, y = rx * w / 1000, ry * h / 1000
        near = [
            (abs((r.y0 + r.y1) / 2 - y), i)
            for i, r in enumerate(rows)
            if r.y0 - 0.25 * (r.y1 - r.y0) <= y <= r.y1 + 0.25 * (r.y1 - r.y0)
        ]
        if not near:
            return Located(None, "none", "read_off_text")
        row = min(near)[1]
        words = rows[row].words
        heights = statistics.median(x.y1 - x.y0 for x in words)
        slack = 0.15 * heights
        inside = [j for j, word in enumerate(words) if word.x0 - slack <= x <= word.x1 + slack]
        if len(inside) != 1:
            return Located(None, "none", "read_between_words" if not inside else "read_overlap")
        chosen.append((row, inside[0]))
    if len({r for r, _ in chosen}) != 1:
        return Located(None, "none", "rows_disagree")
    line = rows[chosen[0][0]]
    first = min(j for _, j in chosen)
    last = max(j for _, j in chosen)
    span = last - first + 1
    if quoted is not None:
        if not span_supported(span, len({j for _, j in chosen}), quoted):
            longest = max([quote, *(phrase_words(q) for qs in quoted for q in qs)])
            return Located(
                None, "none", "reads_split_words" if span > longest else "span_contradicts_quote"
            )
    elif span > quote:
        return Located(None, "none", "reads_split_words")
    if span > MAX_RUN:
        return Located(None, "none", "phrase_too_long")
    part = line.words[first : last + 1]
    if max_phrase_px and part[-1].x1 - part[0].x0 > max_phrase_px:
        return Located(None, "none", "phrase_too_long")

    def frame(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        return (
            round(1000 * x0 / w),
            round(1000 * y0 / h),
            round(1000 * x1 / w),
            round(1000 * y1 / h),
        )

    rect = frame(
        min(x.x0 for x in part),
        min(x.y0 for x in part),
        max(x.x1 for x in part),
        max(x.y1 for x in part),
    )
    others = tuple(frame(x.x0, x.y0, x.x1, x.y1) for r in rows for x in r.words if x not in part)
    kind = "word" if span == 1 else "phrase"
    return Located(rect, kind, "agreed_" + kind, span, others)


def locate_jpeg(
    raw: bytes,
    width_mm: float,
    reads: list[tuple[int, int]],
    quote: int,
    quoted: list[list[str]] | None = None,
) -> Located:
    """Segment the exact crop bytes the readers saw. The scale comes from the issued box."""
    if width_mm <= 0:
        return Located(None, "none", "no_scale")
    with Image.open(io.BytesIO(raw)) as image:
        gray = image.convert("L")
    scale = gray.width / width_mm
    return locate(
        segment(gray, scale),
        gray.size,
        reads,
        quote,
        max_phrase_px=PHRASE_MM * scale,
        quoted=quoted,
    )
