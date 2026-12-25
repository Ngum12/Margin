"""Who wrote a photocopied question-paper page (D-077).

The student writes their permanent candidate number (with its check digit) and their name in
the page's header. The local model reads that strip only; the decision is made here, locally:

A unique checked number identifies an eligible candidate. A missing, unclear or reordered
name does not block it. A clearly identified different candidate is an identity conflict.
An invalid or missing number never allows automatic assignment, even with a matching name.

Nothing here is ever sent anywhere but the configured local model server, and the strip is
never part of what the marking model sees (it is masked, services.answer_sheets).
"""

import io
import logging
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import zxingcpp
from PIL import Image
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.factory import ollama_client
from app.ai.ollama import resolve_model
from app.ai.prompts import load_prompt
from app.ai.types import ModelOutputInvalidError
from app.config import Settings
from app.db.models import (
    AnswerSheet,
    Exam,
    IntakePage,
    Page,
    PageState,
    Student,
    Upload,
)
from app.errors import ConflictError
from app.papers.layout import DIGIT_BOX_X, HEADER_MM, PAGE_H, PAGE_W, TOP_QR
from app.services import audit, budget
from app.services.roster import eligible_student, exam_students
from app.sheets.candidate import parse_candidate
from app.sheets.tokens import parse_payload

logger = logging.getLogger(__name__)

NAME_AGREES = 0.6
NAME_SUGGESTS = 0.7
NAME_MARGIN = 0.1


class CandidateRead(BaseModel):
    candidate_number: str = Field(default="", max_length=40)
    name: str = Field(default="", max_length=200)


@dataclass(frozen=True)
class Decision:
    student_id: int | None  # set only when the page may be placed with this student
    suggested_id: int | None  # a suggestion for the teacher
    note: str  # matched | number_only | empty | malformed | bad_check | unknown_number |
    # name_mismatch | name_unclear | name_only | unreadable


def _similarity(a: str, b: str) -> float:
    a, b = " ".join(a.casefold().split()), " ".join(b.casefold().split())
    if not a or not b:
        return 0.0
    direct = SequenceMatcher(None, a, b).ratio()
    # Names are written in either order ("Ngum Daniel" / "Daniel Ngum").
    swapped = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split())))
    return max(direct, swapped.ratio())


def _by_name(name: str, students: list[Student]) -> int | None:
    ranked = sorted(
        ((_similarity(name, s.display_name or ""), s.id) for s in students if s.display_name),
        reverse=True,
    )
    if (
        ranked
        and ranked[0][0] >= NAME_SUGGESTS
        and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= NAME_MARGIN)
    ):
        return ranked[0][1]
    return None


def decide(db: Session, exam: Exam, number_text: str, name_text: str) -> Decision:
    """Pure decision from what was read; see the module docstring."""
    students = [s for s in exam_students(db, exam) if eligible_student(exam, s)]
    name = name_text.strip()
    parsed = parse_candidate(number_text)
    if parsed.number is None:
        if "?" in number_text:
            return Decision(None, _by_name(name, students) if name else None, "unreadable")
        suggestion = _by_name(name, students) if name else None
        return Decision(None, suggestion, parsed.problem.value if parsed.problem else "unreadable")
    student = next((s for s in students if s.candidate_number == parsed.number), None)
    if student is None:
        suggestion = _by_name(name, students) if name else None
        return Decision(None, suggestion, "unknown_number")

    score = _similarity(name, student.display_name or "")
    other = _by_name(name, students)
    if other is not None and other != student.id:
        return Decision(None, None, "name_mismatch")
    if score >= NAME_AGREES:
        return Decision(student.id, student.id, "matched")
    return Decision(student.id, student.id, "number_only")


