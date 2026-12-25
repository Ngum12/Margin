"""v10.2 (D02 R3) identity engineering cases. Synthetic students and pages only.

Ownership rests on instance-issued identifiers, the candidate number first:
- a unique checked number places a page; the name only confirms it or reveals a conflict;
- a name alone (repeated surnames, reversed order, one character apart) only suggests;
- a bad check digit, an unknown or unreadable number, or a conflicting name never places.

The world tests use the v10.1 continuation world (real app, issued paper, inbox, worker; the
two provider transports simulated): a continuation sheet carrying its writer's number links
itself; a teacher's placement of an unreadable sheet is an identity action that re-reads only
the continued question and still leaves the script to the teacher.
"""

import json
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.config import Settings
from app.db.models import AuditEvent, Exam, IntakePage, Script, ScriptStatus, Student, User
from app.services import automatic_marking, candidates
from app.services.decisions import current_decisions
from app.sheets.candidate import format_number
from tests.conftest import World
from tests.factories import ApiUser, Factory, make_ready_exam, run_jobs
from tests.fake_ollama import FakeOllama
from tests.test_v101_continuation import ONE, TWO, World101


@pytest.fixture
def roster(app: FastAPI, world: World, factory: Factory) -> dict[str, Any]:
    alice = ApiUser(app, "alice")
    people = {
        "daniel": factory.student(world.class_a, "AAAAA1", "Ngum Daniel"),
        "david": factory.student(world.class_a, "AAAAA2", "Ngum David"),  # repeated surname
        "c04": factory.student(world.class_a, "AAAAA3", "D02 Candidate C04 (dummy)"),
        "c05": factory.student(world.class_a, "AAAAA4", "D02 Candidate C05 (dummy)"),
        "ada": factory.student(world.class_a, "AAAAA5", "Ada Lovelace"),
    }
    exam_id = make_ready_exam(alice, world.class_a.id)["id"]
    return {
        "exam_id": exam_id,
        "ids": {k: s.id for k, s in people.items()},
        "numbers": {k: format_number(s.candidate_number) for k, s in people.items()},
    }


def _decide(app: FastAPI, roster: dict[str, Any], number: str, name: str) -> candidates.Decision:
    with app.state.sessionmaker() as db:
        return candidates.decide(db, db.get_one(Exam, roster["exam_id"]), number, name)


@pytest.mark.parametrize(
    ("who", "name", "note"),
    [
        ("daniel", "Ngum Daniel", "matched"),  # unique number, agreeing name
        ("daniel", "Daniel Ngum", "matched"),  # reversed name order
        ("daniel", "", "number_only"),  # valid number, unreadable name
        ("daniel", "??", "number_only"),
        ("c05", "D02 Candidate C05 (dummy)", "matched"),  # one character from C04: number wins
        ("c05", "Ngum D.", "number_only"),  # a faint, partial name does not block the number
    ],
)
def test_a_unique_checked_number_places(
    app: FastAPI, roster: dict[str, Any], who: str, name: str, note: str
) -> None:
    decision = _decide(app, roster, roster["numbers"][who], name)
    assert decision.student_id == roster["ids"][who]
    assert decision.note == note


def test_a_number_with_another_students_clear_name_is_a_conflict(
    app: FastAPI, roster: dict[str, Any]
) -> None:
    decision = _decide(app, roster, roster["numbers"]["daniel"], "Ada Lovelace")
    assert decision.student_id is None
    assert decision.suggested_id is None
    assert decision.note == "name_mismatch"


@pytest.mark.parametrize(
    ("name", "suggested"),
    [
        ("Ngum Daniel", "daniel"),  # unique enough by name: a suggestion only
        ("Ngum Da", None),  # repeated surname, ambiguous between two students
        ("D02 Candidate C05 (dummy)", None),  # one character apart from C04: ambiguous
        ("Ada Lovelace", "ada"),
        ("", None),
    ],
)
def test_a_name_alone_never_places(
    app: FastAPI, roster: dict[str, Any], name: str, suggested: str | None
) -> None:
    decision = _decide(app, roster, "", name)
    assert decision.student_id is None
    assert decision.suggested_id == (roster["ids"][suggested] if suggested else None)


def test_bad_unknown_and_unreadable_numbers_never_place(
    app: FastAPI, roster: dict[str, Any]
) -> None:
    good = roster["numbers"]["ada"]
    bad = good[:-1] + str((int(good[-1]) + 1) % 10)
    assert _decide(app, roster, bad, "Ada Lovelace").note == "bad_check"
    assert _decide(app, roster, format_number(9876), "Ada Lovelace").note == "unknown_number"
    assert _decide(app, roster, "01?4-?", "Ada Lovelace").note in ("unreadable", "malformed")
    for number in (bad, format_number(9876), "01?4-?", "12", "abcd-e"):
        assert _decide(app, roster, number, "Ada Lovelace").student_id is None


