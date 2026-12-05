"""Question paper layout and drawing (D-077).

Every printed page carries the same identity frame:

- a QR code top left and a smaller one bottom right (opposite corners, error correction H), so a
  torn, stapled or smudged corner still leaves one readable code; the codes hold only a random
  token (exam and page, or exam, page and student for named papers), never personal data;
- the code as text under the top QR, for typing in when both codes fail;
- the candidate-number boxes (four digits and a check digit) and a name line, or, on a named
  paper, the printed name and number;
- a "do not write here" strip at the foot.

The header band (``HEADER_MM``) holds everything that identifies a student. It is blanked before
any page image is read by a model (``services.answer_sheets.grading_image``).

All positions recorded for answer boxes are millimetres from the top-left corner of the page.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from app.exports import fonts
from app.papers import notation
from app.sheets.candidate import DIGITS
from app.sheets.cover_pdf import _draw_qr
from app.sheets.tokens import payload_for

PAGE_W, PAGE_H = 210.0, 297.0
HEADER_MM = 40.0
FOOTER_MM = 26.0
LEFT, RIGHT = 15.0, 195.0
BODY_TOP = HEADER_MM + 5
BODY_BOTTOM = PAGE_H - FOOTER_MM - 2
LINE_MM = 8.0
TOP_QR = (8.0, 6.0, 26.0)  # x, top, size (mm), quiet zone included
FOOT_QR = (PAGE_W - 8.0 - 20.0, PAGE_H - 4.0 - 20.0, 20.0)
# Candidate number boxes: four digits, a dash, then the check digit.
DIGIT_BOX_X = 118.0
DIGIT_BOX_TOP = 11.0
DIGIT_BOX_W, DIGIT_BOX_H = 9.0, 11.0
CHECK_BOX_X = DIGIT_BOX_X + DIGITS * DIGIT_BOX_W + 5.0
NAME_LINE_Y = 33.0

Draw = Callable[[Canvas], object]


def _y(top_mm: float) -> float:
    """PDF y (points, from the bottom) of a distance from the top of the page."""
    return float((PAGE_H - top_mm) * mm)


@dataclass(frozen=True)
class QuestionLayout:
    id: int
    label: str
    prompt: str
    marks: int
    section: str = ""
    answer_space: str = "lines"
    answer_lines: int = 6
    figure: Path | None = None


@dataclass(frozen=True)
class PaperInfo:
    title: str
    subtitle: str  # class and subject
    heading: str = ""
    instructions: str = ""
    duration_minutes: int | None = None
    exam_date: str = ""
    show_marks: bool = True
    language: str = "en"


@dataclass(frozen=True)
class BoxPlan:
    page_number: int
    question_id: int
    kind: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float


@dataclass
class PaperPlan:
    pages: list[list[Draw]] = field(default_factory=list)
    boxes: list[BoxPlan] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)


@dataclass(frozen=True)
class PageIdentity:
    """What identifies one printed page. ``page_number`` 0 is a continuation sheet."""

    page_number: int
    token: str | None  # None in a preview: no code, a watermark instead
    name: str | None = None  # named papers only
    candidate: str | None = None  # named papers only, formatted ("0147-3")


TEXTS = {
    "en": {
        "candidate": "Candidate number",
        "name": "Name",
        "page": "Page {n} of {total}",
        "continuation": "Continuation sheet: write the question number beside each answer",
        "do_not_write": "Do not write in this strip",
        "duration": "Time allowed: {minutes} minutes",
        "marks": "[{n}]",
        "continued": "{label} (continued)",
        "drawing": "Draw your answer in this box",
        "preview": "PREVIEW · DO NOT COPY",
        "code": "Code",
    },
    "fr": {
        "candidate": "Numéro de candidat",
        "name": "Nom",
        "page": "Page {n} sur {total}",
        "continuation": "Feuille supplémentaire : écrivez le numéro de la question à côté",
        "do_not_write": "N'écrivez pas dans cette bande",
        "duration": "Durée : {minutes} minutes",
        "marks": "[{n}]",
        "continued": "{label} (suite)",
        "drawing": "Dessinez votre réponse dans ce cadre",
        "preview": "APERÇU · NE PAS PHOTOCOPIER",
        "code": "Code",
    },
}


def _text(info: PaperInfo, key: str) -> str:
    return TEXTS.get(info.language, TEXTS["en"])[key]


# --- laying out the body ----------------------------------------------------------------------


class _Flow:
    def __init__(self) -> None:
        self.plan = PaperPlan()
        self.y = BODY_TOP
        self.new_page()

    def new_page(self) -> None:
        self.plan.pages.append([])
        self.y = BODY_TOP

    @property
    def page_number(self) -> int:
        return len(self.plan.pages)

    @property
    def fresh(self) -> bool:
        return self.y <= BODY_TOP + 0.01

    def room(self) -> float:
        return BODY_BOTTOM - self.y

    def add(self, draw: Draw) -> None:
        self.plan.pages[-1].append(draw)


def _typeset(flow: _Flow, text: str, x_mm: float, width_mm: float, size: float) -> float:
    """Draw wrapped text at the cursor; returns its height in mm (the cursor is not moved)."""
    lines = notation.layout(text, size, width_mm * mm)
    top = flow.y

    def draw(canvas: Canvas) -> None:
        canvas.setFillColorRGB(0, 0, 0)
        notation.draw_block(canvas, x_mm * mm, _y(top), lines, size)

    flow.add(draw)
    return float(notation.block_height(lines, size) / mm)


def _measure(text: str, width_mm: float, size: float) -> float:
    return float(notation.block_height(notation.layout(text, size, width_mm * mm), size) / mm)


def _figure_size(path: Path, max_w: float, max_h: float) -> tuple[float, float] | None:
    try:
        with Image.open(path) as image:
            w, h = image.size
    except OSError:
        return None
    scale = min(max_w / max(w, 1), max_h / max(h, 1), 1.0 if w > 600 else 0.5)
    return w * scale, h * scale


def _answer_box(
    flow: _Flow, question: QuestionLayout, kind: str, x: float, height: float, caption: str = ""
) -> None:
    top, width = flow.y, RIGHT - x
    flow.plan.boxes.append(BoxPlan(flow.page_number, question.id, kind, x, top, width, height))

    def draw(canvas: Canvas) -> None:
        canvas.saveState()
        if kind == "lines":
            canvas.setStrokeColorRGB(0.55, 0.55, 0.55)
            canvas.setLineWidth(0.5)
            rows = round(height / LINE_MM)
            for row in range(1, rows + 1):
                y = _y(top + row * LINE_MM)
                canvas.line(x * mm, y, RIGHT * mm, y)
        else:
            if kind == "working":
                canvas.setStrokeColorRGB(0.82, 0.82, 0.82)
                canvas.setLineWidth(0.3)
                step = 5.0
                gx = x + step
                while gx < RIGHT - 0.5:
                    canvas.line(gx * mm, _y(top), gx * mm, _y(top + height))
                    gx += step
                gy = top + step
                while gy < top + height - 0.5:
                    canvas.line(x * mm, _y(gy), RIGHT * mm, _y(gy))
                    gy += step
            canvas.setStrokeColorRGB(0.35, 0.35, 0.35)
            canvas.setLineWidth(0.7)
            canvas.rect(x * mm, _y(top + height), width * mm, height * mm, stroke=1, fill=0)
            if kind == "drawing" and caption:
                canvas.setFillColorRGB(0.45, 0.45, 0.45)
                fonts.draw(canvas, (x + 2) * mm, _y(top + height - 2), caption, fonts.REGULAR, 7)
        canvas.restoreState()

    flow.add(draw)
    flow.y += height


def _text_at(
    x_mm: float, top_mm: float, text: str, font: str, size: float, right: bool = False
) -> Draw:
    def draw(canvas: Canvas) -> None:
        x = x_mm * mm - (fonts.text_width(text, font, size) if right else 0)
        fonts.draw(canvas, x, _y(top_mm) - 11 * 1.05, text, font, size)

    return draw


def _image_at(path: Path, x_mm: float, top_mm: float, width_mm: float, height_mm: float) -> Draw:
    def draw(canvas: Canvas) -> None:
        canvas.drawImage(
            ImageReader(str(path)),
            x_mm * mm,
            _y(top_mm + height_mm),
            width_mm * mm,
            height_mm * mm,
            mask="auto",
        )

    return draw


# Answers up to this height stay on one page with their question; longer ones may split, leaving
# at least MIN_SPLIT_MM on each page.
SHORT_ANSWER_MM = 10 * LINE_MM
MIN_SPLIT_MM = 3 * LINE_MM


def plan_paper(info: PaperInfo, questions: list[QuestionLayout]) -> PaperPlan:
    """Lay out the paper's pages and answer boxes. Deterministic: the same questions always give
    the same pages and boxes."""
    flow = _Flow()
    width = RIGHT - LEFT
    if info.heading:
        flow.y += _typeset(flow, f"**{info.heading}**", LEFT, width, 11)
    flow.y += _typeset(flow, f"**{info.title}**", LEFT, width, 15)
    details = [info.subtitle]
    if info.exam_date:
        details.append(info.exam_date)
    if info.duration_minutes:
        details.append(_text(info, "duration").format(minutes=info.duration_minutes))
    flow.y += _typeset(flow, " · ".join(d for d in details if d), LEFT, width, 10) + 1
    if info.instructions:
        flow.y += _typeset(flow, info.instructions, LEFT, width, 10) + 1
    rule_y = flow.y + 1
    flow.add(lambda c: (c.setLineWidth(0.6), c.line(LEFT * mm, _y(rule_y), RIGHT * mm, _y(rule_y))))
    flow.y += 5

    section = ""
    for question in questions:
        heading = question.section if question.section and question.section != section else ""
        section = question.section or section
        label_w = max(12.0, fonts.text_width(question.label, fonts.BOLD, 11) / mm + 3)
        x = LEFT + label_w
        marks = _text(info, "marks").format(n=question.marks) if info.show_marks else ""
        prompt_w = RIGHT - x - (12 if marks else 0)
        prompt_h = _measure(question.prompt or " ", prompt_w, 11)
        figure = None
        if question.figure is not None and question.figure.is_file():
            figure = _figure_size(question.figure, prompt_w, 90.0)
        figure_h = figure[1] + 3 if figure else 0.0
        answer_h = question.answer_lines * LINE_MM if question.answer_space != "none" else 0.0
        # Keep a question with its whole answer space when it is a drawing or short; a long
        # answer may continue overleaf, but only after at least a few lines.
        kind = question.answer_space
        keep = answer_h if kind == "drawing" or answer_h <= SHORT_ANSWER_MM else MIN_SPLIT_MM
        heading_h = _measure(f"**{heading}**", width, 11.5) + 2 if heading else 0.0
        if heading_h + prompt_h + figure_h + keep + 2 > flow.room() and not flow.fresh:
            flow.new_page()
        started_fresh = flow.fresh
        if heading:  # a section heading always moves with its first question
            flow.y += _typeset(flow, f"**{heading}**", LEFT, width, 11.5) + 2
        top = flow.y
        flow.add(_text_at(LEFT, top, question.label, fonts.BOLD, 11))
        if marks:
            flow.add(_text_at(RIGHT, top, marks, fonts.REGULAR, 10, right=True))
        flow.y += _typeset(flow, question.prompt or " ", x, prompt_w, 11) + 1
        if figure and question.figure is not None:
            flow.add(_image_at(question.figure, x, flow.y, *figure))
            flow.y += figure_h
        remaining = answer_h
        while remaining > 0.01:
            if kind == "drawing":
                height = min(remaining, BODY_BOTTOM - BODY_TOP - 10)
                if height > flow.room() and started_fresh:
                    # Taller than what is left of a page that began with this question:
                    # shrink the box rather than split it from its question.
                    height = max(flow.room() - 1, 4 * LINE_MM)
                if height > flow.room() and not flow.fresh:
                    flow.new_page()
                    flow.y += _typeset(
                        flow, _text(info, "continued").format(label=question.label), x, 150, 9
                    )
                _answer_box(flow, question, kind, x, height, _text(info, "drawing"))
                remaining = 0
                continue
            if flow.room() < MIN_SPLIT_MM:
                flow.new_page()
                flow.y += _typeset(
                    flow, _text(info, "continued").format(label=question.label), x, 150, 9
                )
            rows = min(round(remaining / LINE_MM), int(flow.room() // LINE_MM))
            _answer_box(flow, question, kind, x, rows * LINE_MM)
            remaining -= rows * LINE_MM
        flow.y += 6
    return flow.plan


# --- the identity frame -----------------------------------------------------------------------


def _frame(canvas: Canvas, info: PaperInfo, identity: PageIdentity, total: int) -> None:
    canvas.saveState()
    x, top, size = TOP_QR
    if identity.token:
        payload = payload_for(identity.token)
        _draw_qr(canvas, payload, x * mm, _y(top + size), size * mm)
        fx, ftop, fsize = FOOT_QR
        _draw_qr(canvas, payload, fx * mm, _y(ftop + fsize), fsize * mm)
        canvas.setFillColorRGB(0, 0, 0)
        canvas.setFont("Courier", 6.5)
        canvas.drawString((x + 1.5) * mm, _y(top + size + 2.6), payload)
    else:
        canvas.setStrokeColorRGB(0.6, 0.6, 0.6)
        canvas.setDash(2, 2)
        canvas.rect(x * mm, _y(top + size), size * mm, size * mm)
        canvas.setDash()
    canvas.setFillColorRGB(0, 0, 0)
    tx = x + size + 3
    fonts.draw(canvas, tx * mm, _y(12.5), info.title[:60], fonts.BOLD, 11)
    fonts.draw(canvas, tx * mm, _y(18), info.subtitle[:70], fonts.REGULAR, 8.5)
    page_text = (
        _text(info, "page").format(n=identity.page_number, total=total)
        if identity.page_number
        else _text(info, "continuation")
    )
    if identity.page_number:
        fonts.draw(canvas, tx * mm, _y(23.5), page_text, fonts.BOLD, 9)
    else:
        lines = notation.layout(page_text, 7.5, (DIGIT_BOX_X - tx - 4) * mm)
        notation.draw_block(canvas, tx * mm, _y(20.5), lines, 7.5)

    # Who wrote this page.
    fonts.draw(
        canvas, DIGIT_BOX_X * mm, _y(DIGIT_BOX_TOP - 2), _text(info, "candidate"), fonts.REGULAR, 8
    )
    digits = (identity.candidate or "").replace("-", "")
    canvas.setStrokeColorRGB(0, 0, 0)
    canvas.setLineWidth(0.9)
    for index in range(DIGITS + 1):
        bx = DIGIT_BOX_X + index * DIGIT_BOX_W if index < DIGITS else CHECK_BOX_X
        canvas.rect(bx * mm, _y(DIGIT_BOX_TOP + DIGIT_BOX_H), DIGIT_BOX_W * mm, DIGIT_BOX_H * mm)
        if index < len(digits):
            fonts.draw(
                canvas, (bx + 2.6) * mm, _y(DIGIT_BOX_TOP + 8.2), digits[index], fonts.BOLD, 14
            )
    dash_y = _y(DIGIT_BOX_TOP + DIGIT_BOX_H / 2)
    dash_x = DIGIT_BOX_X + DIGITS * DIGIT_BOX_W
    canvas.line((dash_x + 1.2) * mm, dash_y, (dash_x + 3.8) * mm, dash_y)
    fonts.draw(canvas, DIGIT_BOX_X * mm, _y(NAME_LINE_Y), _text(info, "name"), fonts.REGULAR, 8)
    name_x = DIGIT_BOX_X + 11
    canvas.setLineWidth(0.5)
    canvas.line(name_x * mm, _y(NAME_LINE_Y + 0.6), (PAGE_W - 8) * mm, _y(NAME_LINE_Y + 0.6))
    if identity.name:
        fonts.draw(
            canvas, (name_x + 1) * mm, _y(NAME_LINE_Y - 0.4), identity.name[:40], fonts.BOLD, 11
        )
    canvas.setLineWidth(0.8)
    canvas.line(8 * mm, _y(HEADER_MM), (PAGE_W - 8) * mm, _y(HEADER_MM))

    # The foot: a strip nobody writes in, so the second code stays readable.
    strip_top = PAGE_H - FOOTER_MM + 1
    canvas.setFillColorRGB(0.93, 0.93, 0.93)
    canvas.rect(0, 0, (FOOT_QR[0] - 2) * mm, (PAGE_H - strip_top) * mm, stroke=0, fill=1)
    canvas.setFillColorRGB(0.3, 0.3, 0.3)
    fonts.draw(canvas, 10 * mm, _y(PAGE_H - 9), _text(info, "do_not_write"), fonts.REGULAR, 8)
    if not identity.token:
        canvas.setFillColorRGB(0.75, 0.2, 0.15)
        canvas.translate(PAGE_W / 2 * mm, PAGE_H / 2 * mm)
        canvas.rotate(35)
        text = _text(info, "preview")
        canvas.setFillAlpha(0.18)
        fonts.draw(canvas, -fonts.text_width(text, fonts.BOLD, 40) / 2, 0, text, fonts.BOLD, 40)
    canvas.restoreState()


def _continuation(canvas: Canvas) -> None:
    canvas.saveState()
    canvas.setStrokeColorRGB(0.55, 0.55, 0.55)
    canvas.setLineWidth(0.5)
    y = BODY_TOP + LINE_MM
    while y <= BODY_BOTTOM:
        canvas.line(LEFT * mm, _y(y), RIGHT * mm, _y(y))
        y += LINE_MM
    canvas.setStrokeColorRGB(0.8, 0.3, 0.25)
    canvas.line((LEFT + 14) * mm, _y(BODY_TOP), (LEFT + 14) * mm, _y(BODY_BOTTOM))
    canvas.restoreState()


def render(plan: PaperPlan, info: PaperInfo, pages: list[PageIdentity]) -> bytes:
    """Draw the given pages (in order) to one PDF. Pages without a printed name and candidate
    number leave the boxes empty for the student to fill in."""
    fonts.register()
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4, pageCompression=1)
    canvas.setTitle(info.title)
    canvas.setCreator("Margin")
    for identity in pages:
        _frame(canvas, info, identity, plan.page_count)
        if identity.page_number:
            for draw in plan.pages[identity.page_number - 1]:
                draw(canvas)
        else:
            _continuation(canvas)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()
