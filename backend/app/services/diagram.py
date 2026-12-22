"""Conservative geometry checks. Only the approved rubric and answer pixels enter here."""

import io
import re

from PIL import Image

# Only unambiguous two-feature compass rules. Do not infer the axis of other drawings.
_PAIR = re.compile(
    r"(?:the |a |an )?([\w-]+) (?:is )?(west|east|north|south) of (?:the )?[\w-]+ "
    r"and (?:the |a |an )?([\w-]+) (?:is )?(west|east|north|south)\.?",
    re.IGNORECASE,
)
# The same two-feature rule in French, e.g. "L'école à l'ouest de la rivière et le
# dispensaire à l'est." Bare "est" is the verb; a direction needs "à l'" or "au".
_ART = r"(?:(?:le|la|les|un|une) |l['\u2019])?"
_FR_SIDE = r"(?:(?:à|a) l['\u2019]\s?(ouest|est)|au (nord|sud))"
_PAIR_FR = re.compile(
    rf"{_ART}([\w-]+) (?:est |se trouve |se situe |situé |située )?{_FR_SIDE} "
    rf"(?:de|du|des) {_ART}[\w-]+ et {_ART}([\w-]+) "
    rf"(?:est |se trouve |se situe |situé |située )?{_FR_SIDE}\.?",
    re.IGNORECASE,
)
_FR = {"ouest": "west", "est": "east", "nord": "north", "sud": "south"}
_OPPOSITE = {"west": "east", "east": "west", "north": "south", "south": "north"}


def contact_rule(rule: str) -> bool:
    """Limit the closed-loop test to positive switch closure criteria."""
    return bool(
        re.fullmatch(
            r"(?:the |a )?switch (?:connects|joins) (?:both |the two )?contacts "
            r"and (?:completes|closes) (?:the |a )?circuit[.]?",
            " ".join(rule.lower().split()),
        )
    )


def pair(rule: str) -> tuple[str, str, str, str] | None:
    text = " ".join(rule.lower().split())
    match = _PAIR.fullmatch(text)
    if match:
        a, first, b, last = match.groups()
    else:
        fr = _PAIR_FR.fullmatch(text)
        if not fr:
            return None
        a, w1, n1, b, w2, n2 = fr.groups()
        first, last = _FR[w1 or n1], _FR[w2 or n2]
    if first != _OPPOSITE[last] or a == b:
        return None
    return a, first, b, last


# Evidence is free prose from an untrusted reading. Treat it as data: split each clause
# into the part that reports the drawing and the part that restates the requirement.
# Only the reported part is compared with the structured observation.
_REQUEST = re.compile(
    r"\b(?:required|requires?|requirement|requested|expected|prescribed|should|must|"
    r"needs? to|ought|instead of|rather than|according to the (?:rule|guide|criterion)|"
    r"the rule|the guide|the criterion|criterion|"
    r"attendue?s?|exigée?s?|demandée?s?|requise?s?|devrait|devraient|doit|doivent|"
    r"au lieu de|plutôt que|selon (?:la règle|le barème|le critère))\b",
    re.IGNORECASE,
)
_HEDGE = re.compile(
    r"\b(?:unclear|uncertain|ambiguous|ambiguously|illegible|obscured|hidden|"
    r"cannot (?:tell|determine|be determined|be read)|hard to (?:tell|read)|either|"
    r"peu claire?s?|incertaine?s?|ambigu[eë]?|illisible|masquée?|cachée?|impossible de)\b",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r"[;.!?\n]+|\s/\s")
_SIDE_EN = r"\b(west|east|north|south)(?:ern)?\b"
_SIDE_ANY = rf"(?:{_SIDE_EN}|\b(?:à|a) l['\u2019]\s?(ouest|est)\b|\bau (nord|sud)\b)"
# Spaces, brackets and quotation marks around a label, e.g. “School” is left (west).
_SEP = "[\\s(),:/\"'“”\u2018\u2019«»-]*"
# Words that may sit between a label and its side without changing the meaning.
_FILL = (
    r"(?:(?:is|lies|sits|was|are|stands|appears|located|drawn|placed|shown|labelled|"
    r"labeled|marked|positioned|written|to|on|the|its|at|far|left|right|above|below|"
    r"side|bank|of|not|isn't|n't|est|se|trouve|situe|situé|située|dessiné|dessinée|"
    r"placé|placée|pas|ne|n['\u2019])" + _SEP + "){0,6}"
)


