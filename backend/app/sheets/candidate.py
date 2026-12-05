"""Permanent candidate numbers with a check digit (D-077).

A student writes the same number on every photocopied question-paper page, e.g. ``0147-3``:
four digits of the school-wide number and one Luhn check digit. The check digit catches every
single wrong digit and almost every swap of two neighbouring digits, so a misread number is
recognised as wrong instead of being matched to another student.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

DIGITS = 4
MAX_NUMBER = 10**DIGITS - 1


def check_digit(number: int) -> int:
    """Luhn check digit for ``number`` written with DIGITS digits."""
    total = 0
    for position, char in enumerate(reversed(f"{number:0{DIGITS}d}")):
        digit = int(char)
        if position % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10


def format_number(number: int) -> str:
    return f"{number:0{DIGITS}d}-{check_digit(number)}"


class CandidateProblem(StrEnum):
    EMPTY = "empty"
    MALFORMED = "malformed"
    BAD_CHECK = "bad_check"


@dataclass(frozen=True)
class ParsedCandidate:
    number: int | None
    problem: CandidateProblem | None


def parse_candidate(text: str) -> ParsedCandidate:
    """Accept ``0147-3``, ``01473`` or ``0147 3``; anything uncertain is a problem, not a guess."""
    cleaned = re.sub("[\\s\\-\u2013\u2014_.]", "", text or "")
    if not cleaned or set(cleaned) <= {"?"}:
        return ParsedCandidate(None, CandidateProblem.EMPTY)
    if not re.fullmatch(rf"\d{{{DIGITS + 1}}}", cleaned):
        return ParsedCandidate(None, CandidateProblem.MALFORMED)
    number, check = int(cleaned[:DIGITS]), int(cleaned[DIGITS])
    if number == 0 or check_digit(number) != check:
        return ParsedCandidate(None, CandidateProblem.BAD_CHECK)
    return ParsedCandidate(number, None)