class Numbered(World101):
    """The continuation sheet carries its writer's own candidate number (known ownership)."""

    number = ""

    def local(self, body: dict[str, Any]) -> str:
        props = body.get("format", {}).get("properties", {})
        if "candidate_number" in props:
            return json.dumps({"candidate_number": self.number, "name": self.name_read})
        return super().local(body)


@pytest.fixture
def numbered(app: FastAPI, world: World, factory: Factory, tmp_path: Any) -> Numbered:
    w = Numbered(app, world, factory, tmp_path)
    with app.state.sessionmaker() as db:
        one = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        w.number = format_number(one.candidate_number)
    return w


def test_a_numbered_continuation_links_itself_with_no_teacher_action(
    numbered: Numbered, settings: Settings
) -> None:
    numbered.name_read = ""  # the name is unreadable; the checked number decides
    numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, finals = numbered.script(ONE)
    two, _ = numbered.script(TWO)
    assert two.status == ScriptStatus.CONFIRMED
    assert two.automatic
    assert one.status == ScriptStatus.CONFIRMED
    assert one.automatic
    continued = finals[numbered.last_points[-1]]
    assert continued is not None
    assert continued > 0
    with numbered.app.state.sessionmaker() as db:
        actions = [
            e.action
            for e in db.scalars(
                select(AuditEvent).where(
                    AuditEvent.actor_id.is_not(None),
                    AuditEvent.entity_type.in_(("intake_page", "script")),
                )
            )
        ]
        assert "assign" not in actions
        assert "add_page_and_remark" not in actions
        assert (
            db.scalars(
                select(IntakePage).where(
                    IntakePage.page_id.is_(None), IntakePage.discarded.is_(False)
                )
            ).all()
            == []
        )


def test_a_teacher_placement_rereads_only_the_continued_question(
    numbered: Numbered, settings: Settings
) -> None:
    numbered.number = ""  # unreadable sheet: the teacher must name its writer
    cloud = numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    one, before = numbered.script(ONE)
    assert one.status == ScriptStatus.AI_MARKED
    with numbered.app.state.sessionmaker() as db:
        item = db.scalars(
            select(IntakePage).where(IntakePage.page_id.is_(None), IntakePage.exam_id.is_not(None))
        ).one()
        student = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        item_id, student_id = item.id, student.id
    sent_before = len(numbered.requests)
    with FakeOllama() as fake, patch("http.client.HTTPSConnection") as conn:
        connection = conn.return_value
        wire = connection.getresponse.return_value

        def response() -> Any:
            body = json.loads(connection.request.call_args.kwargs["body"])
            wire.status = 200
            wire.read.return_value = json.dumps(numbered.reply(body)).encode()
            return wire

        connection.getresponse.side_effect = response
        fake.default_reply = numbered.local
        cloud = cloud.model_copy(update={"model_base_url": fake.url})
        numbered.app.state.settings = cloud
        # No re_mark flag: the identity is the teacher's only decision.
        placed = numbered.alice.post(
            f"/api/intake/{item_id}/assign",
            json={"exam_id": numbered.exam_id, "student_id": student_id},
        )
        assert placed.status_code == 204, placed.text
        for _ in range(3):
            automatic_marking.tick(numbered.app.state.sessionmaker, cloud)
            run_jobs(numbered.app)
    reread = numbered.requests[sent_before:]
    assert reread, "the continued question was not re-read"
    asked = {
        key
        for body in reread
        for key in body["text"]["format"]["schema"]["properties"]["points"]["properties"]
    }
    # Only the continued question's points are requested again.
    assert {int(k[1:]) for k in asked} <= set(numbered.last_points)
    with numbered.app.state.sessionmaker() as db:
        script = db.get_one(Script, one.id)
        # v10.1 rule kept: a teacher placement sends the script to the teacher ...
        assert script.status == ScriptStatus.AI_MARKED
        assert not script.automatic
        rows = current_decisions(db, [script.id])
        other = [d for (_, pid), d in rows.items() if pid not in numbered.last_points]
        # ... with its other, verified points prepared (not re-read, not re-decided).
        assert other
        assert all(d.final_half_marks is not None and d.decided_by_id is None for d in other)
        assert rows[script.id, numbered.last_points[-1]].proposed_half_marks
        events = [
            (e.action, e.actor_id is not None)
            for e in db.scalars(
                select(AuditEvent).where(
                    AuditEvent.entity_type == "script", AuditEvent.entity_id == script.id
                )
            )
        ]
        assert ("continuation_linked", True) in events
        assert ("add_page_and_remark", True) not in events
    assert before[numbered.last_points[-1]] is None