def _side(groups: tuple[str | None, ...]) -> str:
    word = next(g for g in groups if g)
    return word if word in _OPPOSITE else _FR[word]


def statements(text: str, names: tuple[str, str]) -> list[tuple[str, str]]:
    """Return (label, side) pairs the text asserts about the drawing, in reading order."""
    found: list[tuple[int, str, str]] = []
    low = " ".join(text.lower().split())
    for name in names:
        n = re.escape(name)
        forward = re.compile(rf"\b{n}\b{_SEP}({_FILL}){_SIDE_ANY}", re.IGNORECASE)
        for m in forward.finditer(low):
            negated = re.search(r"\b(?:not|isn't|n't|pas|ne)\b|n['\u2019]", m.group(1)) is not None
            side = _side(m.groups()[1:])
            found.append((m.start(), name, _OPPOSITE[side] if negated else side))
        # Reordered: "East of the river is the clinic", "à l'est se trouve l'école".
        backward = re.compile(
            rf"{_SIDE_ANY}\s+(?:(?:of|from|de|du|des) (?:the |la |le |l['\u2019])?[\w-]+\s+)?"
            rf"(?:is|lies|sits|stands|se trouve|se situe|est)\s+(?:the |le |la |l['\u2019])?{n}\b",
            re.IGNORECASE,
        )
        for m in backward.finditer(low):
            found.append((m.start(), name, _side(m.groups())))
    return [(name, side) for _, name, side in sorted(found)]


def conflict(rule: str, evidence: str, sides: str | None, awarded: bool) -> bool:
    """A disagreement requests review. This function cannot award or deduct a mark."""
    spec = pair(rule)
    if spec is None:
        return False
    a, first, b, last = spec
    if sides is None or sides not in (
        first + "_" + last,
        last + "_" + first,
        first + "_" + first,
        last + "_" + last,
    ):
        return True
    if awarded != (sides == first + "_" + last):
        return True
    side_a, side_b = sides.split("_")
    expected = {a: side_a, b: side_b}
    observed: list[tuple[str, str]] = []
    requested = False
    for clause in _CLAUSE.split(evidence):
        cue = _REQUEST.search(clause)
        report = clause[: cue.start()] if cue else clause
        requested = requested or cue is not None
        if _HEDGE.search(report) and any(
            re.search(rf"\b{re.escape(x)}\b", report, re.IGNORECASE) for x in (a, b)
        ):
            return True
        observed.extend(statements(report, (a, b)))
    # Any reported position that differs from the structured one is a contradiction.
    if any(expected[name] != side for name, side in observed):
        return True
    # A quoted requirement is only discounted after BOTH actual sides are reported.
    return requested and {name for name, _ in observed} != {a, b}


def dense_patch(raw: bytes) -> bool:
    """Detect a broad solid overwriting patch. Only used to veto apparent absence."""
    with Image.open(io.BytesIO(raw)) as src:
        gray = src.convert("L")
    if min(gray.size) < 48:
        return False
    mask = gray.point(lambda v: 255 if v < 115 else 0)
    # Two offset grids guard against a patch straddling tile boundaries.
    size = max(8, min(mask.size) // 14)
    for start in (0, size // 2):
        w, h = (mask.width - start) // size, (mask.height - start) // size
        cells = mask.crop((start, start, start + w * size, start + h * size)).resize(
            (w, h), Image.Resampling.BOX
        )
        values = cells.tobytes()
        for y in range(h - 1):
            for x in range(w - 1):
                if all(values[yy * w + xx] > 200 for yy in (y, y + 1) for xx in (x, x + 1)):
                    return True
    return False
