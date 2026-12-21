"""Translate corroborated crop observations into collision-checked page positions.

A location is advisory. Only Margin creates strokes. Unsupported locations use
the question margin, never an unrelated part of the student's work.
"""

import hashlib
import math
from dataclasses import replace
from typing import Any

from PIL import Image

from app.db.models import ErrorCategory, MarkDecision, PaperBox
from app.redpen.layout import Mark, PageLayout
from app.redpen.plotter import Point, Surface, shape
from app.services import vision
from app.services.box_reading import _mapping

SCALE = 6
HALF = {"tick": 2.25, "cross": 1.8}


def _paper(
    image: Image.Image, mapping: tuple[complex, complex], box: PaperBox, x: float, y: float
) -> Point:
    a, b = mapping
    z = b + a * complex(box.x_mm + box.width_mm * x, box.y_mm + box.height_mm * y)
    return 210 * z.real / image.width, 297 * z.imag / image.height


def _inside(
    image: Image.Image, mapping: tuple[complex, complex], box: PaperBox, x: float, y: float
) -> bool:
    a, b = mapping
    for dx in (-3.4, 3.4):
        for dy in (-3.4, 3.4):
            pos = (complex(image.width * (x + dx) / 210, image.height * (y + dy) / 297) - b) / a
            if not (
                box.x_mm < pos.real < box.x_mm + box.width_mm
                and box.y_mm < pos.imag < box.y_mm + box.height_mm
            ):
                return False
    return True


def _anchor(d: MarkDecision, mark: Mark) -> dict[str, Any] | None:
    trace = d.verification or {}
    target = trace.get("anchor")
    if (
        not isinstance(target, dict)
        or trace.get("status") != "verified"
        or d.confidence is None
        or d.confidence < 0.95
        or not d.evidence.strip()
        or d.proposed_half_marks is None
        or (d.final_half_marks is not None and d.final_half_marks != d.proposed_half_marks)
        or (d.final_category is not None and d.final_category != d.error_category)
        or d.error_category in (None, ErrorCategory.OMITTED, ErrorCategory.TRANSCRIPTION_UNCERTAIN)
        or (d.error_category == ErrorCategory.CORRECT) != (mark.kind == "tick")
        or target.get("region") != 1
        or type(target.get("limit")) is not int
        or not 512 <= target["limit"] <= 4000
        or not vision.valid_target([1, target.get("x"), target.get("y")])
    ):
        return None
    return target


def _near(
    surface: Surface,
    image: Image.Image,
    mapping: tuple[complex, complex],
    box: PaperBox,
    kind: str,
    centre: Point,
) -> Point | None:
    x, y = centre
    # Reject a blank target. Printed features can still resemble student ink.
    u, v = round(x * SCALE), round(y * SCALE)
    if surface.ink.crop((u - 10, v - 10, u + 11, v + 11)).histogram()[255] < 5:
        return None
    # Prefer the right of the feature and then the closest clear gap around it.
    for distance in (3.8, 4.8, 5.8, 6.8, 8, 9.5):
        for angle in (0, -45, -90, 45, 90, 180, -135, 135, -22, 22, -68, 68):
            rad = math.radians(angle)
            xt, yt = x + distance * math.cos(rad), y + distance * math.sin(rad)
            if _inside(image, mapping, box, xt, yt) and surface.reserve(shape(kind, "", xt, yt)):
                return xt, yt
    return None


def margin(
    surface: Surface, kind: str, left: float, top: float, bottom: float, score_y: float
) -> Point | None:
    # A separate, ordered key below or above the score. Never infer a wrong word here.
    columns = [x for x in (8, 15, 22, 29) if x + 3.5 < left]
    for y in (
        score_y + 7,
        score_y + 14,
        score_y - 7,
        score_y - 14,
        *range(math.ceil(top + 3), math.floor(bottom - 2), 3),
    ):
        if top + 2.5 <= y <= bottom - 2.5:
            for x in columns:
                if surface.reserve(shape(kind, "", x, y)):
                    return x, y
    return None


def position(
    image: Image.Image,
    layout: PageLayout,
    boxes: list[PaperBox],
    token: str,
    decisions: dict[tuple[int, int], MarkDecision],
    sid: int,
) -> None:
    """Shared by teacher review, marked PDFs and the virtual machine."""
    if not layout.placed or abs(image.height / image.width - 297 / 210) >= 0.095:
        return
    candidates = {
        pid: d for (script, pid), d in decisions.items() if script == sid and d.verification
    }
    if not candidates:
        return
    mapping = _mapping(image, {token})
    if not mapping or not mapping[0]:
        layout.placed = False
        return
    surface = Surface(image)
    scores = {m.question_id: m for m in layout.marks if m.kind == "score"}
    for m in layout.marks:
        if m.point_id in candidates and m.kind in HALF:
            continue
        x, y = m.x * 210, m.y * 297
        if m.kind == "score":
            surface.used.append((x - 4 * len(m.text) - 3, y - 4, x + 2, y + 4))
        elif m.kind == "comment":
            surface.used.append((x - 1, y - 6, x + m.width * 210 + 1, y + 6))
        elif m.kind != "total":
            surface.used.append((x - 1, y - 5, x + max(8, m.size * 297 * 2), y + 5))
    hashes: dict[tuple[int, int], str] = {}
    for box in boxes:
        qid = box.question_id
        left, top = _paper(image, mapping, box, 0, 0)
        bottom = _paper(image, mapping, box, 0, 1)[1]
        score = scores.get(qid)
        y = score.y * 297 if score else top + 3
        if not (top - 5 <= y <= bottom + 5 and 35 <= top < bottom <= 278 and 12 <= left <= 48):
            layout.placed = False
            return
        for i, m in enumerate(layout.marks):
            if m.question_id != qid or m.point_id not in candidates or m.kind not in HALF:
                continue
            d = candidates[m.point_id]
            target = _anchor(d, m)
            pos = None
            if target:
                key = (qid, target["limit"])
                if key not in hashes:
                    crop = vision.crop_box(image, mapping, box)
                    hashes[key] = (
                        hashlib.sha256(vision._jpeg(crop, key[1])).hexdigest() if crop else ""
                    )
                if hashes[key] == target.get("crop"):
                    centre = _paper(image, mapping, box, target["x"] / 1000, target["y"] / 1000)
                    pos = _near(surface, image, mapping, box, m.kind, centre)
            aligned = bool(pos)
            if not pos:
                pos = margin(surface, m.kind, left, top, bottom, y)
            if not pos:
                layout.placed = False
                return
            layout.marks[i] = replace(
                m,
                x=(pos[0] - HALF[m.kind]) / 210,
                y=pos[1] / 297,
                size=(4.8 if m.kind == "tick" else 6) / 297,
                evidence_aligned=aligned,
                placement="detail" if aligned else "margin",
            )