def test_a_teacher_placement_after_teacher_decisions_keeps_the_general_path(
    numbered: Numbered, settings: Settings
) -> None:
    """A teacher's earlier decisions are never discarded by a targeted re-read."""
    numbered.number = ""
    numbered.run(settings, numbered.pile(who={ONE}, continuation=True), "stack.pdf")
    one, _ = numbered.script(ONE)
    from app.services import continuation

    with numbered.app.state.sessionmaker() as db:
        script = db.get_one(Script, one.id)
        rows = current_decisions(db, [script.id])
        first = next(d for (_, pid), d in rows.items() if pid not in numbered.last_points)
        first.decided_by_id = 1
        first.final_half_marks = first.proposed_half_marks
        db.commit()
        item = db.scalars(
            select(IntakePage).where(IntakePage.page_id.is_(None), IntakePage.exam_id.is_not(None))
        ).one()
        exam = db.get_one(Exam, numbered.exam_id)
        student = db.get_one(Student, script.student_id)
        actor = db.scalars(select(User).where(User.username == "alice")).one()
        assert not continuation.link_by_teacher(
            db, item, exam, student, numbered.app.state.settings, actor
        )


def test_a_page_of_another_exam_cannot_be_assigned_here(
    numbered: Numbered, settings: Settings, world: World
) -> None:
    numbered.number = ""
    numbered.run(settings, numbered.pile(who={ONE}, continuation=True), "stack.pdf")
    other = make_ready_exam(numbered.alice, world.class_a.id)["id"]
    with numbered.app.state.sessionmaker() as db:
        item = db.scalars(
            select(IntakePage).where(IntakePage.page_id.is_(None), IntakePage.exam_id.is_not(None))
        ).one()
        student = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        item_id, student_id = item.id, student.id
    wrong = numbered.alice.post(
        f"/api/intake/{item_id}/assign", json={"exam_id": other, "student_id": student_id}
    )
    assert wrong.status_code in (404, 409), wrong.text
    with numbered.app.state.sessionmaker() as db:
        assert db.get_one(IntakePage, item_id).page_id is None


def test_a_rescanned_pile_never_doubles_a_page(numbered: Numbered, settings: Settings) -> None:
    numbered.number = ""
    pile = numbered.pile(who={ONE, TWO}, continuation=False)
    numbered.run(settings, pile, "stack.pdf")
    two, finals = numbered.script(TWO)
    numbered.run(settings, pile, "stack-again.pdf")  # a duplicate scan of the same sheets
    again, finals_again = numbered.script(TWO)
    with numbered.app.state.sessionmaker() as db:
        assert len(db.get_one(Script, two.id).pages) == len(db.get_one(Script, again.id).pages)
    assert finals == finals_again


def test_a_refused_automatic_placement_leaves_no_copy_sheet_behind(
    numbered: Numbered, settings: Settings
) -> None:
    """D02 R3 known-ownership run: a numbered continuation read while its script was being
    marked was refused ("locked"). The refused attempt left an inactive copy sheet holding page
    3, so the real placement became page 4 and the pen refused the script (penLayout)."""
    from app.db.models import AnswerSheet
    from app.errors import ConflictError
    from app.services import papers, scan_inbox

    numbered.number = ""  # stays in the tray: placed below by hand, as the worker would
    numbered.run(settings, numbered.pile(who={ONE, TWO}, continuation=True), "stack.pdf")
    with numbered.app.state.sessionmaker() as db:
        item = db.scalars(
            select(IntakePage).where(IntakePage.page_id.is_(None), IntakePage.exam_id.is_not(None))
        ).one()
        exam = db.get_one(Exam, item.exam_id)
        student = db.scalars(select(Student).where(Student.display_name == ONE)).one()
        master = db.get_one(AnswerSheet, item.answer_sheet_id)
        before = db.scalars(
            select(AnswerSheet.id).where(AnswerSheet.student_id == student.id)
        ).all()

        def locked(*_: Any, **__: Any) -> Any:
            raise ConflictError("Script pages are locked", code="script.locked")

        with patch.object(scan_inbox, "attach", locked), pytest.raises(ConflictError):
            scan_inbox.place_master(db, item, exam, student)
        db.commit()
        after = db.scalars(select(AnswerSheet.id).where(AnswerSheet.student_id == student.id)).all()
        assert after == before  # no orphan copy
        assert item.answer_sheet_id == master.id
        assert item.page_id is None
        # The next attempt numbers the sheet straight after the issued pages.
        issued = max(
            db.scalars(
                select(AnswerSheet.page_number).where(
                    AnswerSheet.student_id == student.id, AnswerSheet.exam_id == exam.id
                )
            )
        )
        assert papers.student_sheet(db, master, student).page_number == issued + 1
        db.rollback()
