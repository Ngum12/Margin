"""v10.1 G-D02-5: the virtual pen's page registration.

Reproduced cause (D02 R1): printed-label registration (redpen.printed.register) refuses a
page when the student's own handwriting near a printed question number contains a digit that
matches that number as well as the printed label does (for example "12" written under
"1"). The refusal is safe but needless: the page's two codes and the issued box geometry
register it reliably. These tests draw that collision on a real issued page (no real scan,
no model, no network) by copying the printed label into the answer lines.
"""

from pathlib import Path

import pytest
import zxingcpp
from fastapi import FastAPI
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from sqlalchemy import select

from app.db.models import AnswerSheet, Exam, PaperBox
from app.papers.layout import _measure
from app.redpen import printed
from app.redpen.layout import PointMark, QuestionMarks
from app.services.red_pen import registered_layout
from app.sheets.tokens import parse_payload
from tests.conftest import World
from tests.factories import ApiUser
from tests.scan_builder import render_pdf_pages
from tests.test_papers import _ready_paper_exam

SIGNS = ("tick", "cross", "partial")


def _issued(
    app: FastAPI, world: World
) -> tuple[Image.Image, list[PaperBox], str, list[printed.PrintedAnswer]]:
    alice = ApiUser(app, "alice")
    exam_id = _ready_paper_exam(alice, world.class_a.id)["id"]
    assert alice.post(f"/api/exams/{exam_id}/paper/issue").status_code == 200
    images = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    with app.state.sessionmaker() as db:
        exam = db.get_one(Exam, exam_id)
        sheets = {
            s.token: s
            for s in db.scalars(select(AnswerSheet).where(AnswerSheet.exam_id == exam_id))
        }
        boxes = list(db.scalars(select(PaperBox).where(PaperBox.exam_id == exam_id)))
        for image in images:
            token = next(
                t
                for c in zxingcpp.read_barcodes(image)
                if (t := parse_payload(c.text).token) is not None and t in sheets
            )
            number = sheets[token].page_number
            on_page = sorted((b for b in boxes if b.page_number == number), key=lambda b: b.y_mm)
            if len(on_page) >= 2:
                break
        else:
            pytest.fail("no issued page with two answer boxes")
        questions = {q.id: q for q in exam.questions}
        show = bool((exam.paper or {}).get("show_marks", True))
        answers: list[printed.PrintedAnswer] = []
        for b in on_page:
            q = questions[b.question_id]
            signs = ("tick", "cross") if q.points[1:] else ("tick",)
            points = tuple(
                PointMark(p.id, s, "", ()) for p, s in zip(q.points, signs, strict=False)
            )
            earned = sum(s == "tick" for s in signs[: len(points)])
            prompt = _measure(q.prompt_text or " ", b.width_mm - (12 if show else 0), 11) + 1
            answers.append(
                printed.PrintedAnswer(
                    QuestionMarks(q.id, q.label, f"{earned}/{len(points)}", points),
                    b.y_mm,
                    b.height_mm,
                    b.kind,
                    prompt,
                    len(points) == len(q.points),
                )
            )
        return image.convert("RGB"), on_page, token, answers


def _contrast(image: Image.Image) -> tuple[Image.Image, float]:
    h = round(printed.WIDTH * image.height / image.width)
    gray = image.convert("L").resize((printed.WIDTH, h))
    return ImageChops.subtract(
        gray.filter(ImageFilter.GaussianBlur(6)), gray
    ), image.width / printed.WIDTH


def _collide(
    image: Image.Image, answer: printed.PrintedAnswer
) -> tuple[float, float, float, float]:
    """Copy the printed label into the answer's first writing line, as a written digit."""
    contrast, k = _contrast(image)
    box = printed._locate(answer, contrast, printed._components(contrast))
    assert box, "the clean issued page must register (control)"
    left, top, right, bottom = (round(v * k) for v in box)
    glyph = image.crop((left - 2, top - 2, right + 2, bottom + 2))
    mm = image.width / 210
    x, y = round(left + 22 * mm), round(top + 16 * mm)  # in the answer lines, x < 41 mm
    image.paste(glyph, (x, y))
    return x / mm, y / mm, (x + glyph.width) / mm, (y + glyph.height) / mm


def test_clean_issued_page_registers_from_printed_labels(app: FastAPI, world: World) -> None:
    image, boxes, token, answers = _issued(app, world)
    assert printed.printed_layout(image, answers, None).placed
    assert registered_layout(image, answers, boxes, token, None).placed


def test_written_digit_matching_the_label_no_longer_refuses_the_page(
    app: FastAPI, world: World
) -> None:
    image, boxes, token, answers = _issued(app, world)
    digit = _collide(image, answers[0])
    # v10 behaviour, reproduced: the printed-label registration refuses this page.
    assert not printed.printed_layout(image, answers, None).placed
    layout = registered_layout(image, answers, boxes, token, None)
    assert layout.placed
    for answer, box in zip(answers, boxes, strict=True):
        q = answer.question
        signs = [m for m in layout.marks if m.kind in SIGNS and m.question_id == q.question_id]
        assert [(m.point_id, m.kind) for m in signs] == [(p.point_id, p.sign) for p in q.points]
        for mark in signs:
            x, y = mark.x * 210, mark.y * 297
            assert box.y_mm - 1 <= y <= box.y_mm + box.height_mm + 1
            # Never on the written digit itself (1 mm clearance around its box).
            assert not (digit[0] - 1 <= x <= digit[2] + 1 and digit[1] - 1 <= y <= digit[3] + 1)
        scores = [
            m.text for m in layout.marks if m.kind == "score" and m.question_id == q.question_id
        ]
        assert scores == [q.score]


def test_no_codes_keeps_the_refusal(app: FastAPI, world: World) -> None:
    image, boxes, token, answers = _issued(app, world)
    _collide(image, answers[0])
    mm = image.width / 210
    ImageDraw.Draw(image).rectangle((170 * mm, 265 * mm, 210 * mm, 297 * mm), fill="white")
    assert not registered_layout(image, answers, boxes, token, None).placed


def test_another_sheets_codes_keep_the_refusal(app: FastAPI, world: World) -> None:
    image, boxes, _token, answers = _issued(app, world)
    _collide(image, answers[0])
    assert not registered_layout(image, answers, boxes, "not-this-sheet", None).placed


def test_pending_total_never_falls_back(app: FastAPI, world: World, tmp_path: Path) -> None:
    image, boxes, token, answers = _issued(app, world)
    _collide(image, answers[0])
    assert not registered_layout(image, answers, boxes, token, "3/6", pending_total=True).placed
