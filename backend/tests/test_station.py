"""A station is a view of an authorised teacher's work, never a device controller."""

from unittest.mock import patch

import pytest
from fastapi import FastAPI

from app.db.models import Exam
from app.services import candidates, ipp
from app.sheets.candidate import format_number
from tests.conftest import World
from tests.factories import ApiUser, Factory, make_ready_exam


def test_station_is_private(app: FastAPI, world: World, factory: Factory) -> None:
    alice = ApiUser(app, "alice")
    bruno = ApiUser(app, "bruno")
    ada = factory.student(world.class_a, "AAAAAA", "Ada Test")
    factory.student(world.class_a, "BBBBBB", "Peter Example")
    eid = make_ready_exam(alice, world.class_a.id)["id"]
    assert alice.get("/api/station").json()["queues"] == []
    with app.state.sessionmaker() as db:
        exam = db.get_one(Exam, eid)
        assert ada.candidate_number
        number = format_number(ada.candidate_number)
        for name in ("Test Ada", "", "??"):
            assert candidates.decide(db, exam, number, name).student_id == ada.id
        assert candidates.decide(db, exam, number, "Peter Example").student_id is None
        assert (
            candidates.decide(
                db, exam, number[:-1] + str((int(number[-1]) + 1) % 10), "Ada Test"
            ).student_id
            is None
        )
        exam.stack_policy = {"mode": "f100c1"}
        db.commit()
    response = alice.get("/api/station")
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["physical_pen"] is False
    assert len(response.json()["queues"]) == 1
    assert response.json()["queues"][0]["exam_id"] == eid
    assert "Ada Test" not in response.text
    assert bruno.get("/api/station").json()["queues"] == []


@pytest.mark.parametrize("uri", ["ipp://@10.0.0.2", "ipp://10.0.0.2:0", "ipp://10.0.0.2/\nprint"])
def test_reject_ambiguous_destination(uri: str) -> None:
    with pytest.raises(ipp.PrinterError):
        ipp.validate_uri(uri)


def test_ipps_never_downgrades() -> None:
    with patch("http.client.HTTPSConnection") as tls, patch("http.client.HTTPConnection") as plain:
        tls.side_effect = ipp.PrinterError("hardware.printer_unreachable")
        with pytest.raises(ipp.PrinterError):
            ipp.request("IPPS://10.0.0.1", 11)
        tls.assert_called_once()
        plain.assert_not_called()
    with pytest.raises(ipp.PrinterError):
        ipp.parse_response(bytes.fromhex("010100000000000203"))
