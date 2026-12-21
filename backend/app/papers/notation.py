# ruff: noqa: RUF001, RUF002 - the notation table holds the real symbols
"""A small notation typesetter for printed question papers (D-077). Plain text in, ReportLab
drawing out, with no extra dependency.

Teachers type ordinary text with a few marks, which the builder's symbol bar also inserts:

- ``H_2O``, ``x_{n+1}``: subscript (one run of digits or one character, or a ``{group}``)
- ``x^2``, ``Na^+``, ``SO_4^{2-}``, ``Ca^2+``: superscript (digits with an optional sign)
- ``{a/b}``: a stacked fraction; ``sqrt(x+1)``: a square root with its bar
- ``->`` → ``<=>`` ⇌ ``<=`` ≤ ``>=`` ≥ ``!=`` ≠ ``+-`` ± ``\\times`` × ``\\div`` ÷ ``\\deg`` °
- ``\\alpha`` ``\\beta`` ``\\gamma`` ``\\Delta`` ``\\delta`` ``\\theta`` ``\\lambda`` ``\\mu``
  ``\\pi`` ``\\sigma`` ``\\Omega`` ``\\omega`` ``\\rho``: Greek letters
- ``**bold**``; ``\\_`` ``\\^`` ``\\{`` ``\\*`` print the character itself.
"""

from dataclasses import dataclass, field
from typing import Literal

from reportlab.pdfgen.canvas import Canvas

from app.exports import fonts

SYMBOLS = {
    "<=>": "⇌",
    "->": "→",
    "<=": "≤",
    ">=": "≥",
    "!=": "≠",
    "+-": "±",
}
COMMANDS = {
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "Delta": "Δ",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "Sigma": "Σ",
    "omega": "ω",
    "Omega": "Ω",
    "times": "×",
    "div": "÷",
    "deg": "°",
    "approx": "≈",
    "infty": "∞",
}
SCRIPT_SCALE = 0.7
FRACTION_SCALE = 0.85
SUB_RISE = -0.22
SUP_RISE = 0.38


@dataclass
class Atom:
    kind: Literal["text", "space", "frac", "sqrt"]
    text: str = ""
    bold: bool = False
    scale: float = 1.0
    rise: float = 0.0  # in em of the base size
    num: list["Atom"] = field(default_factory=list)
    den: list["Atom"] = field(default_factory=list)


def _group(text: str, start: int, open_char: str, close_char: str) -> tuple[str, int]:
    """Content of a balanced group whose opening character is at ``start``; returns the content
    and the index after the closing character (end of text when unbalanced)."""
    depth, index = 0, start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == open_char:
            depth += 1
        elif char == close_char:
            depth -= 1
            if depth == 0:
                return text[start + 1 : index], index + 1
        index += 1
    return text[start + 1 :], len(text)


def _top_level_slash(text: str) -> int:
    depth = 0
    for index, char in enumerate(text):
        if char in "{(":
            depth += 1
        elif char in "})":
            depth -= 1
        elif char == "/" and depth == 0 and (index == 0 or text[index - 1] != "\\"):
            return index
    return -1


def _script_token(text: str, start: int, superscript: bool) -> tuple[str, int]:
    if start >= len(text):
        return "", start
    if text[start] == "{":
        return _group(text, start, "{", "}")
    end = start
    while end < len(text) and text[end].isdigit():
        end += 1
    if superscript and end < len(text) and text[end] in "+-":
        end += 1
    if end == start:
        end = start + 1
    return text[start:end], end


def parse(text: str, bold: bool = False) -> list[Atom]:
    """Parse one line of markup into atoms (spaces are their own atoms, for wrapping)."""
    for plain, symbol in SYMBOLS.items():
        text = text.replace(plain, symbol)
    atoms: list[Atom] = []

    def add_text(chunk: str) -> None:
        for char in chunk:
            if char == " ":
                atoms.append(Atom("space"))
            elif (
                atoms
                and atoms[-1].kind == "text"
                and atoms[-1].bold == bold
                and (atoms[-1].scale == 1.0 and atoms[-1].rise == 0.0)
            ):
                atoms[-1].text += char
            else:
                atoms.append(Atom("text", char, bold))

    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            end = index + 1
            while end < len(text) and text[end].isalpha():
                end += 1
            name = text[index + 1 : end]
            # The longest known command at the start, so "\\degC" prints "°C".
            known = next((name[:n] for n in range(len(name), 0, -1) if name[:n] in COMMANDS), "")
            if known:
                add_text(COMMANDS[known])
                index += 1 + len(known)
            else:
                add_text(text[index + 1])
                index += 2
            continue
        if text.startswith("**", index):
            bold = not bold
            index += 2
            continue
        if char in "_^":
            superscript = char == "^"
            content, index = _script_token(text, index + 1, superscript)
            for atom in parse(content, bold):
                if atom.kind == "space":
                    atom = Atom("text", " ", bold)
                atom.scale *= SCRIPT_SCALE
                atom.rise = (SUP_RISE if superscript else SUB_RISE) + atom.rise * SCRIPT_SCALE
                atoms.append(atom)
            continue
        if char == "{":
            content, index = _group(text, index, "{", "}")
            slash = _top_level_slash(content)
            if slash >= 0:
                atoms.append(
                    Atom(
                        "frac",
                        bold=bold,
                        num=parse(content[:slash].strip(), bold),
                        den=parse(content[slash + 1 :].strip(), bold),
                    )
                )
            else:
                atoms.extend(parse(content, bold))
            continue
        if text.startswith("sqrt(", index):
            content, index = _group(text, index + 4, "(", ")")
            atoms.append(Atom("sqrt", bold=bold, num=parse(content, bold)))
            continue
        add_text(char)
        index += 1
    return atoms


