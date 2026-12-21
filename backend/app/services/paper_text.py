"""Questions from pasted or extracted text, and mark-scheme drafts from questions (D-077).

The rules here split ordinary question-paper text without any model: numbered questions
("1.", "Q2", "Question 3"), lettered parts ("(a)", "b)"), Roman sub-parts ("(i)"), marks in
brackets ("[3]", "(4 marks)", "[2 pts]") and section headings ("Section A", "Partie B"). A
question's own text before its first part is printed with that first part. Anything without
marks keeps 0 marks, which the scheme checks block until the teacher fills it in: nothing is
invented.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import ExamStatus, JobType, SchemeDocument, User
from app.errors import ConflictError
from app.schemas.mark_scheme import MarkSchemeIn, QuestionIn
from app.services import audit, jobs
from app.services.access import get_visible_exam

_NUMBER = re.compile(r"^\s*(?:(?:Q|Question|QUESTION)\s*\.?\s*)?(\d{1,2})\s*(?:[.):]|\s)\s*(.*)$")
_LETTER = re.compile(r"^\s*\(?([a-hj-z])\)\s*(.*)$")
_ROMAN = re.compile(r"^\s*\(?(i{1,3}|iv|v|vi{1,3}|ix|x)\)\s*(.*)$")
_SECTION = re.compile(r"^\s*((?:SECTION|Section|PART|Part|PARTIE|Partie)\s+\w+.*)$")
_MARKS = re.compile(
    r"[\[(]\s*(\d{1,3})\s*(?:marks?|mark|pts?|points?|points)?\s*[\])]\s*$", re.IGNORECASE
)
_DRAWING = re.compile(
    r"\b(draw|sketch|construct|label the diagram|plot|map out|"
    r"dessinez|tracez|construisez|schéma)\b",
    re.I,
)
_WORKING = re.compile(
    r"\b(calculate|work out|show that|solve|find|evaluate|simplify|calculez|résoudre|"
    r"montrer|trouvez|déterminez)\b",
    re.I,
)


@dataclass
class _Node:
    level: int  # 1 question number, 2 lettered part, 3 Roman sub-part
    label: str
    section: str
    lines: list[str] = field(default_factory=list)


def _answer_layout(prompt: str, marks: int) -> tuple[str, int]:
    if _DRAWING.search(prompt):
        return "drawing", 14
    lines = min(24, max(3, marks * 2 if marks else 4))
    if _WORKING.search(prompt):
        return "working", min(30, lines + 2)
    return "lines", lines


def _nodes(text: str) -> list[_Node]:
    nodes: list[_Node] = []
    number = letter = ""
    section = ""
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if match := _SECTION.match(line):
            section = match.group(1).strip()[:200]
            continue
        roman = _ROMAN.match(line) if letter else None
        if roman and not (roman.group(1) == "i" and letter == "h"):
            nodes.append(_Node(3, f"{number}({letter})({roman.group(1)})", section))
            body = roman.group(2)
        elif (lettered := _LETTER.match(line)) and number:
            letter = lettered.group(1)
            nodes.append(_Node(2, f"{number}({letter})", section))
            body = lettered.group(2)
        elif numbered := _NUMBER.match(line):
            number, letter = numbered.group(1), ""
            nodes.append(_Node(1, number, section))
            body = numbered.group(2)
        elif nodes:
            body = line
        else:
            continue  # instructions before the first question
        # "1 (a) ..." or "(b) (i) ...": a part starting on the same line.
        if nodes[-1].level == 1 and (inner := _LETTER.match(body)):
            letter = inner.group(1)
            nodes.append(_Node(2, f"{number}({letter})", section))
            body = inner.group(2)
        if nodes[-1].level == 2 and (inner_roman := _ROMAN.match(body)):
            nodes.append(_Node(3, f"{number}({letter})({inner_roman.group(1)})", section))
            body = inner_roman.group(2)
        if body.strip():
            nodes[-1].lines.append(body.strip())
    return nodes


def parse(text: str) -> MarkSchemeIn:
    """Split question-paper text into draft questions (see the module docstring)."""
    nodes = _nodes(text)
    questions: list[QuestionIn] = []
    stem: list[str] = []
    for index, node in enumerate(nodes):
        has_parts = index + 1 < len(nodes) and nodes[index + 1].level > node.level
        marks, kept = 0, []
        for line in node.lines:
            found = _MARKS.search(line)
            if found:
                marks += int(found.group(1))
                line = line[: found.start()].rstrip()
            if line:
                kept.append(line)
        if has_parts:
            stem.extend(kept)  # printed with the first part
            continue
        prompt = "\n".join([*stem, *kept]).strip()
        stem = []
        if not prompt and not marks:
            continue
        space, lines = _answer_layout(prompt, marks)
        questions.append(
            QuestionIn(
                label=node.label[:20],
                prompt_text=prompt[:5000],
                max_marks=marks,
                section=node.section,
                answer_space=space,  # type: ignore[arg-type]
                answer_lines=lines,
            )
        )
    return MarkSchemeIn(questions=questions[:500])


def questions_text(scheme: MarkSchemeIn) -> str:
    return "\n\n".join(
        f"Question {q.label} [{q.max_marks} marks]"
        + (" (visual answer: assess observable features)" if q.answer_space == "drawing" else "")
        + f"\n{q.prompt_text}"
        for q in scheme.questions
    )


def request_scheme_draft(
    db: Session, actor: User, exam_id: int, settings: Settings
) -> SchemeDocument:
    """Ask the local model for a mark scheme drafted from the exam's questions. The draft
    arrives with the other imported documents; it never replaces the scheme by itself."""
    from app.services.exams import scheme_of

    exam = get_visible_exam(db, actor, exam_id)
    if exam.status != ExamStatus.DRAFT:
        raise ConflictError("Edit the draft scheme first", code="exam.not_draft")
    if not exam.questions:
        raise ConflictError("Add questions first", code="paper.no_questions")
    text = questions_text(scheme_of(exam))
    relative = Path("scheme-documents") / uuid.uuid4().hex / "questions.txt"
    target = settings.data_dir / relative
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8")
    item = SchemeDocument(
        exam_id=exam.id,
        kind="scheme_draft",
        suffix=".txt",
        file_path=relative.as_posix(),
        file_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
    db.add(item)
    db.flush()
    jobs.enqueue(
        db,
        JobType.EXTRACT_SCHEME,
        {"document_id": item.id},
        f"scheme:{item.id}",
        max_attempts=settings.job_max_attempts,
    )
    audit.record(
        db,
        actor=actor,
        entity_type="scheme_document",
        entity_id=item.id,
        action="request_scheme_draft",
        new_value={"exam_id": exam.id, "questions": len(exam.questions)},
    )
    return item
