"""Assessment-critical notation in transcribed answers (v10, workstream 1).

A bounded reader for what was *seen*, kept apart from what is *graded*. It tokenises numbers,
signs, multiplication, fractions, exponents, units and charges with a small fixed grammar. It
never evaluates text (no eval, no expression engine), never infers an unreadable final answer and
treats every word, including instructions written in an answer, as plain data.

It answers three questions for the automatic path:
- ``ambiguities``: which readings could change the mark (decimal comma or point, digit
  uncertainty, a sign, x versus a multiplication sign, an exponent without its marker, a unit
  product versus a quotient such as N·m and N/m, a charge versus a subtraction).
- ``final_answer``: the last line not crossed out, or None if that line is unreadable.
- ``same_unit``: unit equivalence, only for alternatives the approved guide lists. A dimension
  mismatch is a reason for scrutiny, never a deduction.

A hold raised here only stops automatic confirmation; the teacher decides.
"""

import re
import unicodedata
from dataclasses import dataclass
from fractions import Fraction

MAX_CHARS = 4000  # bounded work per answer
UNREADABLE = ("[?]", "(?)", "\ufffd", "[illegible]", "[unreadable]")
_CROSSED = re.compile(r"~~.*?~~|\[crossed out:[^\]]*\]|\[struck:[^\]]*\]", re.IGNORECASE)

# Base dimensions: kg, m, s, A, K, mol, cd. Only units Margin can reason about; anything else is
# unknown (no claim either way).
_DIMENSIONS: dict[str, tuple[int, ...]] = {
    "kg": (1, 0, 0, 0, 0, 0, 0),
    "g": (1, 0, 0, 0, 0, 0, 0),
    "m": (0, 1, 0, 0, 0, 0, 0),
    "cm": (0, 1, 0, 0, 0, 0, 0),
    "mm": (0, 1, 0, 0, 0, 0, 0),
    "km": (0, 1, 0, 0, 0, 0, 0),
    "nm": (0, 1, 0, 0, 0, 0, 0),
    "s": (0, 0, 1, 0, 0, 0, 0),
    "min": (0, 0, 1, 0, 0, 0, 0),
    "h": (0, 0, 1, 0, 0, 0, 0),
    "A": (0, 0, 0, 1, 0, 0, 0),
    "K": (0, 0, 0, 0, 1, 0, 0),
    "mol": (0, 0, 0, 0, 0, 1, 0),
    "cd": (0, 0, 0, 0, 0, 0, 1),
    "N": (1, 1, -2, 0, 0, 0, 0),
    "J": (1, 2, -2, 0, 0, 0, 0),
    "W": (1, 2, -3, 0, 0, 0, 0),
    "Pa": (1, -1, -2, 0, 0, 0, 0),
    "C": (0, 0, 1, 1, 0, 0, 0),
    "V": (1, 2, -3, -1, 0, 0, 0),
    "Hz": (0, 0, -1, 0, 0, 0, 0),
    "L": (0, 3, 0, 0, 0, 0, 0),
    "l": (0, 3, 0, 0, 0, 0, 0),
}
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_UNIT_ATOM = re.compile(r"(?P<unit>[A-Za-zµΩ]+)(?:\^?(?P<power>-?\d))?")


@dataclass(frozen=True)
class Reading:
    seen: str  # the text as transcribed, normalised (never rewritten into a value)
    final_answer: str | None
    ambiguities: tuple[str, ...]


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text[:MAX_CHARS])
    return "".join(
        "\n" if c in "\r\n" else (" " if unicodedata.category(c) in ("Cc", "Cf") else c)
        for c in text
    )


def final_answer(text: str) -> str | None:
    """The last line that is not crossed out. None when that line is unreadable: Margin never
    guesses a final answer."""
    lines = [_CROSSED.sub("", line).strip() for line in _normalise(text).split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return None
    last = lines[-1]
    if any(marker in last for marker in UNREADABLE):
        return None
    return last


_NUMBER = r"\d+(?:[.,]\d+)*"
_CHECKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # 1,500 or 1.500: a thousands separator or a decimal point/comma.
    ("decimal_separator", re.compile(r"(?<![\d.,])\d{1,3}[.,]\d{3}(?![\d.,])")),
    # Both separators in one number: 1.234,5 or 1,234.5.
    ("decimal_separator", re.compile(r"\d[.,]\d+[.,]\d")),
    # "3x4" or "2 x 10": a variable x or a multiplication sign.
    ("times_or_x", re.compile(r"\d\s*[xX]\s*\d")),
    # "10-3" written for 10^-3, or "x10 3" without its exponent marker.
    ("exponent", re.compile(r"(?<![\d.,])10\s*-\s*\d(?![\d.,])|[x\u00d7]\s*10\s+-?\d")),
    # A charge written after a formula: "SO4 2-" or "Fe 3+".
    ("charge", re.compile(r"[A-Z][a-z]?\d*\s+\d[+-](?!\d)")),
    # Unit product without a separator where a quotient is also plausible: "Nm" or "N m-1".
    ("unit_operator", re.compile(r"(?<![A-Za-z])N\s?m(?![A-Za-z])")),
    # A dash before a number at the start of a line or after "=": minus or a list dash.
    ("sign", re.compile(r"(?:^|=)\s*[-\u2013\u2014]\s*" + _NUMBER, re.MULTILINE)),
)


def ambiguities(text: str) -> tuple[str, ...]:
    """Codes for readings that could change a mark, in a fixed order, each at most once."""
    seen = _normalise(text)
    found: list[str] = []
    if any(marker in seen for marker in UNREADABLE):
        found.append("unreadable")
    for code, pattern in _CHECKS:
        if code not in found and pattern.search(seen):
            found.append(code)
    return tuple(found)