def _font(atom: Atom) -> str:
    return fonts.BOLD if atom.bold else fonts.REGULAR


def width(atoms: list[Atom], size: float) -> float:
    total = 0.0
    for atom in atoms:
        if atom.kind == "space":
            total += size * 0.28
        elif atom.kind == "text":
            total += fonts.text_width(atom.text, _font(atom), size * atom.scale)
        elif atom.kind == "frac":
            inner = size * FRACTION_SCALE
            total += max(width(atom.num, inner), width(atom.den, inner)) + size * 0.3
        else:
            total += width(atom.num, size) + size * 0.75
    return total


def extent(atoms: list[Atom], size: float) -> tuple[float, float]:
    """Height above and depth below the baseline, in points."""
    ascent, descent = size * 0.78, size * 0.24
    for atom in atoms:
        if atom.kind == "text":
            ascent = max(ascent, size * (atom.rise + 0.75 * atom.scale))
            descent = max(descent, size * (0.24 * atom.scale - atom.rise))
        elif atom.kind == "frac":
            inner = size * FRACTION_SCALE
            num_ascent, num_descent = extent(atom.num, inner)
            den_ascent, den_descent = extent(atom.den, inner)
            ascent = max(ascent, size * 0.32 + num_descent + num_ascent + size * 0.08)
            descent = max(descent, den_ascent + den_descent - size * 0.32 + size * 0.08)
        elif atom.kind == "sqrt":
            inner_ascent, inner_descent = extent(atom.num, size)
            ascent = max(ascent, inner_ascent + size * 0.18)
            descent = max(descent, inner_descent)
    return ascent, descent


def draw(canvas: Canvas, x: float, y: float, atoms: list[Atom], size: float) -> float:
    """Draw atoms with their baseline at ``y``; returns the x after them."""
    for atom in atoms:
        if atom.kind == "space":
            x += size * 0.28
        elif atom.kind == "text":
            x = fonts.draw(
                canvas, x, y + atom.rise * size, atom.text, _font(atom), size * atom.scale
            )
        elif atom.kind == "frac":
            inner = size * FRACTION_SCALE
            num_width, den_width = width(atom.num, inner), width(atom.den, inner)
            box = max(num_width, den_width) + size * 0.3
            axis = y + size * 0.32
            _, num_descent = extent(atom.num, inner)
            den_ascent, _ = extent(atom.den, inner)
            draw(
                canvas, x + (box - num_width) / 2, axis + num_descent + size * 0.06, atom.num, inner
            )
            draw(
                canvas, x + (box - den_width) / 2, axis - den_ascent - size * 0.06, atom.den, inner
            )
            canvas.saveState()
            canvas.setLineWidth(max(0.5, size * 0.05))
            canvas.line(x + size * 0.08, axis, x + box - size * 0.08, axis)
            canvas.restoreState()
            x += box
        else:
            inner_ascent, inner_descent = extent(atom.num, size)
            top = y + inner_ascent + size * 0.1
            bottom = y - inner_descent
            canvas.saveState()
            canvas.setLineWidth(max(0.5, size * 0.055))
            canvas.setLineJoin(1)
            path = canvas.beginPath()
            path.moveTo(x + size * 0.05, y + size * 0.28)
            path.lineTo(x + size * 0.2, y + size * 0.36)
            path.lineTo(x + size * 0.38, bottom)
            path.lineTo(x + size * 0.62, top)
            path.lineTo(x + size * 0.68 + width(atom.num, size) + size * 0.04, top)
            canvas.drawPath(path, stroke=1, fill=0)
            canvas.restoreState()
            x = draw(canvas, x + size * 0.68, y, atom.num, size) + size * 0.07
    return x


@dataclass(frozen=True)
class Line:
    atoms: list[Atom]
    ascent: float
    descent: float


def layout(text: str, size: float, max_width: float, bold: bool = False) -> list[Line]:
    """Wrap ``text`` (newlines start new lines) to ``max_width`` points."""
    lines: list[Line] = []
    for paragraph in text.split("\n"):
        atoms = parse(paragraph, bold)
        words: list[list[Atom]] = []
        current: list[Atom] = []
        for atom in atoms:
            if atom.kind == "space":
                if current:
                    words.append(current)
                current = []
            else:
                current.append(atom)
        if current:
            words.append(current)
        line: list[Atom] = []
        for word in words:
            candidate = [*line, Atom("space"), *word] if line else list(word)
            if line and width(candidate, size) > max_width:
                lines.append(Line(line, *extent(line, size)))
                line = list(word)
            else:
                line = candidate
        lines.append(Line(line, *extent(line, size)))
    return lines


def line_height(line: Line, size: float) -> float:
    return max(size * 1.4, line.ascent + line.descent + size * 0.35)


def block_height(lines: list[Line], size: float) -> float:
    return sum(line_height(line, size) for line in lines)


def draw_block(canvas: Canvas, x: float, top: float, lines: list[Line], size: float) -> float:
    """Draw wrapped lines from ``top`` (PDF points, y up); returns the y below the block."""
    y = top
    for line in lines:
        height = line_height(line, size)
        extra = height - (line.ascent + line.descent)
        baseline = y - extra / 2 - line.ascent
        draw(canvas, x, baseline, line.atoms, size)
        y -= height
    return y
