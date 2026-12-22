"""Margin v8: observed versus requested compass positions, location separated from grading.

Synthetic strings and images only. No live key, no network, no school data.
"""

from typing import Any

import pytest
from PIL import Image, ImageDraw

from app.services import diagram, handwriting, verification

SCHOOL = "School west of the river and clinic east."
DEPOT = "Depot north of the railway and market south."
FR = "L'école à l'ouest de la rivière et le dispensaire à l'est."


def test_rule_parsing_english_and_french() -> None:
    assert diagram.pair(SCHOOL) == ("school", "west", "clinic", "east")
    assert diagram.pair(DEPOT) == ("depot", "north", "market", "south")
    assert diagram.pair(FR) == ("école", "west", "dispensaire", "east")
    assert diagram.pair("Le marché au nord de la route et la gare au sud.") == (
        "marché",
        "north",
        "gare",
        "south",
    )
    # Not opposite sides, same label twice, or an unrelated drawing rule: no compass check.
    assert diagram.pair("School west of the river and clinic west.") is None
    assert diagram.pair("School west of the river and school east.") is None
    assert diagram.pair("Draw the western bank.") is None


def test_g2_style_requirement_quote_is_not_an_observation() -> None:
    # The recorded v7 G2 audit: actual positions first, then the requirement restated.
    evidence = (
        "The school is east of the river and the clinic is west; "
        "the required positions are school west and clinic east."
    )
    assert not diagram.conflict(SCHOOL, evidence, "east_west", False)
    # The same prose can never support credit, and a wrong structured field still vetoes.
    assert diagram.conflict(SCHOOL, evidence, "east_west", True)
    assert diagram.conflict(SCHOOL, evidence, "west_east", False)
    assert diagram.conflict(SCHOOL, evidence, "unclear", False)
    assert diagram.conflict(SCHOOL, evidence, None, False)


@pytest.mark.parametrize(
    "evidence",
    [
        "Clinic is west (left) of the river and School is east (right), the reverse of the "
        "required positions.",
        "“Clinic” is west (left) of the river and “School” is east (right), opposite the "
        "required positions.",
        "East of the river is the school and west of the river lies the clinic; the guide "
        "expects school west.",
        "The school is drawn to the east, but it should be west; the clinic sits west.",
        "The school is not west of the river: it is east. Clinic west. Expected school-west.",
    ],
)
def test_reversed_drawing_described_then_requirement(evidence: str) -> None:
    assert not diagram.conflict(SCHOOL, evidence, "east_west", False)


@pytest.mark.parametrize(
    "evidence",
    [
        # Two contradicting descriptions of the same label.
        "The school is east of the river. Later the school is west of the river.",
        # A report that contradicts the structured observation.
        "School is west and clinic is east; the required layout is school west.",
        # Only one side is reported before the requirement: incomplete pair.
        "The school is east; the required positions are school west and clinic east.",
        # A requirement restated with no actual report at all.
        "These positions are reversed from the required school-west, clinic-east arrangement.",
        # Hedged geometry.
        "The school label is unclear, possibly east; the clinic is west.",
    ],
)
def test_genuine_conflicts_still_veto(evidence: str) -> None:
    assert diagram.conflict(SCHOOL, evidence, "east_west", False)


def test_north_south_and_other_landmarks() -> None:
    ok = "The depot is south of the railway and the market is north; it should be depot north."
    assert not diagram.conflict(DEPOT, ok, "south_north", False)
    assert diagram.conflict(DEPOT, ok, "north_south", True)
    assert diagram.conflict(DEPOT, "Depot north. Market north.", "north_south", True)
    assert not diagram.conflict(DEPOT, "Depot north, market south.", "north_south", True)
    # "southeast" must not be read as a side of the depot.
    assert not diagram.conflict(DEPOT, "Depot north, market south.", "north_south", True)


def test_french_evidence() -> None:
    reversed_fr = (
        "L'école est à l'est de la rivière et le dispensaire à l'ouest ; "
        "la disposition attendue est l'école à l'ouest et le dispensaire à l'est."
    )
    assert not diagram.conflict(FR, reversed_fr, "east_west", False)
    assert diagram.conflict(FR, reversed_fr, "east_west", True)
    assert diagram.conflict(
        FR, "L'école n'est pas à l'est. Le dispensaire à l'ouest.", "east_west", False
    )
    assert diagram.conflict(
        FR, "L'école est peu claire ; le dispensaire à l'ouest.", "east_west", False
    )
    correct = "L'école se trouve à l'ouest de la rivière et le dispensaire à l'est."
    assert not diagram.conflict(FR, correct, "west_east", True)
    # The French verb "est" alone is not a direction.
    assert not diagram.conflict(FR, "L'école est bien dessinée.", "west_east", True)


