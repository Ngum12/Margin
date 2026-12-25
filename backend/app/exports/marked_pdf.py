"""Marked scripts. Original images are read only.
Coverless papers show confirmed scores independently of handwriting alignment.
Only the issued answer boxes link a question to a page in the score strip.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen.canvas import Canvas

from app.exports import fonts
from app.exports.labels import labels
from app.exports.notation import pretty
from app.marks import from_half_marks
from app.redpen.draw_pdf import draw_cross, draw_layout, draw_tick
from app.services.results import PointResult, QuestionResult, ScriptResult

PAGE_W, PAGE_H = A4
MARGIN = 10 * mm
HEADER = 10 * mm
COLUMN = 52 * mm
GAP = 4 * mm
FOOTER = 6 * mm
FONT = fonts.REGULAR
BOLD = fonts.BOLD


def _point_sign(point: PointResult) -> str:
    if point.final_half is None:
        return "-"
    if point.final_half >= point.max_half:
        return fonts.TICK
    if point.final_half == 0:
        return fonts.CROSS
    return f"({from_half_marks(point.final_half)}/{from_half_marks(point.max_half)})"


def _marks(question: QuestionResult) -> str:
    final = "-" if question.final_half is None else str(from_half_marks(question.final_half))
    signs = " ".join(_point_sign(p) for p in question.points)
    return f"{final} / {from_half_marks(question.question.max_half_marks)}   {signs}"


def _draw_image(
    canvas: Canvas, path: Path, rotation: int, box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """Draw the page upright, fitted in ``box``; returns where it landed (x, y, width, height)."""
    x, y, width, height = box
    with Image.open(path) as source:
        image = source.convert("RGB")
        if rotation % 360:
            image = image.rotate(-(rotation % 360), expand=True)
        scale = min(width / image.width, height / image.height)
        draw_w, draw_h = image.width * scale, image.height * scale
        left, bottom = x + (width - draw_w) / 2, y + height - draw_h
        canvas.drawImage(ImageReader(image), left, bottom, draw_w, draw_h)
        return left, bottom, draw_w, draw_h


class _Column:
    """Writes lines top-down in the margin column."""

    def __init__(self, canvas: Canvas) -> None:
        self.canvas = canvas
        self.x = PAGE_W - MARGIN - COLUMN
        self.y = PAGE_H - MARGIN - HEADER - 4 * mm

    def line(self, text: str, *, size: float = 10, bold: bool = False, gap: float = 1.4) -> None:
        font = BOLD if bold else FONT
        parts = [
            wrapped
            for paragraph in fonts.printable(text).split("\n")  # keep the writer's line breaks
            for wrapped in (simpleSplit(paragraph, font, size, COLUMN - 2 * mm) or [""])
        ]
        for part in parts:
            if self.y < MARGIN + size:
                return  # column full: the results box on the cover is the complete record
            fonts.draw(self.canvas, self.x + 1 * mm, self.y, part, font, size)
            self.y -= size * gap

    def space(self, amount: float = 3 * mm) -> None:
        self.y -= amount


def _footer(canvas: Canvas, result: ScriptResult, words: dict[str, str]) -> None:
    """On every page (owner, 2026-10-15): who reviewed and confirmed the marks."""
    teacher = result.confirmed_by_name or "-"
    canvas.setFillColorRGB(0.35, 0.35, 0.35)
    text = words["footer"].format(teacher=teacher)
    if result.script.automatic:
        text = words["auto_footer"]
    width = fonts.text_width(text, FONT, 8)
    fonts.draw(canvas, (PAGE_W - width) / 2, MARGIN / 2, text, FONT, 8)
    canvas.setFillColorRGB(0, 0, 0)


def _fit(
    canvas: Canvas, x: float, y: float, text: str, width: float, size: float, font: str = BOLD
) -> None:
    clean = fonts.printable(" ".join(text.split()))
    canvas.saveState()
    canvas.translate(x, y)
    canvas.scale(min(1, width / max(1, fonts.text_width(clean, font, size))), 1)
    fonts.draw(canvas, 0, 0, clean, font, size)
    canvas.restoreState()


def _strip(
    canvas: Canvas,
    result: ScriptResult,
    questions: list[QuestionResult],
    heading: str,
    words: dict[str, str],
) -> float:
    """A separate area above the image. Return the height reserved for it."""
    y = PAGE_H - MARGIN - HEADER
    width = PAGE_W - 2 * MARGIN
    canvas.saveState()
    canvas.setFillColorRGB(0.16, 0.14, 0.20)
    canvas.roundRect(MARGIN, y - 26, width, 26, 4, fill=1, stroke=0)
    canvas.setFillColorRGB(1, 1, 1)
    _fit(canvas, MARGIN + 10, y - 17, "MARGIN   /   " + heading, width - 210, 10)
    total = result.total_half
    if total is not None:
        score = f"{from_half_marks(total)} / {from_half_marks(result.max_half)}"
        if result.max_half:
            score += f"    {100 * total / result.max_half:.1f}".removesuffix(".0") + "%"
        canvas.setFont(BOLD, 12)
        canvas.drawRightString(PAGE_W - MARGIN - 10, y - 17, words["total"] + ": " + score)
    cols = 3
    for index, q in enumerate(questions):
        left = MARGIN + index % cols * width / cols
        bottom = y - 26 - (index // cols + 1) * 22
        canvas.setFillColorRGB(0.945, 0.958, 0.948)
        canvas.rect(left, bottom, width / cols - 1, 21, stroke=0, fill=1)
        canvas.setFillColorRGB(0.12, 0.19, 0.16)
        _fit(canvas, left + 9, bottom + 7, q.question.label, width / cols - 81, 10)
        canvas.setFillColorRGB(0.69, 0.12, 0.09)
        final = q.final_half
        # A question-level sign belongs in the strip. A mark on handwriting still
        # requires a confident evidence location.
        if final == q.question.max_half_marks:
            draw_tick(canvas, left + width / cols - 81, bottom + 10, 11)
        elif final == 0:
            draw_cross(canvas, left + width / cols - 80, bottom + 10, 11)
        label = "-" if final is None else str(from_half_marks(final))
        _fit(
            canvas,
            left + width / cols - 62,
            bottom + 7,
            f"{label} / {from_half_marks(q.question.max_half_marks)}",
            53,
            11,
        )
    canvas.restoreState()
    return 34 + ((len(questions) + cols - 1) // cols) * 22


def draw_script(
    canvas: Canvas, result: ScriptResult, exam_title: str, data_dir: Path, language: str
) -> int:
    words = labels(language)
    code = result.script.student.code
    pages = result.pages
    # The cover carries the summary in a side column; answer pages give the scan the full width.
    cover_box = (
        MARGIN,
        MARGIN + FOOTER,
        PAGE_W - 2 * MARGIN - COLUMN - GAP,
        PAGE_H - 2 * MARGIN - HEADER - FOOTER,
    )
    answer_box = (
        MARGIN,
        MARGIN + FOOTER,
        PAGE_W - 2 * MARGIN,
        PAGE_H - 2 * MARGIN - HEADER - FOOTER,
    )
    coverless = not any(item.page.is_cover for item in pages)
    known = {qid for item in pages for qid in item.question_ids}
    complete = all(q.question.id in known for q in result.questions)
    # When any mapping is missing use one explicitly whole-script summary.
    # Keep long rubrics legible by giving them additional summary sheets.
    overflow: list[QuestionResult] = []
    for number, result_page in enumerate(pages, 1):
        page = result_page.page
        heading = f"{code} · {words['page']} {number}/{len(pages)} · {exam_title}"
        _fit(
            canvas,
            MARGIN,
            PAGE_H - MARGIN - 5 * mm,
            heading,
            PAGE_W - 2 * MARGIN - (230 if result.test_model or result.simulated else 0),
            9,
            FONT,
        )
        if result.test_model or result.simulated:
            canvas.setFillColorRGB(0.75, 0.1, 0.1)
            canvas.setFont(BOLD, 11)
            canvas.drawRightString(
                PAGE_W - MARGIN,
                PAGE_H - MARGIN - 5 * mm,
                fonts.printable(words["test_model" if result.test_model else "simulated"].upper()),
            )
            canvas.setFillColorRGB(0, 0, 0)
        box = cover_box if page.is_cover else answer_box
        layout = result.red_pen.pages.get(page.id) if result.red_pen else None
        # A reliable margin score and total supersede the emergency summary.
        shown = (
            {m.question_id for m in layout.marks if m.kind == "score" and not m.pending}
            if layout and layout.placed
            else set()
        )
        inline = bool(
            complete
            and result_page.question_ids
            and result_page.question_ids <= shown
            and layout
            and (number > 1 or any(m.kind == "total" and not m.pending for m in layout.marks))
        )
        if coverless and not inline:
            here = [q for q in result.questions if q.question.id in result_page.question_ids]
            if not complete:
                here = result.questions if number == 1 else []
            if len(here) > 15:
                overflow.extend(q for q in here if q not in overflow)
                here = []
            title = words["marks_here"] if complete and here else words["results"]
            reserve = _strip(canvas, result, here, title, words)
            box = (*answer_box[:3], answer_box[3] - reserve)
        drawn = _draw_image(canvas, data_dir / page.image_path, page.effective_rotation, box)
        if layout is not None:
            draw_layout(canvas, layout, drawn)
        if page.is_cover:
            column = _Column(canvas)
            canvas.setStrokeColorRGB(0.6, 0.6, 0.6)
            canvas.line(
                column.x - GAP / 2, MARGIN + FOOTER, column.x - GAP / 2, PAGE_H - MARGIN - HEADER
            )
            column.line(words["results"], size=12, bold=True)
            column.line(code, size=11)
            column.space()
            total = result.total_half or 0
            column.line(
                f"{words['total']}: {from_half_marks(total)} / {from_half_marks(result.max_half)}",
                size=14,
                bold=True,
            )
            column.space()
            for question in result.questions:
                column.line(f"{question.question.label}   {_marks(question)}")
            comments = [q for q in result.questions if q.comment]
            if comments:
                column.space()
                column.line(words["comments"], bold=True)
                for question in comments:
                    column.line(f"{question.question.label}: {pretty(question.comment)}", size=9)
        _footer(canvas, result, words)
        canvas.showPage()
    count = len(pages)
    for offset in range(0, len(overflow), 90):
        count += 1
        _fit(
            canvas,
            MARGIN,
            PAGE_H - MARGIN - 5 * mm,
            f"{code} · {exam_title}",
            PAGE_W - 2 * MARGIN,
            9,
        )
        title = (
            words["test_model"]
            if result.test_model
            else words["simulated"]
            if result.simulated
            else words["results"]
        )
        _strip(canvas, result, overflow[offset : offset + 90], title, words)
        _footer(canvas, result, words)
        canvas.showPage()
    return count


def write_marked_pdf(
    out: BinaryIO,
    results: Iterable[ScriptResult],
    exam_title: str,
    data_dir: Path,
    language: str,
    *,
    duplex: bool = False,
) -> int:
    """Write one PDF with every script in ``results``; returns the number of pages."""
    fonts.register()
    canvas = Canvas(out, pagesize=A4, pageCompression=1)
    canvas.setTitle(exam_title)
    canvas.setAuthor("Margin")
    pages = 0
    for result in results:
        count = draw_script(canvas, result, exam_title, data_dir, language)
        pages += count
        if duplex and count % 2:
            # Never put another student's work on the reverse of this student's last page.
            canvas.showPage()
            pages += 1
    canvas.save()
    return pages
