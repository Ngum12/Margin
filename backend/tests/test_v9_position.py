"""Margin v9 pen positioning: quote-consistent phrases and drawn features by ink connectivity.

Synthetic geometry and strings only. No key, network, school data or recorded readings.
The grade is fixed before any of this runs. Placement can only choose a position or refuse.
"""

import hashlib
import math
from typing import Any

import pytest
from PIL import Image, ImageDraw

from app.db.models import ErrorCategory, MarkDecision, PaperBox
from app.redpen.layout import Mark, PageLayout
from app.services import handwriting, pen_position, verification, vision
from app.services import visual_features as vf

# --- Phrases: the readings must name the span they point at --------------------------------

WORDS = [(50, 150), (170, 260), (280, 350), (370, 420), (440, 470), (490, 560), (580, 660)]
#         Water      moves       from        low         to          high        water


def _row() -> list[handwriting.Row]:
    words = tuple(handwriting.Word(x0, 40, x1, 80) for x0, x1 in WORDS)
    return [handwriting.Row(40, 80, words)]


def _at(index: int, dx: int = 0) -> tuple[int, int]:
    x0, x1 = WORDS[index]
    return (x0 + x1) // 2 + dx, 300  # 0..1000 frame of a 1000 x 200 crop


def _locate(reads: list[tuple[int, int]], quoted: list[list[str]] | None, quote: int = 1) -> Any:
    return handwriting.locate(_row(), (1000, 200), reads, quote, quoted=quoted)


def test_span_shorter_than_the_quoted_phrase_is_refused() -> None:
    # Two readings land on "from", one on "low", yet every reading quotes "low to high".
    reads = [_at(2), _at(2, 8), _at(3)]
    quoted = [["low to high"], ["low"], ["low to high water potential,", "low."]]
    found = _locate(reads, quoted, quote=3)
    assert found.rect is None
    assert found.reason == "span_contradicts_quote"
    # v8 accepted it whenever the span was no longer than the first quote.
    legacy = _locate(reads, None, quote=3)
    assert legacy.reason == "agreed_phrase"


def test_each_reading_naming_a_different_adjacent_word_forms_the_phrase() -> None:
    found = _locate([_at(3), _at(4)], [["low"], ["to"]])
    assert found.reason == "agreed_phrase"
    assert found.words == 2
    assert found.rect is not None
    assert found.rect[0] == WORDS[3][0]
    assert found.rect[2] == WORDS[4][1]
    # The same single word quoted twice cannot name two different words.
    same = _locate([_at(3), _at(4)], [["low"], ["low"]])
    assert same.rect is None


def test_a_reading_quoting_the_whole_span_agrees() -> None:
    reads = [_at(5), _at(5, -10), _at(3)]
    quoted = [
        ["high", "Water moves from low to high"],
        ["water moves from low to high,"],
        ["low to high"],
    ]
    found = _locate(reads, quoted)
    assert found.reason == "agreed_phrase"
    assert found.words == 3


def test_one_word_inside_a_quoted_phrase_still_agrees() -> None:
    found = _locate([_at(3), _at(3, 10)], [["low to high"], ["low to high"]], quote=3)
    assert found.reason == "agreed_word"


def test_span_longer_than_any_quote_is_split() -> None:
    found = _locate([_at(1), _at(4)], [["moves"], ["to"]])
    assert found.reason == "reads_split_words"


def test_quotes_are_read_in_english_and_french() -> None:
    assert handwriting.quotes("L1: “goed” is written instead of “went”.") == ["goed", "went"]
    assert handwriting.quotes("L2: «reste le même» contredit l'accélération.") == ["reste le même"]
    assert handwriting.quotes("No unit is written.") == []
    assert handwriting.phrase_words("V = I/R") == 3


def test_word_candidate_keeps_each_readings_quotes() -> None:
    trace: dict[str, Any] = {
        "status": "verified",
        "checks": [
            {"marks": 0, "category": "conceptual_error", "confidence": 0.99},
            {"marks": 0, "category": "omitted", "confidence": 0.99},
            {"marks": 0, "category": "language_expression", "confidence": 0.98},
        ],
    }
    notes = ["L1: “indoors” is wrong.", "Nothing written.", "L1: “stayed” is wrong."]
    verification.word_candidate(trace, [(1, 530, 220), None, (1, 420, 230)], notes)
    assert trace["anchor"]["reads"] == [[530, 220], [420, 230]]
    assert trace["anchor"]["quotes"] == [["indoors"], ["stayed"]]
    # Earlier callers without notes keep the v8 trace shape.
    plain: dict[str, Any] = {"status": "verified", "checks": trace["checks"]}
    verification.word_candidate(plain, [(1, 530, 220), None, (1, 420, 230)])
    assert "quotes" not in plain["anchor"]