def test_conflict_never_depends_on_paper_identifiers() -> None:
    evidence = "The school is east of the river and the clinic is west; required school west."
    for prefix in ("G2-1 ", "paper G1: ", "Script 14. "):
        assert not diagram.conflict(SCHOOL, prefix + evidence, "east_west", False)


# --- Handwriting geometry (synthetic strokes, independent of the practice artwork) ------------


MM = 7.4  # pixels per millimetre, like a 168 mm answer box scanned at 1240 px


def _word(draw: ImageDraw.ImageDraw, x: int, base: int, letters: int, *, tall: bool = False) -> int:
    """Letters are 9 px wide arches 2 px apart; returns the right edge."""
    for i in range(letters):
        left = x + i * 11
        top = base - (34 if tall and i == 0 else 20)
        draw.line((left, base, left, top), fill=(30, 30, 40), width=3)
        draw.line((left, top, left + 8, top + 3), fill=(30, 30, 40), width=3)
        draw.line((left + 8, top + 3, left + 8, base), fill=(30, 30, 40), width=3)
    return x + letters * 11 - 2


def _sheet(
    rows: list[list[int]], *, spacing: int = 64, start: int = 70
) -> tuple[Image.Image, list[list[tuple[int, int, int, int]]]]:
    image = Image.new("RGB", (1240, 64 + spacing * len(rows) + 40), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, image.width - 1, image.height - 1), outline=(110, 110, 110))
    boxes = []
    for r, letters in enumerate(rows):
        base = start + r * spacing
        x = 60
        line = []
        for n in letters:
            right = _word(draw, x, base, n, tall=True)
            line.append((x - 2, base - 36, right + 2, base + 2))
            x = right + 18  # a word space of about 2.4 mm
        boxes.append(line)
    return image, boxes


def _reads(image: Image.Image, *points: tuple[float, float]) -> list[tuple[int, int]]:
    return [(round(1000 * x / image.width), round(1000 * y / image.height)) for x, y in points]


def _centre(box: tuple[int, int, int, int], dx: float = 0, dy: float = 0) -> tuple[float, float]:
    return (box[0] + box[2]) / 2 + dx, (box[1] + box[3]) / 2 + dy


def _locate(image: Image.Image, reads: list[tuple[int, int]], quote: int) -> handwriting.Located:
    gray = image.convert("L")
    return handwriting.locate(
        handwriting.segment(gray, MM), gray.size, reads, quote, max_phrase_px=50 * MM
    )


def test_rows_and_words_are_segmented() -> None:
    image, boxes = _sheet([[4, 6, 3], [5, 2, 7, 4]])
    rows = handwriting.segment(image.convert("L"), MM)
    assert [len(r.words) for r in rows] == [3, 4]
    for row, expected in zip(rows, boxes, strict=True):
        for word, box in zip(row.words, expected, strict=True):
            assert abs(word.x0 - box[0]) <= 4
            assert abs(word.x1 - box[2]) <= 4


def test_touching_lines_are_split_at_the_valley() -> None:
    image, boxes = _sheet([[4, 6, 3], [5, 2, 7]], spacing=40)
    draw = ImageDraw.Draw(image)
    # A long descender from line one runs into the ascenders of line two.
    x = boxes[0][1][0] + 4
    draw.line((x, 72, x - 6, 112), fill=(30, 30, 40), width=3)
    rows = handwriting.segment(image.convert("L"), MM)
    assert len(rows) == 2


def test_reads_on_one_word_agree_despite_spread() -> None:
    image, boxes = _sheet([[4, 9, 3]])
    word = boxes[0][1]  # a long word: reads 60 px apart still name it
    found = _locate(
        image, _reads(image, (word[0] + 20, word[3] - 10), (word[2] - 20, word[3] - 14)), 1
    )
    assert found.kind == "word"
    assert found.reason == "agreed_word"
    assert found.rect is not None
    x0 = found.rect[0] * image.width / 1000
    assert abs(x0 - word[0]) <= 5
    # The neighbours are reported so the planner can keep clear of them.
    assert len(found.others) == 2


def test_nearby_correct_word_is_never_absorbed() -> None:
    image, boxes = _sheet([[4, 5, 3]])
    wrong, correct = boxes[0][1], boxes[0][2]
    reads = _reads(image, _centre(wrong), _centre(correct))
    assert _locate(image, reads, 1).reason == "reads_split_words"
    # A quote of two words legitimately covers the pair.
    assert _locate(image, reads, 2).kind == "phrase"


def test_repeated_word_split_between_occurrences_is_refused() -> None:
    image, boxes = _sheet([[3, 5, 3]])
    first, second = boxes[0][0], boxes[0][2]
    assert _locate(image, _reads(image, _centre(first), _centre(second)), 1).rect is None


