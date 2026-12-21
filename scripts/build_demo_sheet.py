"""Rebuild the fictional paper and frozen decisions. Run from backend with uv run python."""

import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db.models import ErrorCategory  # noqa: E402
from app.redpen.layout import Mark  # noqa: E402
from app.redpen.plotter import Surface, score  # noqa: E402
from app.schemas.review import ReviewPointOut, ReviewQuestionOut  # noqa: E402
from app.services.f100c1 import symbols  # noqa: E402
from app.sheets.candidate import format_number  # noqa: E402

DEST = ROOT / "frontend/src/demo"
FONTS = ROOT / "backend/app/exports/fonts"
REG = "NotoSans-Regular"
BOLD = "NotoSans-Bold"
HAND = "Caveat-Regular"
INK = "#173d35"
QUESTIONS = [
    (
        "Neutral sodium-23 has atomic number 11.",
        "Give the number of each particle.",
        ["Protons  =  11", "Neutrons  =  11", "Electrons  =  11"],
        [1, 0, 1],
    ),
    (
        "A solution has pH 2.",
        "Classify it. Name an indicator and its colour.",
        ["Acidic", "Blue litmus paper", "It turns red."],
        [1, 1, 1],
    ),
]


def main() -> None:
    sheet = Image.new("RGB", (1260, 1782), "white")
    draw = ImageDraw.Draw(sheet)

    def write(
        x: int, y: int, text: str, size: int = 36, font: str = REG, colour: str = INK
    ) -> None:
        face = ImageFont.truetype(str(FONTS / (font + ".ttf")), size)
        draw.text((x * 6, y * 6), text, font=face, fill=colour, anchor="lm")

    write(13, 16, "MARGIN    /    SCIENCE     •     FORM 3", 28, BOLD)
    write(13, 32, "Chemistry", 68, BOLD)
    code = format_number(25)
    write(13, 46, f"Candidate    {code}          •          6 marks", 32)
    draw.line((78, 342, 1182, 342), INK, 4)
    for i, (prompt, detail, answers, _) in enumerate(QUESTIONS):
        top = 70 + 100 * i
        write(13, top, f"0{i + 1}", 39, BOLD)
        write(39, top, prompt, 37, BOLD)
        write(39, top + 10, detail, 36)
        for j, answer in enumerate(answers):
            y = top + 30 + 20 * j
            write(41, y, answer, 61, HAND, "#273862")
            draw.line((228, (y + 7) * 6, 1182, (y + 7) * 6), "#c4d7d6", 2)
    draw.line((184, 382, 184, 1550), "#e7babb", 2)
    write(13, 279, "PRACTICE PAPER     /     FICTIONAL SAMPLE", 26, BOLD)
    write(176, 279, "1  /  1", 27)
    image = DEST / "sheet.png"
    sheet.save(image)
    surface = Surface(sheet)
    items = []
    for i, (prompt, _, answers, awards) in enumerate(QUESTIONS):
        top = 70 + i * 100
        pts = []
        marks = []
        for j, (answer, n) in enumerate(zip(answers, awards, strict=True)):
            point = i * 3 + j + 1
            category = ErrorCategory.CORRECT if n else ErrorCategory.CONCEPTUAL_ERROR
            pts.append(
                ReviewPointOut(
                    id=point,
                    position=j + 1,
                    description="Sample criterion",
                    alternatives=[],
                    max_marks=1,
                    decision_id=10 + point,
                    proposed_marks=n,
                    evidence=answer,
                    confidence=0.99,
                    error_category=category,
                    deducted=1 - n,
                    final_marks=n,
                    final_category=category,
                    decided_at=None,
                    model_name="fixture",
                    model_version="1",
                    prompt_version="1",
                )
            )
            marks.append(
                Mark(
                    "tick" if n else "cross",
                    0.60,
                    (top + 30 + j * 20) / 297,
                    0.01,
                    question_id=i + 1,
                    point_id=point,
                    evidence_aligned=True,
                )
            )
        total = sum(awards)
        q = ReviewQuestionOut(
            id=i + 1,
            label=f"Q{i + 1}",
            prompt_text=prompt,
            max_marks=3,
            points=pts,
            comment="",
            proposed_total=total,
            final_total=total,
            deductions=3 - total,
            marks_deducted=3 - total,
        )
        anchor = Mark("score", 0.105, (top + 30) / 297, 0.01, f"{total}/3", question_id=i + 1)
        strokes, skipped = symbols(surface, q, marks, anchor, top + 79)
        if skipped:
            raise ValueError("Unexpected omission in sample")
        items.extend(strokes)
    result = f"{sum(sum(a) for _, _, _, a in QUESTIONS)}/6"
    items.append(score(surface, "", result, 175, 28, 50, total=True))
    page = {
        "id": 0,
        "sha": hashlib.sha256(image.read_bytes()).hexdigest(),
        "rotation": 0,
        "items": items,
    }
    plan = {"code": code, "total": result, "omitted": 0, "pages": [page]}
    (DEST / "paths.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
