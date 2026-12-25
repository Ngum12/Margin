"""Red pen layouts for a script (owner, 2026-10-15): the data the marked PDF and the review screen
draw on each answer page. Rendering makes no model calls.

For each point the teacher's decision is used; where there is none yet, the AI's proposal is
shown as "pending" (the screen draws it lighter; the PDF only ever prints confirmed scripts).
Evidence comes from verified answer-crop coordinates or the marked transcript. Text edits
limit transcript placement to evidence that can still be located.
"""

import re
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AnswerSheet,
    Exam,
    MarkDecision,
    Page,
    PageState,
    PaperBox,
    Question,
    QuestionComment,
    Script,
    Transcription,
)
from app.exports.labels import labels
from app.exports.notation import pretty
from app.marks import from_half_marks
from app.papers.layout import _measure
from app.redpen.align import align
from app.redpen.ink import Band, detect_lines
from app.redpen.layout import (
    CROSS,
    PARTIAL,
    TICK,
    PageLayout,
    PointMark,
    QuestionMarks,
    layout_page,
    question_starts,
)
from app.redpen.printed import MappedAnswer, PrintedAnswer, mapped_layout, printed_layout
from app.services import pen_position, transcripts, vision
from app.services.box_reading import _mapping
from app.services.decisions import current_decisions, exam_questions
from app.services.results import QuestionResult
from app.services.scoring import score_question


@dataclass(frozen=True)
class ScriptRedPen:
    pages: dict[int, PageLayout]  # by page id (answer pages only)
    total: str


def upright_image(path: Path, rotation: int) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGB")
    return image.rotate(-(rotation % 360), expand=True) if rotation % 360 else image


def _point_mark(decision: MarkDecision | None, max_half: int, point_id: int) -> PointMark | None:
    if decision is None:
        return None
    half = decision.final_half_marks
    pending = half is None
    if half is None:
        half = decision.proposed_half_marks
    if half is None:
        return None
    if half >= max_half:
        sign, earned = TICK, ""
    elif half == 0:
        sign, earned = CROSS, ""
    else:
        sign, earned = PARTIAL, f"{from_half_marks(half)}/{from_half_marks(max_half)}"
    return PointMark(point_id, sign, earned, (), pending)


def _text_for_page(db: Session, page: Page, marked_at: object) -> list[str]:
    """The page's text as the AI marked it (its line numbers are what the evidence refers to)."""
    versions = transcripts.page_versions(db, page.id)
    if marked_at is not None:
        before = [v for v in versions if v.created_at <= marked_at]  # type: ignore[operator]
        if before:
            return before[-1].text.split("\n")
    found: Transcription | None = transcripts.current(versions)
    return found.text.split("\n") if found else []


def registered_layout(
    image: Image.Image,
    answers: list[PrintedAnswer],
    boxes: list[PaperBox],
    token: str | None,
    total: str | None,
    *,
    pending_total: bool = False,
) -> PageLayout:
    """Printed-label registration first. v10.1 (G-D02-5): it refuses when a handwritten digit
    near a label matches the label as well as the printed label does. Then use the sheet's own
    two codes and its issued box geometry; refuse when they fail too (never a forced plan)."""
    layout = printed_layout(image, answers, total, pending_total=pending_total)
    if layout.placed or not answers or not token or pending_total:
        return layout
    mapping = _mapping(image, {token})
    if not mapping:
        return layout
    return mapped_layout(
        image,
        [
            MappedAnswer(a.question, box.x_mm, box.y_mm, box.height_mm, box.kind, a.complete)
            for a, box in zip(answers, boxes, strict=True)
        ],
        mapping,
        total,
    )