def _header_region(upright: Image.Image, token: str | None) -> tuple[int, int, int, int]:
    """Use the issued upper QR as a local anchor, even with a border around the page.

    Photos can be curved. Do not extrapolate the skew of the left corner across the
    whole sheet. Pad the vertical range and keep the original image unchanged.
    """
    w, h = upright.size
    # Fallback for flat scans where only the lower code survives.
    fallback = (round(w * 0.42), 0, w, round(h * (HEADER_MM + 5) / PAGE_H))
    if token is None:
        return fallback
    anchors = []
    for code in zxingcpp.read_barcodes(
        upright, formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
    ):
        if parse_payload(code.text).token != token:
            continue
        pos = code.position
        corners = (pos.top_left, pos.top_right, pos.bottom_left, pos.bottom_right)
        x = sum(pt.x for pt in corners) / 4
        y = sum(pt.y for pt in corners) / 4
        if 0 < x < 0.4 * w and 0 < y < 0.35 * h:
            anchors.append((x, y))
    if len(anchors) != 1:
        return fallback
    x, y = anchors[0]
    x0, y0, size = TOP_QR
    # Conservative margins around the printed boxes and name. Use image dimensions
    # for scale to allow perspective and avoid depending on the QR quiet zone.
    left = min(w * 0.46, x + (DIGIT_BOX_X - x0 - size / 2 - 24) * w / PAGE_W)
    top = max(0.0, y - (y0 + size / 2 + 10) * h / PAGE_H)
    bottom = min(h, y + (HEADER_MM - y0 - size / 2 + 2) * h / PAGE_H)
    return round(left), round(top), w, round(bottom)


def header_strip(image_path: Path, rotation: int, token: str | None = None) -> bytes:
    """The exact upright field image used for both teacher preview and recognition."""
    with Image.open(image_path) as source:
        upright = source.convert("RGB").rotate(-rotation, expand=True)
        strip = upright.crop(_header_region(upright, token))
        strip.thumbnail((1600, 600))
        buffer = io.BytesIO()
        strip.save(buffer, "PNG")
    return buffer.getvalue()


def read_strip(
    settings: Settings, image_path: Path, rotation: int, token: str | None = None
) -> tuple[CandidateRead, str]:
    """Ask the local model to read the strip. Returns what it read and "model@version#prompt"."""
    client = ollama_client(settings)
    model = resolve_model(client, settings.reader_model)
    prompt = load_prompt("candidate_read")
    with budget.call(purpose="candidate_read"):
        raw = client.chat_json(
            model.name,
            prompt.render(),
            CandidateRead.model_json_schema(),
            images=[header_strip(image_path, rotation, token)],
        )
    try:
        read = CandidateRead.model_validate_json(raw)
    except ValidationError:
        raise ModelOutputInvalidError("invalid_candidate_output") from None
    return read, f"{model.name}@{model.version}#{prompt.version}"[:100]


def identify(factory: sessionmaker[Session], settings: Settings, payload: dict[str, Any]) -> None:
    """Worker job: read one master page's strip and place or suggest. Idempotent."""
    if settings.ai_backend == "mock":
        return  # Never invent an identity in demonstrations: the teacher assigns.
    if "intake_page_id" in payload:
        _identify_intake(factory, settings, int(payload["intake_page_id"]))
    elif "page_id" in payload:
        _identify_page(
            factory, settings, int(payload["page_id"]), review_only=bool(payload.get("review_only"))
        )


def _record(db: Session, entity: str, entity_id: int, model: str, decision: Decision) -> None:
    audit.record(
        db,
        actor=None,
        entity_type=entity,
        entity_id=entity_id,
        action="read_candidate",
        new_value={
            "model": model,
            "note": decision.note,
            "suggested_student_id": decision.suggested_id,
            "placed": decision.student_id is not None,
        },
    )


