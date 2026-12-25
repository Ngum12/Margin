"""v10.1 (G-D02-4): the approved guide decides; the rules read the student's own words.

A read now carries four separate things: what the student wrote for the criterion
(``student_text``), the model's explanation (``evidence``), the printed question and the
guide. Notation and unit rules look only at the student's words. A penalty needs an
approved criterion and direct evidence. A different method the guide does not cover is
never scored by Margin: it waits for one shared guide clarification by the teacher.

Rows from before v10.1 carry no student words. For them the explanation is used with every
quotation of the guide's own wording removed first, so the guide is never mistaken for an
answer (R1 observation O-1).
"""

import re
from typing import Any

from app.services import answer_notation

_QUOTED = re.compile(
    r"[\"\u201c\u201d\u00ab\u00bb]([^\"\u201c\u201d\u00ab\u00bb]{1,200})[\"\u201c\u201d\u00ab\u00bb]"
)
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)?(?![\w.])")
_UNIT_WORD = re.compile(r"\bunits?\b|\bunit\u00e9s?\b", re.IGNORECASE)
# Arithmetic between numbers: "8 / 120", "0.5 x 24", "3 + 4", "3 divided by 40",
# "2,5 divis\u00e9 par 8". Not a stated value. A word operator counts only between two numbers.
_WORD_OPERATOR = (
    r"(?:divided\s+by|multiplied\s+by|times|plus|minus"
    r"|divis\u00e9e?s?\s+par|multipli\u00e9e?s?\s+par|fois|moins)"
)
_EXPRESSION = re.compile(
    r"\d\s*(?:[/*\u00d7\u00f7+^]|-(?=\s*\d)|x(?=\s*\d)|" + _WORD_OPERATOR + r"(?=\s*\d))\s*\d?",
    re.IGNORECASE,
)


def student_words(trace: dict[str, Any] | None) -> str | None:
    """The student's words across the reads, or None for a read without the field."""
    texts = (trace or {}).get("student_text")
    if not isinstance(texts, list):
        return None
    return " / ".join(dict.fromkeys(str(t).strip() for t in texts if str(t).strip()))


def without_guide(evidence: str, criterion: str, alternatives: list[str]) -> str:
    """The explanation with quotations of the guide's own wording removed."""
    rule = " ".join([criterion, *alternatives]).casefold()

    def keep(match: re.Match[str]) -> str:
        return "" if match.group(1).strip().casefold() in rule else match.group(0)

    return _QUOTED.sub(keep, evidence)


def notation_source(
    trace: dict[str, Any] | None, evidence: str, rule: tuple[str, list[str]]
) -> str:
    words = student_words(trace)
    # An empty field is not evidence that nothing was written: the explanation's own
    # quotation of the page is checked instead, as for a read without the field.
    return words if words else without_guide(evidence, *rule)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".").lstrip("0") or "0" for n in _NUMBER.findall(text)}


def _stated(text: str) -> set[str]:
    """The values a student states outright; an expression of numbers states none."""
    return set() if _EXPRESSION.search(text) else _numbers(text)


def deduction_issue(
    trace: dict[str, Any] | None,
    evidence: str,
    category: str | None,
    criterion: str,
    alternatives: list[str],
) -> str | None:
    """Why a proposed deduction cannot stand without the teacher, or None.

    "evidence": the read found nothing the student wrote for this criterion, yet calls it
    wrong rather than omitted. "unit": the student's value is the guide's own value, so the
    only possible reason is a unit or form the criterion does not expressly require, or a
    reason the explanation never states."""
    words = student_words(trace)
    if words is None:
        return None  # an earlier read: the v10 unit rule still applies to it
    if category != "omitted" and not words:
        return "evidence"
    rule_text = " ".join([criterion, *alternatives])
    expected = _numbers(rule_text)
    # Each read's words separately: joining them must never form an expression.
    stated = set().union(*(_stated(str(w)) for w in (trace or {}).get("student_text", [])))
    if expected and expected & stated:
        if not _UNIT_WORD.search(rule_text):
            return "unit"
        if not _UNIT_WORD.search(evidence):
            return "unit"
    return None


def requires_unit(criterion: str) -> bool:
    return bool(_UNIT_WORD.search(criterion))


def names_unit(evidence: str) -> bool:
    return bool(_UNIT_WORD.search(evidence))


def same_value(student: str, criterion: str) -> bool:
    """The student's own value is the guide's value (so only the unit can be at issue)."""
    expected = _numbers(criterion)
    return bool(expected and expected & _stated(student))


def out_of_guide(trace: dict[str, Any] | None) -> bool:
    return (trace or {}).get("method") == "other"


def critical(trace: dict[str, Any] | None, evidence: str, criterion: str, alts: list[str]) -> bool:
    # A read that says it could not read something still holds, whoever wrote it.
    if any(marker in evidence for marker in answer_notation.UNREADABLE):
        return True
    return bool(
        answer_notation.critical(
            notation_source(trace, evidence, (criterion, alts)), criterion, alts
        )
    )
