"""v10.1 G-D02-2: the backs of single-sided sheets.

A scanned face with no code that directly follows a decoded issued sheet in the same upload
is that sheet's reverse. It is routed to the sheet's exam, never left unrouted for an
administrator. It is a *verified blank* only when the sheet is single sided (a spare or
continuation sheet) and a sensitive ink check finds nothing, faint marks included. Every
other case (a coded duplex face whose codes failed, writing, faint pencil, damage, a shadow)
is held for the exam's teacher. The original image is always kept; nothing is deleted. A
teacher's decision is a reversible disposition with an audit record.
"""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from app.db.models import AnswerSheet, IntakePage, User
from app.services import audit

VERIFIED_BLANK = "verified_blank"
TEACHER_BLANK = "teacher_blank"
BLANK_REASON = "blank_reverse"
CHECK_REASON = "reverse_check"

MARGIN = 0.04  # scanner edges and shadows of the page border are excluded
DARK = 200  # any pixel this dark is ink
FAINT = 240  # faint pencil or a light mark
MAX_DARK = 4  # isolated dust specks at most (about 0.03 mm2 at 200 dpi)
MAX_FAINT = 30  # sensor noise at most: a faint 5 mm pencil stroke at 200 dpi exceeds it


@dataclass(frozen=True)
class Ink:
    dark: int
    faint: int

    @property
    def blank(self) -> bool:
        return self.dark <= MAX_DARK and self.faint <= MAX_FAINT


def measure(path: Path) -> Ink:
    """Raw pixels at the stored resolution. No smoothing or downscaling, which would dilute a
    faint one-pixel pencil stroke into the paper colour."""
    with Image.open(path) as raw:
        image = raw.convert("L")
    w, h = image.size
    inner = image.crop(
        (round(w * MARGIN), round(h * MARGIN), round(w * (1 - MARGIN)), round(h * (1 - MARGIN)))
    )
    histogram = inner.histogram()
    return Ink(dark=sum(histogram[:DARK]), faint=sum(histogram[DARK:FAINT]))


def classify(
    db: Session, item: IntakePage, front: IntakePage, sheet: AnswerSheet, data_dir: Path
) -> None:
    """Route the reverse to the front's exam; verify a blank or hold it for the teacher."""
    item.reverse_of_id = front.id
    item.exam_id = sheet.exam_id
    ink = measure(data_dir / item.image_path)
    if sheet.spare and ink.blank:
        item.reason, item.disposition = BLANK_REASON, VERIFIED_BLANK
        audit.record(
            db,
            actor=None,
            entity_type="intake_page",
            entity_id=item.id,
            action="blank_reverse_verified",
            new_value={"reverse_of": front.id, "dark": ink.dark, "faint": ink.faint},
        )
        return
    item.reason = CHECK_REASON
    audit.record(
        db,
        actor=None,
        entity_type="intake_page",
        entity_id=item.id,
        action="reverse_held",
        new_value={
            "reverse_of": front.id,
            "single_sided": bool(sheet.spare),
            "dark": ink.dark,
            "faint": ink.faint,
        },
    )


def teacher_decision(db: Session, actor: User, item: IntakePage, blank: bool) -> None:
    """Exam-scoped, reversible: mark a held reverse blank, or take that back."""
    before = item.disposition
    if blank:
        item.disposition, item.reason = TEACHER_BLANK, BLANK_REASON
    else:
        item.disposition, item.reason = None, CHECK_REASON
    audit.record(
        db,
        actor=actor,
        entity_type="intake_page",
        entity_id=item.id,
        action="reverse_blank" if blank else "reverse_not_blank",
        old_value={"disposition": before},
        new_value={"disposition": item.disposition},
    )