def _identify_intake(factory: sessionmaker[Session], settings: Settings, item_id: int) -> None:
    from app.services import scan_inbox

    with factory() as db:
        item = db.get(IntakePage, item_id)
        if not item or item.page_id or item.discarded or item.identification_model:
            return
        sheet = db.get(AnswerSheet, item.answer_sheet_id) if item.answer_sheet_id else None
        exam = db.get(Exam, item.exam_id) if item.exam_id else None
        if sheet is None or sheet.layout != "master" or exam is None:
            return
        image = settings.data_dir / item.image_path
        rotation = item.rotation
        token = sheet.token
        original_sheet = sheet.id
    read, model = read_strip(settings, image, rotation, token)
    with factory() as db:
        item = db.get_one(IntakePage, item_id)
        if item.page_id or item.discarded or item.identification_model:
            return
        if (
            item.answer_sheet_id != original_sheet
            or item.rotation != rotation
            or settings.data_dir / item.image_path != image
        ):
            return
        exam = db.get_one(Exam, item.exam_id)
        decision = decide(db, exam, read.candidate_number, read.name)
        item.identification_model = model
        item.suggested_student_id = decision.suggested_id
        item.identification_note = decision.note
        if decision.student_id is not None:
            student = db.get_one(Student, decision.student_id)
            try:
                scan_inbox.place_master(db, item, exam, student)
            except ConflictError as exc:
                item.identification_note = exc.code.rsplit(".", 1)[-1][:40]
        _record(db, "intake_page", item.id, model, decision)
        if not item.page_id:
            # v10.1 (G-D02-1): a continuation whose student's answer is waiting for it.
            from app.services import continuation

            continuation.identified(db, item, settings)
        db.commit()


def _identify_page(
    factory: sessionmaker[Session], settings: Settings, page_id: int, *, review_only: bool = False
) -> None:
    from app.services import uploads

    with factory() as db:
        page = db.get(Page, page_id)
        if not page or page.state != PageState.UNASSIGNED or page.identification_model:
            return
        sheet = db.get(AnswerSheet, page.answer_sheet_id) if page.answer_sheet_id else None
        if sheet is None or sheet.layout != "master":
            return
        image = settings.data_dir / page.image_path
        rotation = page.effective_rotation
        token = sheet.token
        original_sheet = sheet.id
    read, model = read_strip(settings, image, rotation, token)
    with factory() as db:
        page = db.get_one(Page, page_id)
        if page.state != PageState.UNASSIGNED or page.identification_model:
            return
        if (
            page.answer_sheet_id != original_sheet
            or page.effective_rotation != rotation
            or settings.data_dir / page.image_path != image
        ):
            return
        upload = db.get_one(Upload, page.upload_id)
        exam = db.get_one(Exam, upload.exam_id)
        decision = decide(db, exam, read.candidate_number, read.name)
        if review_only and decision.student_id is not None:
            decision = Decision(None, decision.student_id, "confirm_match")
        page.identification_model = model
        page.suggested_student_id = decision.suggested_id
        page.identification_note = decision.note
        if decision.student_id is not None:
            student = db.get_one(Student, decision.student_id)
            try:
                uploads.place_master_page(db, page, exam, student)
            except ConflictError as exc:
                page.identification_note = exc.code.rsplit(".", 1)[-1][:40]
        _record(db, "page", page.id, model, decision)
        db.commit()


def match_summary(db: Session, exam_id: int) -> dict[str, int]:
    """Question-paper pages placed with a student, and pages that need the teacher."""
    sheets = select(AnswerSheet.id).where(
        AnswerSheet.exam_id == exam_id, AnswerSheet.layout.in_(("master", "paper"))
    )

    def count(query: Any) -> int:
        return int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)

    placed = count(
        select(Page.id).where(Page.answer_sheet_id.in_(sheets), Page.state == PageState.ASSIGNED)
    )
    waiting = count(
        select(Page.id).where(Page.answer_sheet_id.in_(sheets), Page.state == PageState.UNASSIGNED)
    ) + count(
        select(IntakePage.id).where(
            IntakePage.answer_sheet_id.in_(sheets),
            IntakePage.page_id.is_(None),
            IntakePage.discarded.is_(False),
        )
    )
    return {"matched": placed, "need_you": waiting}