def read(text: str) -> Reading:
    return Reading(_normalise(text), final_answer(text), ambiguities(text))


def _dimension(expression: str) -> tuple[int, ...] | None:
    """Dimension of a unit expression such as "N·m", "N/m", "m s^-1" or "kg m²"; None when any
    part is unknown. Products use ·, *, . or a space; one "/" divides the rest."""
    text = expression.translate(_SUPERSCRIPTS).replace("·", " ").replace("*", " ")
    text = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z])", " ", text).strip()
    if not text or len(text) > 40:
        return None
    total = [0] * 7
    sign = 1
    for part in re.split(r"(/)", text):
        if part == "/":
            if sign == -1:
                return None  # a second division is ambiguous
            sign = -1
            continue
        for atom in part.split():
            match = _UNIT_ATOM.fullmatch(atom)
            if not match or match["unit"] not in _DIMENSIONS:
                return None
            power = int(match["power"] or 1) * sign
            total = [t + power * d for t, d in zip(total, _DIMENSIONS[match["unit"]], strict=True)]
    return tuple(total)


def same_dimension(a: str, b: str) -> bool | None:
    """True or False when both units are known, None otherwise. Scrutiny only."""
    first, second = _dimension(a), _dimension(b)
    if first is None or second is None:
        return None
    return first == second


def same_unit(answer_unit: str, expected: str, permitted: list[str]) -> bool:
    """Accept the expected unit as written, or an alternative the approved guide lists. No
    conversion or equivalence is ever inferred by Margin."""

    def canon(unit: str) -> str:
        return " ".join(unit.translate(_SUPERSCRIPTS).replace("·", " ").split())

    allowed = {canon(expected), *(canon(p) for p in permitted)}
    return canon(answer_unit) in allowed


def ratio(text: str) -> Fraction | None:
    """A plain fraction "a/b" of whole numbers, read without evaluation; None otherwise."""
    match = re.fullmatch(r"\s*(-?\d{1,9})\s*/\s*(\d{1,9})\s*", text)
    if not match or int(match[2]) == 0:
        return None
    return Fraction(int(match[1]), int(match[2]))


_NOTATION_CRITERION = re.compile(
    r"\d|[=\u00d7\u00f7\u00b7^/%\u00b0]|\b[A-Z][a-z]?\d|\b(?:"
    + "|".join(sorted((re.escape(u) for u in _DIMENSIONS if len(u) > 1), key=len, reverse=True))
    + r")\b"
)


def critical(evidence: str, criterion: str, alternatives: list[str]) -> str | None:
    """The ambiguity that makes automatic confirmation unsafe for this criterion, or None.
    Only criteria about numbers, symbols, formulae or units are affected; an ambiguity in
    wording a conceptual criterion does not look at is ignored."""
    rule_text = " ".join([criterion, *alternatives])
    found = ambiguities(evidence)
    if "unreadable" in found:
        return "unreadable"
    if not _NOTATION_CRITERION.search(rule_text):
        return None
    return found[0] if found else None


# v10: a missing unit is never a deduction on its own unless the approved criterion expressly
# requires the unit. Detection is deliberately narrow: a deduction whose evidence cites a
# missing unit, measured against the criterion's own words.
_MISSING_UNIT = re.compile(
    r"\b(?:no|missing|without|omit\w*|lacks?|lacking|forgot\w*|absent)\b[^.;\n]{0,30}\bunits?\b"
    r"|\bunits?\b[^.;\n]{0,20}\b(?:missing|absent|omitted|not (?:given|stated|shown))\b"
    r"|\b(?:sans|manque|oubli\w*|absence)\b[^.;\n]{0,30}\bunit\u00e9s?\b"
    r"|\bunit\u00e9s?\b[^.;\n]{0,20}\b(?:manquantes?|absentes?|omises?|oubli\u00e9es?)\b",
    re.IGNORECASE,
)
_UNIT_OPTIONAL = re.compile(
    r"\bunits?\b[^.;\n]{0,20}\b(?:not required|optional|ignored|not needed)\b"
    r"|\b(?:ignore|without)\b[^.;\n]{0,10}\bunits?\b"
    r"|\bunit\u00e9s?\b[^.;\n]{0,20}\b(?:facultatives?|non exig\u00e9es?|ignor\u00e9es?)\b"
    r"|\bsans\b[^.;\n]{0,10}\bunit\u00e9s?\b",
    re.IGNORECASE,
)
_UNIT_WORD = re.compile(r"\bunits?\b|\bunit\u00e9s?\b", re.IGNORECASE)
_VALUE_WITH_UNIT = re.compile(r"\d\s*(?:[A-Za-z\u00b5\u03a9\u00b0%][A-Za-z\u00b7/^\d-]*)")


def unit_rule(evidence: str, criterion: str, alternatives: list[str]) -> str | None:
    """Why a deduction citing a missing unit cannot stand without a teacher, or None.

    "unit_not_required": the criterion never asks for a unit, or says it is optional.
    "unit_ambiguous": the criterion shows a value with a unit but does not say the unit is
    required. Only a criterion that names the unit as required lets the deduction proceed."""
    if not _MISSING_UNIT.search(evidence[:MAX_CHARS]):
        return None
    rule_text = " ".join([criterion, *alternatives])[:MAX_CHARS]
    if _UNIT_OPTIONAL.search(rule_text):
        return "unit_not_required"
    if _UNIT_WORD.search(rule_text):
        return None
    if _VALUE_WITH_UNIT.search(rule_text):
        return "unit_ambiguous"
    return "unit_not_required"