def test_rows_gaps_and_blank_space_are_refused() -> None:
    image, boxes = _sheet([[4, 5], [6, 3]])
    top, bottom = boxes[0][0], boxes[1][0]
    assert _locate(image, _reads(image, _centre(top), _centre(bottom)), 1).reason == "rows_disagree"
    gap = ((boxes[0][0][2] + boxes[0][1][0]) / 2, _centre(boxes[0][0])[1])
    assert _locate(image, _reads(image, gap, _centre(top)), 1).reason == "read_between_words"
    assert _locate(image, _reads(image, (1100, 20), _centre(top)), 1).reason == "read_off_text"
    assert _locate(image, _reads(image, _centre(top)), 1).reason == "single_read"


def test_long_phrases_are_refused() -> None:
    image, boxes = _sheet([[3, 3, 3, 3, 3]])
    line = boxes[0]
    reads = _reads(image, _centre(line[0]), _centre(line[3]))
    assert _locate(image, reads, 4).reason == "phrase_too_long"
    assert _locate(image, _reads(image, _centre(line[0]), _centre(line[2])), 3).kind == "phrase"


def test_skewed_scan_still_agrees() -> None:
    image, boxes = _sheet([[4, 7, 4], [5, 3, 6]])
    turned = image.rotate(1.2, resample=Image.Resampling.BICUBIC, fillcolor="white")
    word = boxes[1][2]
    found = _locate(turned, _reads(turned, _centre(word, -10), _centre(word, 12)), 1)
    assert found.kind == "word"


def test_quoted_token_length() -> None:
    assert handwriting.quoted_words("L1: “goed” is written instead of “went”.") == 1
    assert handwriting.quoted_words('The formula is written "V = I/R".') == 3
    assert handwriting.quoted_words("L2: «reste le même» contredit l'accélération.") == 3
    assert handwriting.quoted_words("No unit is written.") == 1


ZERO = {"marks": 0, "category": "conceptual_error", "confidence": 0.99}


def _candidate(checks: list[dict[str, Any]], targets: list[Any], **extra: Any) -> dict[str, Any]:
    trace: dict[str, Any] = {"status": "verified", "checks": checks, **extra}
    before = [dict(c) for c in checks]
    verification.word_candidate(trace, targets)
    assert trace["checks"] == before  # Location never edits a check or a mark.
    return trace


def test_word_candidate_accepts_differing_explicit_labels() -> None:
    lang = {**ZERO, "category": "language_expression"}
    trace = _candidate([ZERO, lang, ZERO], [(1, 301, 220), (1, 295, 233), (1, 296, 212)])
    assert trace["anchor"]["source"] == "reads"
    assert trace["anchor"]["reads"] == [[301, 220], [295, 233], [296, 212]]
    omit = {**ZERO, "category": "omitted"}
    trace = _candidate([ZERO, omit, ZERO], [(1, 178, 216), None, (1, 226, 212)])
    assert trace["anchor"]["reads"] == [[178, 216], [226, 212]]


@pytest.mark.parametrize(
    ("checks", "targets", "extra"),
    [
        ([ZERO, ZERO], [(1, 100, 200), None], {}),  # one located read
        ([ZERO, {**ZERO, "category": "omitted"}], [(1, 100, 200), (1, 110, 200)], {}),
        ([ZERO, {**ZERO, "confidence": 0.94}], [(1, 100, 200), (1, 101, 200)], {}),
        ([ZERO, {**ZERO, "marks": 1}], [(1, 100, 200), (1, 101, 200)], {}),
        ([ZERO, ZERO], [(1, 100, 200), (1, 101, 200)], {"visual_audit": True}),
        ([ZERO, ZERO], [(1, 100, 200), (1, 101, 200)], {"risk": "occluded"}),
        ([ZERO, ZERO], [(1, 100, 200), (1, 101, 200)], {"focused": True}),
        ([ZERO, ZERO], [(1, 100, 200), (2, 101, 200)], {}),  # another image
        ([ZERO, ZERO], [(1, 100, 200), (1, 700, 200)], {}),  # far apart
        (
            [{**ZERO, "category": "correct"}, ZERO],
            [(1, 100, 200), (1, 101, 200)],
            {},
        ),
    ],
)
def test_word_candidate_refusals(
    checks: list[Any], targets: list[Any], extra: dict[str, Any]
) -> None:
    assert "anchor" not in _candidate(checks, targets, **extra)


def test_unverified_point_never_gets_a_candidate() -> None:
    trace: dict[str, Any] = {"status": "split", "checks": [ZERO, ZERO]}
    verification.word_candidate(trace, [(1, 100, 200), (1, 101, 200)])
    assert "anchor" not in trace