def script_red_pen(
    db: Session,
    script: Script,
    data_dir: Path,
    *,
    question_results: list[QuestionResult] | None = None,
    language: str = "en",
) -> ScriptRedPen:
    exam = db.get(Exam, script.exam_id)
    show_scheme = bool(exam and exam.show_scheme_to_students)
    missing_prefix = labels(language)["missing"]
    questions = exam_questions(db, script.exam_id)
    decisions = current_decisions(db, [script.id])
    if question_results is not None:
        comments = {q.question.id: q.comment for q in question_results}
    else:
        comments = {
            c.question_id: c.text
            for c in db.scalars(
                select(QuestionComment).where(QuestionComment.script_id == script.id)
            )
        }
    proposed = [d.proposed_at for d in decisions.values() if d.proposed_at is not None]
    marked_at = min(proposed) if proposed else None

    eligible = {p.id for q in questions for p in q.points if p.half_marks == 2}
    per_question: list[tuple[Question, list[tuple[PointMark, list[list[int]]]], str, str]] = []
    total_half = max_half = 0
    for question in questions:
        marks = []
        awarded: dict[int, int | None] = {}
        missed: list[str] = []
        for point in question.points:
            decision = decisions.get((script.id, point.id))
            mark = _point_mark(decision, point.half_marks, point.id)
            if mark is None:
                continue
            refs = (decision.evidence_refs or []) if decision else []
            marks.append((mark, refs))
            if mark.sign != TICK:
                missed.append(point.description)
            if decision is not None:
                half = decision.final_half_marks
                awarded[point.id] = half if half is not None else decision.proposed_half_marks
        capped = score_question(question, awarded) or 0
        total_half += capped
        max_half += question.max_half_marks
        score = f"{from_half_marks(capped)}/{from_half_marks(question.max_half_marks)}"
        # Printed below the answer: the teacher's comment always; the points missed only when
        # the exam shows the mark scheme to students (owner, 2026-10-15).
        notes = [comments.get(question.id, "")]
        if show_scheme and missed:
            notes.append(f"{missing_prefix} {'; '.join(missed)}")
        note = pretty("\n".join(n for n in notes if n))
        per_question.append((question, marks, score, note))
    total = f"{from_half_marks(total_half)}/{from_half_marks(max_half)}"

    # Match only assigned, active sheets for this student and exam. A photocopy
    # master becomes a private "paper" sheet when the teacher confirms ownership.
    printed: dict[int, list[PaperBox]] = {}
    counts: dict[int, int] = {}
    for box in db.scalars(select(PaperBox).where(PaperBox.exam_id == script.exam_id)):
        printed.setdefault(box.page_number, []).append(box)
        counts[box.question_id] = counts.get(box.question_id, 0) + 1
    frames = (
        {
            sheet.id: sheet
            for sheet in db.scalars(
                select(AnswerSheet).where(
                    AnswerSheet.exam_id == script.exam_id,
                    AnswerSheet.student_id == script.student_id,
                    AnswerSheet.active.is_(True),
                    AnswerSheet.layout == "paper",
                )
            )
        }
        if printed
        else {}
    )
    lookup = {entry[0].id: entry for entry in per_question}
    pages = [p for p in script.pages if p.state == PageState.ASSIGNED and not p.is_cover]
    question_labels = [q.label for q, _, _, _ in per_question]
    texts = {page.id: _text_for_page(db, page, marked_at) for page in pages}
    starts = {page.id: question_starts(texts[page.id], question_labels) for page in pages}
    layouts: dict[int, PageLayout] = {}
    for index, page in enumerate(pages):
        image = upright_image(data_dir / page.image_path, page.effective_rotation)
        sheet = frames.get(page.answer_sheet_id or -1)
        if sheet and sheet.continues:
            # v10.1 (G-D02-5): a linked continuation face carries no other face's marks. Its
            # criteria are signed in the question's own issued box, beside the score.
            layouts[page.id] = PageLayout(placed=True)
            continue
        printed_boxes = printed.get(sheet.page_number, []) if sheet else []
        if printed_boxes:
            answers: list[PrintedAnswer] = []
            for box in printed_boxes:
                if box.question_id not in lookup or counts[box.question_id] != 1:
                    answers = []
                    break
                question, marks, score, note = lookup[box.question_id]
                if question.figure_path:
                    answers = []
                    break
                # Use the same prompt typography as the issued paper. Incomplete
                # teacher-only points must never appear as a zero.
                show_marks = bool((exam.paper or {}).get("show_marks", True)) if exam else True
                prompt = (
                    _measure(
                        question.prompt_text or " ", box.width_mm - (12 if show_marks else 0), 11
                    )
                    + 1
                )
                points = tuple(
                    PointMark(
                        m.point_id,
                        m.sign,
                        m.earned,
                        tuple(ref[1] for ref in refs if ref[0] == page.id),
                        m.pending,
                    )
                    for m, refs in marks
                )
                # An image assessment can cite question-local rows (L1, L2, ...).
                # Use them only for credited ticks. The layout also requires
                # matching visible row counts. Never infer an error from a prefix.
                if points and all(m.sign == TICK and not m.refs for m in points):
                    cited = []
                    for m in points:
                        d = decisions.get((script.id, m.point_id))
                        if (
                            not d
                            or d.prompt_version not in vision.IMAGE_VERSIONS
                            or d.evidence_refs
                            or d.proposed_half_marks != d.final_half_marks
                            or (d.confidence or 0) < 0.95
                        ):
                            break
                        match = re.match(r"^L([1-9][0-9]?)\b", d.evidence)
                        if not match:
                            break
                        cited.append(int(match[1]))
                    if len(cited) == len(points) and sorted(set(cited)) == list(
                        range(1, len(points) + 1)
                    ):
                        points = tuple(
                            replace(m, refs=(line - 1,))
                            for m, line in zip(points, cited, strict=True)
                        )
                answers.append(
                    PrintedAnswer(
                        QuestionMarks(question.id, question.label, score, points, note),
                        box.y_mm,
                        box.height_mm,
                        box.kind,
                        prompt,
                        bool(points) and len(points) == len(question.points),
                    )
                )
            ready = all(len(marks) == len(q.points) and marks for q, marks, _, _ in per_question)
            pending_total = any(
                mark.pending for _, marks, _, _ in per_question for mark, _ in marks
            )
            layouts[page.id] = registered_layout(
                image,
                answers,
                printed_boxes,
                sheet.token if sheet else None,
                total if index == 0 and ready else None,
                pending_total=pending_total,
            )
            if sheet and answers and not page.rotated_after_transcription:
                pen_position.position(
                    image,
                    layouts[page.id],
                    printed_boxes,
                    sheet.token,
                    {key: d for key, d in decisions.items() if key[1] in eligible},
                    script.id,
                )
            continue
        on_page: list[QuestionMarks] = []
        for question, marks, score, note in per_question:
            starts_here = question.label in starts[page.id]
            point_marks = tuple(
                PointMark(
                    mark.point_id,
                    mark.sign,
                    mark.earned,
                    tuple(r[1] for r in refs if r[0] == page.id),
                    mark.pending,
                )
                for mark, refs in marks
                # Evidence on this page, or crosses and refless marks at the question's start.
                if any(r[0] == page.id for r in refs)
                or (starts_here and not refs)
                or (starts_here and mark.sign == CROSS)
            )
            if starts_here or point_marks:
                on_page.append(
                    QuestionMarks(
                        question.id,
                        question.label,
                        score if starts_here else "",
                        point_marks,
                        note if starts_here else "",
                        earned_any=any(mark.sign != CROSS for mark, _ in marks),
                    )
                )
        bands: list[Band] = detect_lines(image)
        alignment = align(texts[page.id], bands)
        layouts[page.id] = layout_page(
            texts[page.id], bands, alignment, on_page, total=total if index == 0 else None
        )
    return ScriptRedPen(layouts, total)