# --- Drawn features: millimetres and local ink connectivity --------------------------------

W, H, PX = 1238, 472, 1238 / 168  # a 168 x 64 mm drawing box


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("L", (W, H), 255)
    return image, ImageDraw.Draw(image)


def _p(x: float, y: float) -> tuple[int, int]:
    return round(1000 * x / W), round(1000 * y / H)


def test_readings_along_one_stroke_agree_in_a_tall_box() -> None:
    image, draw = _canvas()
    draw.line((890, 180, 960, 290), fill=30, width=4)  # a slanted switch blade
    draw.line((960, 100, 960, 160), fill=30, width=4)
    reads = [_p(894, 200), _p(893, 185), _p(899, 195)]
    # 15 px is about 2 mm: v8 required 18/1000 of the height, only 1.2 mm here.
    assert not verification.local_agreement(
        tuple(x for x, _ in reads), tuple(y for _, y in reads), correct=False
    )
    found = vf.locate_feature(image, PX, reads, relation=False)
    assert found.reason == "agreed_feature"
    assert found.centre is not None
    cx, cy = found.centre[0] * W / 1000, found.centre[1] * H / 1000
    assert abs(cx - 895) < 6
    assert abs(cy - 193) < 8


def test_two_strokes_close_together_are_not_one_feature() -> None:
    image, draw = _canvas()
    draw.line((600, 100, 600, 300), fill=30, width=3)
    draw.line((615, 100, 615, 300), fill=30, width=3)  # 2 mm away, never joined
    found = vf.locate_feature(image, PX, [_p(600, 200), _p(615, 200)], relation=False)
    assert found.reason == "reads_split_features"


def test_connectivity_is_local_not_the_whole_circuit() -> None:
    image, draw = _canvas()
    draw.rectangle((300, 100, 900, 360), outline=30, width=4)  # one closed loop
    found = vf.locate_feature(image, PX, [_p(300, 200), _p(900, 200)], relation=False)
    assert found.reason == "reads_split_features"


def test_a_reading_on_blank_paper_is_refused() -> None:
    image, draw = _canvas()
    draw.line((600, 100, 600, 300), fill=30, width=3)
    found = vf.locate_feature(image, PX, [_p(600, 200), _p(700, 200)], relation=True)
    assert found.reason == "read_off_ink"


def _labels() -> Image.Image:
    image, draw = _canvas()
    for x in range(400, 500, 14):  # "Clinic"
        draw.line((x, 210, x + 6, 250), fill=30, width=3)
    for x in range(790, 910, 14):  # "School"
        draw.line((x, 210, x + 6, 250), fill=30, width=3)
    return image


def test_relation_majority_on_one_named_feature() -> None:
    reads = [_p(446, 231), _p(450, 232), _p(849, 230)]
    assert vf.locate_feature(_labels(), PX, reads, relation=False).reason == (
        "reads_split_features"
    )
    found = vf.locate_feature(_labels(), PX, reads, relation=True)
    assert found.reason == "relation_feature"
    assert found.centre is not None
    assert found.centre[0] < 400
    # An even split names no feature.
    even = vf.locate_feature(_labels(), PX, [_p(446, 231), _p(849, 230)], relation=True)
    assert even.reason == "reads_split_features"


def test_feature_candidate_only_for_unanimous_explicit_drawn_errors() -> None:
    good = [{"marks": 0, "category": "conceptual_error", "confidence": 0.99}] * 3
    base = {
        "status": "verified",
        "visual_audit": True,
        "relation": "contradicted",
        "risk": "clear",
        "checks": good,
    }
    targets: list[tuple[int, int, int] | None] = [(1, 722, 424), (1, 721, 392), (1, 721, 394)]
    trace: dict[str, Any] = dict(base)
    verification.feature_candidate(trace, targets, relation=True)
    assert trace["anchor"]["feature"] is True
    assert trace["anchor"]["relation_pair"] is True
    assert trace["anchor"]["source"] == "reads"
    weak = [*good[:2], {"marks": 0, "category": "conceptual_error", "confidence": 0.9}]
    for change in (
        {"status": "split"},
        {"risk": "occluded"},
        {"relation": "supported"},
        {"focused": True},
        {"checks": weak},
        {"checks": [{"marks": 0, "category": "omitted", "confidence": 0.99}] * 3},
        {"checks": [{"marks": 1, "category": "correct", "confidence": 0.99}] * 3},
    ):
        other: dict[str, Any] = {**base, **change}
        verification.feature_candidate(other, targets, relation=True)
        assert "anchor" not in other, change
    bad_targets: list[list[tuple[int, int, int] | None]] = [
        [(1, 722, 424), None, None],
        [(1, 722, 424), (2, 721, 392), (1, 721, 394)],
    ]
    for bad in bad_targets:
        other = dict(base)
        verification.feature_candidate(other, bad, relation=False)
        assert "anchor" not in other


