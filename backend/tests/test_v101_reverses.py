"""v10.1 G-D02-2: blank backs of single-sided sheets.

Real app, issued paper, scan inbox and worker; the provider transports are simulated as in
test_v101_continuation. A continuation sheet is printed on one side: its back has no code.
"""

import io
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.config import Settings
from app.db.models import AuditEvent, IntakePage, ScriptStatus
from app.services import reverses
from tests.conftest import World
from tests.factories import ApiUser, Factory
from tests.scan_builder import ScanBuilder
from tests.test_v101_continuation import ONE, TWO, World101

Back = Callable[[Image.Image], None]


def _blank(_: Image.Image) -> None:
    pass


def _faint(image: Image.Image) -> None:
    mm = image.width / 210
    # A faint, thin pencil stroke of 6 mm: easy to miss, never to be dropped.
    ImageDraw.Draw(image).line(
        (60 * mm, 150 * mm, 66 * mm, 150 * mm), fill=(222, 222, 222), width=1
    )


def _written(image: Image.Image) -> None:
    mm = image.width / 210
    draw = ImageDraw.Draw(image)
    for row in range(6):
        y = (60 + 9 * row) * mm
        draw.line((20 * mm, y, 150 * mm, y + 2 * mm), fill=(60, 60, 60), width=3)


class Reverse101(World101):
    def pile_with_back(self, back: Back) -> bytes:
        pile = ScanBuilder()
        for image in self.pages:
            name, number = self.face(image)
            if number == 0:
                mm = image.width / 210
                ImageDraw.Draw(image).rectangle(
                    (30 * mm, 120 * mm, 170 * mm, 240 * mm), fill="black"
                )
                pile.add(image)
                reverse = Image.new("RGB", image.size, "white")
                back(reverse)
                pile.add(reverse)  # the back follows its front, as a duplex scanner gives it
                continue
            if name not in {ONE, TWO}:
                continue
            draw = ImageDraw.Draw(image)
            if name == ONE:  # the same writing as World101.pile: ONE continues the last answer
                mm = image.width / 210
                y = 50 * mm
                while y < 262 * mm:
                    draw.line((15 * mm, y, 175 * mm, y), fill=(110, 110, 110), width=round(mm))
                    y += 2 * mm
            draw.line((250, 540, 430, 580, 500, 470), fill="blue", width=6)
            pile.add(image)
        return pile.build()

    def back(self) -> IntakePage:
        with self.app.state.sessionmaker() as db:
            item: IntakePage = db.scalars(
                select(IntakePage).where(IntakePage.reverse_of_id.is_not(None))
            ).one()
            db.expunge(item)
            return item


@pytest.fixture
def r101(app: FastAPI, world: World, factory: Factory, tmp_path: Path) -> Reverse101:
    return Reverse101(app, world, factory, tmp_path)


def test_blank_back_is_verified_retained_and_needs_nobody(
    r101: Reverse101, settings: Settings
) -> None:
    r101.name_read = ONE
    cloud = r101.run(settings, r101.pile_with_back(_blank), "stack.pdf")
    back = r101.back()
    assert (back.disposition, back.reason) == (reverses.VERIFIED_BLANK, reverses.BLANK_REASON)
    assert back.exam_id == r101.exam_id
    assert not back.discarded
    assert back.page_id is None
    assert (cloud.data_dir / back.image_path).is_file()  # the original is kept
    with r101.app.state.sessionmaker() as db:
        assert db.scalar(
            select(AuditEvent).where(
                AuditEvent.entity_id == back.id, AuditEvent.action == "blank_reverse_verified"
            )
        )
    one, _ = r101.script(ONE)
    assert one.status == ScriptStatus.CONFIRMED  # a correct script never stalls on its back
    listed = r101.alice.get("/api/intake").json()["pages"]
    assert back.id not in [p["id"] for p in listed]
    resolved = r101.alice.get("/api/intake?resolved=true").json()["pages"]
    assert [(p["id"], p["disposition"]) for p in resolved] == [(back.id, "verified_blank")]


@pytest.mark.parametrize("marks", [_faint, _written], ids=["faint", "written"])
def test_a_marked_back_is_held_for_the_exams_teacher_never_called_blank(
    r101: Reverse101, settings: Settings, marks: Back
) -> None:
    r101.name_read = ONE
    r101.run(settings, r101.pile_with_back(marks), "stack.pdf")
    back = r101.back()
    assert (back.disposition, back.reason) == (None, reverses.CHECK_REASON)
    assert back.exam_id == r101.exam_id
    # The exam's teacher sees it; no administrator is needed.
    listed = r101.alice.get("/api/intake").json()["pages"]
    assert [p["reason"] for p in listed if p["id"] == back.id] == [reverses.CHECK_REASON]
    assert r101.alice.get(r101.base + "/stack").json()["reverse_checks"] == 1


def test_the_teachers_decision_is_exam_scoped_reversible_and_audited(
    r101: Reverse101, settings: Settings, app: FastAPI
) -> None:
    r101.name_read = ONE
    r101.run(settings, r101.pile_with_back(_faint), "stack.pdf")
    back = r101.back()
    path = f"/api/intake/{back.id}/blank"
    assert ApiUser(app, "bruno").post(path, json={"blank": True}).status_code == 404
    assert r101.alice.post(path, json={"blank": True}).status_code == 204
    assert r101.back().disposition == reverses.TEACHER_BLANK
    assert r101.alice.get(r101.base + "/stack").json()["reverse_checks"] == 0
    assert r101.alice.post(path, json={"blank": False}).status_code == 204
    again = r101.back()
    assert (again.disposition, again.reason, again.discarded) == (None, "reverse_check", False)
    with r101.app.state.sessionmaker() as db:
        actions = list(
            db.scalars(
                select(AuditEvent.action)
                .where(AuditEvent.entity_id == back.id, AuditEvent.entity_type == "intake_page")
                .order_by(AuditEvent.id)
            )
        )
    assert actions == ["reverse_held", "reverse_blank", "reverse_not_blank"]
    # Never on a coded issued face: only a face recorded as a reverse can be decided.
    with r101.app.state.sessionmaker() as db:
        front = db.get_one(IntakePage, back.reverse_of_id)
    assert r101.alice.post(f"/api/intake/{front.id}/blank", json={"blank": True}).status_code == 404


@pytest.mark.parametrize(
    ("draw", "blank"),
    [
        (lambda d, mm: None, True),
        (lambda d, mm: d.point((100 * mm, 100 * mm), fill=(90, 90, 90)), True),  # one speck
        (
            lambda d, mm: d.line((40 * mm, 80 * mm, 45 * mm, 80 * mm), fill=(225,) * 3, width=1),
            False,
        ),
        (
            lambda d, mm: d.line((40 * mm, 80 * mm, 41 * mm, 81 * mm), fill=(30,) * 3, width=2),
            False,
        ),
    ],
    ids=["white", "speck", "faint_5mm", "dark_dot"],
)
def test_the_ink_check_keeps_faint_marks(tmp_path: Path, draw: object, blank: bool) -> None:
    mm = 200 / 25.4
    image = Image.new("RGB", (round(210 * mm), round(297 * mm)), "white")
    draw(ImageDraw.Draw(image), mm)  # type: ignore[operator]
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)  # as the scan renderer stores pages
    path = tmp_path / "face.jpg"
    path.write_bytes(buffer.getvalue())
    assert reverses.measure(path).blank is blank
