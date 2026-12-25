"""Selective teacher-style comments (v10).

Modes: ``off`` (no comments), ``selective`` (the teacher's own notes plus at most a few short
automatic ones) and ``teacher_only`` (only the teacher's notes). Automatic comments come from
fixed EN/FR wording chosen by the error category of a decided, approved criterion. They never
quote the student's answer or the scheme, so they disclose no hidden answer and carry no text
from a scan. A missing unit is never a reason for a comment: the wording never mentions units.

Caps (defaults): 1 comment per question, 1 per side, 2 per script; 3 to 10 words and under 60
characters. A comment that breaks a rule is suppressed with a recorded reason, never trimmed.

v10.2 (D02 R3): silence is a valid outcome. A script gets at most one automatic hint (the most
marks lost), and never the same wording twice; a teacher's own notes are never capped by these.
"""

import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from app.db.models import ErrorCategory
from app.schemas.review import ReviewQuestionOut

Mode = Literal["off", "selective", "teacher_only"]
MODES: tuple[str, ...] = ("off", "selective", "teacher_only")
MAX_PER_QUESTION = 1
MAX_PER_SIDE = 1
MAX_PER_SCRIPT = 2
MAX_HINTS_PER_SCRIPT = 1
MIN_WORDS = 3
MAX_WORDS = 10
MAX_CHARS = 59  # "under 60 characters"
# A teacher's own note may be longer than an automatic one; it is then printed on the slip.
MAX_MANUAL_CHARS = 300

_HINTS: dict[ErrorCategory, tuple[str, str]] = {
    ErrorCategory.CONCEPTUAL_ERROR: (
        "Revisit this idea and check each step.",
        "Revoyez cette notion et chaque étape.",
    ),
    ErrorCategory.OMITTED: (
        "Answer every part of the question.",
        "Répondez à chaque partie de la question.",
    ),
    ErrorCategory.LANGUAGE_EXPRESSION: (
        "Say it more clearly, with an example.",
        "Exprimez-le plus clairement, avec un exemple.",
    ),
}
_POSITIVE = ("Clear and complete answer here.", "Réponse claire et complète ici.")


def clean(text: str) -> str:
    """Normalised, single-line text with control and format characters removed. Teacher notes
    are data: nothing in them is interpreted."""
    text = unicodedata.normalize("NFC", text)
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in text)
    return " ".join(text.split())


def fits(text: str) -> bool:
    words = text.split()
    return MIN_WORDS <= len(words) <= MAX_WORDS and len(text) <= MAX_CHARS


@dataclass(frozen=True)
class Comment:
    question_id: int
    label: str
    text: str
    kind: str  # manual, hint or positive
    page_id: int | None


@dataclass
class CommentPlan:
    mode: str
    comments: list[Comment] = field(default_factory=list)
    # Exactly one copy of every comment that cannot be drawn beside its answer.
    slip: list[Comment] = field(default_factory=list)
    suppressed: list[dict[str, object]] = field(default_factory=list)


def _resolved(q: ReviewQuestionOut) -> bool:
    """Every criterion of the question has a final decision. A pending, held or unreadable
    point never gets a comment (and never ink)."""
    return bool(q.points) and all(
        p.final_marks is not None and p.final_category is not None for p in q.points
    )


def _automatic(q: ReviewQuestionOut, fr: bool) -> tuple[str, str, float] | None:
    """(text, kind, rank) for one resolved question, or None when nothing useful applies."""
    lost = [p for p in q.points if (p.final_marks or 0) < p.max_marks and not p.teacher_only]
    if lost:
        worst = max(lost, key=lambda p: (p.max_marks - (p.final_marks or 0), -p.position))
        category = worst.final_category
        # An uncertain reading never earns a remark: the teacher decides what to say.
        if category is None or category not in _HINTS:
            return None
        en, french = _HINTS[category]
        return (
            (french if fr else en),
            "hint",
            float(sum(p.max_marks - (p.final_marks or 0) for p in lost)),
        )
    if q.max_marks >= 2 and q.final_total == q.max_marks:
        return (_POSITIVE[1] if fr else _POSITIVE[0]), "positive", 0.1 * float(q.max_marks)
    return None


def plan(
    questions: list[ReviewQuestionOut],
    mode: str,
    language: str,
    side_of: dict[int, int],
) -> CommentPlan:
    """Choose comments for one confirmed script. ``side_of`` maps a question to the page id its
    score sits on (the side that question's comment would be written on)."""
    result = CommentPlan(mode=mode if mode in MODES else "off")
    if result.mode == "off":
        return result
    fr = language == "fr"
    candidates: list[tuple[float, int, Comment]] = []
    for order, q in enumerate(questions):
        side = side_of.get(q.id)
        note = clean(q.comment)
        if note:
            if len(note) > MAX_MANUAL_CHARS:
                result.suppressed.append({"question": q.id, "kind": "manual", "reason": "too_long"})
                continue
            # A teacher's own note always wins over an automatic one for the same question.
            comment = Comment(q.id, q.label, note, "manual", side)
            if fits(note):
                candidates.append((1_000.0, order, comment))
            else:
                result.slip.append(comment)
            continue
        if result.mode != "selective":
            continue
        if not _resolved(q):
            result.suppressed.append({"question": q.id, "kind": "auto", "reason": "unresolved"})
            continue
        automatic = _automatic(q, fr)
        if automatic is None:
            continue
        text, kind, rank = automatic
        if not fits(text):  # pragma: no cover - fixed wording is checked by the tests
            result.suppressed.append({"question": q.id, "kind": kind, "reason": "width"})
            continue
        candidates.append((rank, order, Comment(q.id, q.label, text, kind, side)))

    per_side: dict[int | None, int] = {}
    per_question: dict[int, int] = {}
    automatic_count = 0
    hints = 0
    used: set[str] = set()
    for _, _, comment in sorted(candidates, key=lambda c: (-c[0], c[1])):
        manual = comment.kind == "manual"
        if per_question.get(comment.question_id, 0) >= MAX_PER_QUESTION:
            reason = "question_cap"
        elif not manual and comment.text.casefold() in used:
            reason = "repeat"
        elif not manual and comment.kind == "hint" and hints >= MAX_HINTS_PER_SCRIPT:
            reason = "hint_cap"
        elif not manual and automatic_count >= MAX_PER_SCRIPT:
            reason = "script_cap"
        elif not manual and per_side.get(comment.page_id, 0) >= MAX_PER_SIDE:
            reason = "side_cap"
        else:
            reason = ""
        if reason:
            result.suppressed.append(
                {"question": comment.question_id, "kind": comment.kind, "reason": reason}
            )
            continue
        per_question[comment.question_id] = per_question.get(comment.question_id, 0) + 1
        per_side[comment.page_id] = per_side.get(comment.page_id, 0) + 1
        automatic_count += 0 if manual else 1
        hints += comment.kind == "hint"
        used.add(comment.text.casefold())
        result.comments.append(comment)
    position = {q.id: i for i, q in enumerate(questions)}
    result.comments.sort(key=lambda c: position[c.question_id])
    return result