# --- Through the shared planner on a synthetic page ----------------------------------------


def _page(kind: str) -> tuple[Image.Image, PaperBox, tuple[complex, complex]]:
    page = Image.new("RGB", (1260, 1782), "white")
    box = PaperBox(question_id=1, kind=kind, x_mm=30, y_mm=90, width_mm=160, height_mm=60)
    return page, box, (6 + 0j, 0j)


def _frame(box: PaperBox, x_mm: float, y_mm: float) -> list[int]:
    return [
        round(1000 * (x_mm - box.x_mm) / box.width_mm),
        round(1000 * (y_mm - box.y_mm) / box.height_mm),
    ]


def _plan(
    page: Image.Image,
    box: PaperBox,
    mapping: tuple[complex, complex],
    anchor: dict[str, Any],
    evidence: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Mark:
    monkeypatch.setattr(pen_position, "_mapping", lambda *_: mapping)
    crop = vision.crop_box(page, mapping, box)
    assert crop
    anchor = {**anchor, "region": 1, "limit": 1600}
    anchor["crop"] = hashlib.sha256(vision._jpeg(crop, 1600)).hexdigest()
    layout = PageLayout(
        placed=True, marks=[Mark("cross", 0.7, 0.4, 0.02, question_id=1, point_id=1)]
    )
    d = MarkDecision(
        confidence=0.99,
        proposed_half_marks=0,
        error_category=ErrorCategory.CONCEPTUAL_ERROR,
        evidence=evidence,
        verification={"status": "verified", "anchor": anchor},
    )
    pen_position.position(page, layout, [box], "token", {(1, 1): d}, 1)
    return layout.marks[0]


def test_planner_places_a_drawn_error_beside_the_agreed_stroke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page, box, mapping = _page("drawing")
    # A blade from (140, 105) mm to (150, 120) mm, drawn on the page at 6 px/mm.
    ImageDraw.Draw(page).line((840, 630, 900, 720), fill=(30, 30, 30), width=4)
    reads = [_frame(box, 142, 108), _frame(box, 141.5, 106), _frame(box, 143, 110)]
    anchor = {"x": reads[0][0], "y": reads[0][1], "reads": reads, "source": "reads"}
    placed = _plan(page, box, mapping, {**anchor, "feature": True}, "switch open", monkeypatch)
    assert placed.placement == "detail"
    assert placed.reason == "agreed_feature"
    cx, cy = placed.x * 210 + pen_position.HALF["cross"], placed.y * 297
    assert math.hypot(cx - 142, cy - 108) <= 9.5
    # A v8 reads-only drawing candidate without the feature flag keeps the margin.
    page, box, mapping = _page("drawing")
    ImageDraw.Draw(page).line((840, 630, 900, 720), fill=(30, 30, 30), width=4)
    legacy = _plan(page, box, mapping, anchor, "switch open", monkeypatch)
    assert legacy.placement == "margin"
    assert legacy.reason == "drawing_needs_feature"


def test_planner_refuses_split_drawn_features(monkeypatch: pytest.MonkeyPatch) -> None:
    page, box, mapping = _page("drawing")
    draw = ImageDraw.Draw(page)
    draw.line((600, 600, 600, 780), fill=(30, 30, 30), width=4)
    draw.line((900, 600, 900, 780), fill=(30, 30, 30), width=4)
    reads = [_frame(box, 100, 115), _frame(box, 150, 115)]
    anchor = {"x": 600, "y": 400, "reads": reads, "source": "reads", "feature": True}
    placed = _plan(page, box, mapping, anchor, "wrong wire", monkeypatch)
    assert placed.placement == "margin"
    assert placed.reason == "reads_split_features"
    assert placed.x * 210 < box.x_mm  # the safe margin, not the student's drawing
