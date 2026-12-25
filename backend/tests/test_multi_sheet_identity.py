"""v10 multi-sheet regressions: pages join a student by the validated sheet identity printed on
them, never by stack order or by name. Synthetic sheets only."""

from pathlib import Path

from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from app.config import Settings
from app.db.models import AnswerSheet, IntakePage, Page, Script
from app.services import answer_sheets, scan_inbox
from tests.conftest import World
from tests.factories import ApiUser, Factory, make_ready_exam
from tests.scan_builder import ScanBuilder, render_pdf_pages


def _sheets(alice: ApiUser, exam_id: int, pages: int) -> list[Image.Image]:
    response = alice.post(
        f"/api/exams/{exam_id}/answer-sheets",
        json={"pages_per_student": pages, "spares": 0, "request_key": "m" * 24},
    )
    assert response.status_code == 201, response.text
    return render_pdf_pages(alice.get(response.json()["download_url"]).content)


def _ingest(
    app: FastAPI, world: World, settings: Settings, path: Path, images: list[Image.Image]
) -> None:
    builder = ScanBuilder()
    for image in images:
        builder.add(image)
    path.write_bytes(builder.build())
    with app.state.sessionmaker() as db:
        batch = scan_inbox.receive(db, world.school.id, path, settings)
        assert batch
        ident = batch.id
        db.commit()
    scan_inbox.process(app.state.sessionmaker, settings, ident)


def _owner_by_sheet(app: FastAPI) -> dict[int, int]:
    """page id -> the student whose sheet token the page carries."""
    with app.state.sessionmaker() as db:
        return {
            page.id: db.get_one(AnswerSheet, page.answer_sheet_id).student_id or -1
            for page in db.scalars(select(Page).where(Page.answer_sheet_id.is_not(None)))
        }


def test_a_same_name_pair_in_an_interleaved_stack_is_matched_by_sheet_identity(
    app: FastAPI, world: World, factory: Factory, settings: Settings, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    twin_a = factory.student(world.class_a, "AAAAAA", "Sam Doe")
    twin_b = factory.student(world.class_a, "BBBBBB", "Sam Doe")
    exam = make_ready_exam(alice, world.class_a.id)
    images = _sheets(alice, exam["id"], 2)
    assert len(images) == 4  # two sheets (sides) per student
    # The pile arrives interleaved and reversed: order and names say nothing.
    _ingest(
        app, world, settings, tmp_path / "pile.pdf", [images[3], images[0], images[2], images[1]]
    )
    owners = _owner_by_sheet(app)
    with app.state.sessionmaker() as db:
        for student in (twin_a, twin_b):
            script = db.scalar(
                select(Script).where(Script.exam_id == exam["id"], Script.student_id == student.id)
            )
            assert script is not None
            assert [p.position for p in script.pages] == [1, 2]
            assert {owners[p.id] for p in script.pages} == {student.id}
            assert answer_sheets.readiness(db, exam["id"], student.id) == ([], False)


def test_a_missing_reverse_holds_only_that_student(
    app: FastAPI, world: World, factory: Factory, settings: Settings, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    first = factory.student(world.class_a, "AAAAAA", "Student Alpha")
    second = factory.student(world.class_a, "BBBBBB", "Student Beta")
    exam = make_ready_exam(alice, world.class_a.id)
    images = _sheets(alice, exam["id"], 2)
    _ingest(app, world, settings, tmp_path / "pile.pdf", [images[0], images[2], images[3]])
    with app.state.sessionmaker() as db:
        assert answer_sheets.readiness(db, exam["id"], first.id) == ([2], False)
        # The other student continues.
        assert answer_sheets.readiness(db, exam["id"], second.id) == ([], False)


def test_a_rescan_never_replaces_or_doubles_a_page(
    app: FastAPI, world: World, factory: Factory, settings: Settings, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    student = factory.student(world.class_a, "AAAAAA", "Student Alpha")
    exam = make_ready_exam(alice, world.class_a.id)
    images = _sheets(alice, exam["id"], 2)
    _ingest(app, world, settings, tmp_path / "first.pdf", images[:2])
    with app.state.sessionmaker() as db:
        before = [(p.id, p.image_path) for p in db.scalars(select(Page).order_by(Page.id))]
    _ingest(app, world, settings, tmp_path / "again.pdf", [images[1]])
    with app.state.sessionmaker() as db:
        after = [(p.id, p.image_path) for p in db.scalars(select(Page).order_by(Page.id))]
        assert after == before
        duplicate = db.scalar(select(IntakePage).where(IntakePage.reason == "duplicate_page"))
        assert duplicate
        duplicate_id = duplicate.id
        # The rescan holds the student until the teacher decides about the extra copy.
        assert answer_sheets.readiness(db, exam["id"], student.id) == ([], True)
    assert alice.post(f"/api/intake/{duplicate_id}/discard").status_code == 204
    with app.state.sessionmaker() as db:
        assert answer_sheets.readiness(db, exam["id"], student.id) == ([], False)


def test_a_blank_unlinked_side_is_held_not_attached(
    app: FastAPI, world: World, factory: Factory, settings: Settings, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    student = factory.student(world.class_a, "AAAAAA", "Student Alpha")
    exam = make_ready_exam(alice, world.class_a.id)
    images = _sheets(alice, exam["id"], 2)
    blank = Image.new("RGB", images[0].size, "white")
    _ingest(app, world, settings, tmp_path / "pile.pdf", [images[0], blank, images[1]])
    with app.state.sessionmaker() as db:
        script = db.scalar(select(Script).where(Script.student_id == student.id))
        assert script is not None
        assert [p.position for p in script.pages] == [1, 2]
        # The side without a sheet identity joins nobody: it waits in the tray.
        held = list(db.scalars(select(IntakePage).where(IntakePage.page_id.is_(None))))
        assert len(held) == 1
        assert held[0].suggested_student_id is None
