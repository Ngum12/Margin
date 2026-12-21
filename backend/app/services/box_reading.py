"""Box-by-box reading of question-paper pages (D-077).

The paper's two codes (top left, bottom right) give two known points on the page, enough to map
the recorded answer boxes (millimetres) onto the scan even when it is shifted, scaled or
slightly turned. Each written-answer box is cut out and stacked under a printed banner with its
question label, so the model reads only the student's answers and knows which question each
belongs to. Drawing boxes are left out (the teacher marks drawings). Whenever the codes are not
both found, or the mapping looks wrong, None is returned and the whole page is read instead.
"""

from dataclasses import dataclass
from pathlib import Path

import zxingcpp
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AnswerSheet, Page, PaperBox, Question
from app.exports.fonts import FONT_DIR
from app.papers.layout import FOOT_QR, TOP_QR
from app.sheets.tokens import parse_payload

PAD_MM = 1.5
BANNER_MM = 9.0


def _centre(x: float, top: float, size: float) -> complex:
    return complex(x + size / 2, top + size / 2)


TOP_CENTRE = _centre(*TOP_QR)
FOOT_CENTRE = _centre(*FOOT_QR)


@dataclass(frozen=True)
class Box:
    label: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float


def _mapping(image: Image.Image, tokens: set[str] | None) -> tuple[complex, complex] | None:
    """(a, b) such that pixel = a * mm + b, from the page's two codes; None if not trustworthy.
    ``tokens`` limits the codes accepted (None: any valid Margin code)."""
    centres = []
    for code in zxingcpp.read_barcodes(
        image, formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
    ):
        token = parse_payload(code.text).token
        if token is None or (tokens is not None and token not in tokens):
            continue
        p = code.position
        corners = [p.top_left, p.top_right, p.bottom_left, p.bottom_right]
        centres.append(complex(sum(c.x for c in corners) / 4, sum(c.y for c in corners) / 4))
    top = [c for c in centres if c.imag < image.height / 2]
    foot = [c for c in centres if c.imag >= image.height / 2]
    if len(top) != 1 or len(foot) != 1:
        return None
    a = (foot[0] - top[0]) / (FOOT_CENTRE - TOP_CENTRE)
    b = top[0] - a * TOP_CENTRE
    expected = image.width / 210
    # Same scale as the page within 10 %, and turned by no more than about 6 degrees.
    if not (0.9 * expected <= abs(a) <= 1.1 * expected) or abs(a.imag) > 0.1 * abs(a):
        return None
    return a, b


def compose(upright: Image.Image, boxes: list[Box], tokens: set[str] | None) -> Image.Image | None:
    """The answer boxes cut out of an upright page, each under its question label; None when
    the page cannot be mapped reliably (read the whole page instead)."""
    if not boxes:
        return None
    mapping = _mapping(upright, tokens)
    if mapping is None:
        return None
    a, b = mapping
    crops: list[tuple[str, Image.Image]] = []
    for box in sorted(boxes, key=lambda item: item.y_mm):
        points = [
            a * complex(x, y) + b
            for x in (box.x_mm - PAD_MM, box.x_mm + box.width_mm + PAD_MM)
            for y in (box.y_mm - PAD_MM, box.y_mm + box.height_mm + PAD_MM)
        ]
        left = max(0, round(min(p.real for p in points)))
        right = min(upright.width, round(max(p.real for p in points)))
        top = max(0, round(min(p.imag for p in points)))
        bottom = min(upright.height, round(max(p.imag for p in points)))
        if right - left < 10 or bottom - top < 10:
            return None
        crops.append((box.label, upright.crop((left, top, right, bottom))))
    banner = max(24, round(BANNER_MM * abs(a)))
    width = max(crop.width for _, crop in crops)
    height = sum(crop.height + banner for _, crop in crops)
    result = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(result)
    font = ImageFont.truetype(str(FONT_DIR / "NotoSans-Bold.ttf"), round(banner * 0.55))
    y = 0
    for label, crop in crops:
        draw.rectangle((0, y, width, y + banner - 1), fill=(235, 235, 235))
        draw.text(
            (round(banner * 0.3), y + round(banner * 0.15)), f"Question {label}", "black", font
        )
        y += banner
        result.paste(crop, (0, y))
        y += crop.height
    return result


def exam_boxes(db: Session, exam_id: int, page_number: int) -> list[Box]:
    """The written-answer boxes of one page (drawings are left to the teacher)."""
    rows = list(
        db.scalars(
            select(PaperBox).where(
                PaperBox.exam_id == exam_id,
                PaperBox.page_number == page_number,
                PaperBox.kind != "drawing",
            )
        )
    )
    labels = {
        q.id: q.label
        for q in db.scalars(select(Question).where(Question.id.in_([r.question_id for r in rows])))
    }
    return [
        Box(labels.get(r.question_id, "?"), r.x_mm, r.y_mm, r.width_mm, r.height_mm) for r in rows
    ]


def answer_boxes_image(
    db: Session, page: Page, sheet: AnswerSheet, settings: Settings
) -> Path | None:
    boxes = exam_boxes(db, sheet.exam_id, sheet.page_number)
    if not boxes:
        return None
    tokens = set(
        db.scalars(
            select(AnswerSheet.token).where(
                AnswerSheet.exam_id == sheet.exam_id, AnswerSheet.layout == "master"
            )
        )
    )
    tokens.add(sheet.token)
    with Image.open(settings.data_dir / page.image_path) as source:
        upright = source.convert("RGB").rotate(-page.effective_rotation, expand=True)
    composite = compose(upright, boxes, tokens)
    if composite is None:
        return None
    target = settings.data_dir / "grading-pages" / f"{page.id}-boxes-{page.effective_rotation}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    composite.save(target)
    return target
