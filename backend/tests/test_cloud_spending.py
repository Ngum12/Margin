"""AI Model & Spending (v10.2): authorisation, pause, connection test and the ledger behind them.

Every transport is patched: no key is real, nothing reaches a network and nothing is paid.
"Live" means the product's live scope, exercised against a fake transport."""

import json
import logging
import multiprocessing
import runpy
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update

from app import backup
from app.ai.openai_client import OpenAIClient
from app.ai.types import ModelUnavailableError
from app.clock import utcnow
from app.config import Settings
from app.db.models import AuditEvent, ProviderBudget, ProviderRequest, Role
from app.services import budget
from tests.conftest import World
from tests.factories import ApiUser, Factory

DUMMY = "sk-test-not-a-real-key-4242"
# 40 000 input tokens at $2/M and 2 048 output tokens at $8/M.
CEILING = 80_000 + 16_384


def live(settings: Settings, **extra: Any) -> Settings:
    return settings.model_copy(
        update={
            "ai_backend": "ollama",
            "marking_provider": "openai",
            "openai_api_key": SecretStr(DUMMY),
            "provider_simulation": "",
            "openai_price_input_usd_per_mtok": 2.0,
            "openai_price_output_usd_per_mtok": 8.0,
            **extra,
        }
    )


@pytest.fixture
def wire() -> Iterator[MagicMock]:
    """A provider that answers both the free and the paid connection test."""
    with patch("http.client.HTTPSConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = 200

        def read(_: int) -> bytes:
            if conn.return_value.request.call_args.args[0] == "GET":
                return b'{"id": "gpt-6-luna"}'
            return json.dumps(
                {
                    "model": "gpt-6-luna",
                    "status": "completed",
                    "error": None,
                    "usage": {"input_tokens": 100, "output_tokens": 10},
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": '{"ok": true}'}],
                        }
                    ],
                }
            ).encode()

        response.read.side_effect = read
        yield conn


@pytest.fixture
def admin(app: FastAPI, world: World, settings: Settings) -> ApiUser:
    app.state.settings = live(settings)
    return ApiUser(app, "admin")


def authorise(user: ApiUser, usd: str, expected: str = "0", confirm: bool = True) -> Any:
    return user.put(
        "/api/cloud/budget",
        json={"limit_usd": usd, "expected_usd": expected, "confirm": confirm},
    )


def rows(app: FastAPI) -> list[ProviderRequest]:
    with app.state.sessionmaker() as db:
        return list(db.scalars(select(ProviderRequest).order_by(ProviderRequest.id)))


def pool(app: FastAPI) -> ProviderBudget:
    with app.state.sessionmaker() as db:
        found = budget.cloud_row(db)
        assert found is not None
        return found


def ask(settings: Settings) -> str:
    return OpenAIClient(settings).inspect("p", {}, [b"image"])


# --- who may do what -----------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.TEACHER, Role.HEAD_OF_DEPARTMENT])
def test_only_an_administrator_can_see_or_change_spending(
    app: FastAPI, world: World, factory: Factory, admin: ApiUser, role: Role, wire: MagicMock
) -> None:
    factory.user(world.school, "staff", role)
    staff = ApiUser(app, "staff")
    for response in (
        staff.get("/api/cloud"),
        authorise(staff, "5"),
        staff.put("/api/cloud/pause", json={"paused": True}),
        staff.post("/api/cloud/test", json={"paid": False}),
    ):
        assert response.status_code == 403
        assert response.json()["code"] == "auth.admin_required"
    assert admin.get("/api/cloud").json()["limit"] == 0
    wire.assert_not_called()


def test_changes_need_a_session_and_a_csrf_token(app: FastAPI, admin: ApiUser) -> None:
    body = {"limit_usd": "5", "expected_usd": "0", "confirm": True}
    refused = admin.client.put("/api/cloud/budget", json=body)
    assert refused.status_code == 403
    assert refused.json()["code"] == "auth.csrf_failed"
    admin.client.cookies.clear()
    assert admin.put("/api/cloud/budget", json=body).status_code == 401
    with app.state.sessionmaker() as db:
        row = budget.cloud_row(db)
        assert row is None or row.usd_micros_limit == 0


# --- authorising ---------------------------------------------------------------------------------


def test_a_new_installation_authorises_nothing(
    admin: ApiUser, app: FastAPI, wire: MagicMock
) -> None:
    shown = admin.get("/api/cloud").json()
    assert (shown["limit"], shown["remaining"], shown["state"]) == (0, 0, "not_authorised")
    assert shown["key_configured"] is True
    assert shown["history"] == []
    with pytest.raises(budget.CloudHoldError, match="budget_exhausted"):
        ask(app.state.settings)
    # Not even the free check leaves before an amount is authorised.
    result = admin.post("/api/cloud/test", json={"paid": False}).json()
    assert result == {"ok": False, "problem": "budget_exhausted", "cost": None}
    wire.assert_not_called()


def test_an_increase_needs_confirmation_and_is_audited(admin: ApiUser, app: FastAPI) -> None:
    refused = authorise(admin, "5.50", confirm=False)
    assert (refused.status_code, refused.json()["code"]) == (422, "cloud.confirmation_required")
    assert admin.get("/api/cloud").json()["limit"] == 0
    shown = authorise(admin, "5.50").json()
    assert (shown["limit"], shown["remaining"], shown["state"]) == (5.5, 5.5, "ready")
    assert authorise(admin, "2", expected="5.50", confirm=False).json()["limit"] == 2
    with app.state.sessionmaker() as db:
        events = list(
            db.scalars(select(AuditEvent).where(AuditEvent.entity_type == "provider_budget"))
        )
    assert [e.action for e in events] == ["budget_increased", "budget_reduced"]
    assert events[0].actor_id is not None
    assert events[0].old_value == {"limit_usd": "0.00"}
    assert events[0].new_value == {
        "limit_usd": "5.50",
        "model": "gpt-6-luna",
        "price_input_usd_per_mtok": 2.0,
        "price_output_usd_per_mtok": 8.0,
    }
    history = admin.get("/api/cloud").json()["history"]
    assert [h["action"] for h in history] == ["budget_reduced", "budget_increased"]
    assert history[0]["by"] == "Admin"


def test_a_repeated_or_stale_authorisation_never_adds_up(admin: ApiUser) -> None:
    assert authorise(admin, "5").status_code == 200
    again = authorise(admin, "5")  # the same click delivered twice
    assert (again.status_code, again.json()["code"]) == (409, "cloud.budget_changed")
    stale = authorise(admin, "9")  # another administrator's page still shows zero
    assert stale.status_code == 409
    assert admin.get("/api/cloud").json()["limit"] == 5


@pytest.mark.parametrize("amount", ["-1", "NaN", "Infinity", "1.234", "100001", "", "five"])
def test_impossible_amounts_are_refused(admin: ApiUser, amount: str) -> None:
    assert authorise(admin, amount).status_code == 422
    assert admin.get("/api/cloud").json()["limit"] == 0


@pytest.mark.parametrize(
    ("change", "code", "state"),
    [
        ({"openai_api_key": SecretStr("")}, "cloud.key_missing", "no_key"),
        ({"openai_price_input_usd_per_mtok": None}, "cloud.price_missing", "price_unknown"),
        ({"openai_price_output_usd_per_mtok": 0.0}, "cloud.price_missing", "price_invalid"),
        ({"marking_provider": "ollama"}, "cloud.not_selected", "off"),
    ],
)
def test_nothing_is_authorised_without_a_working_configuration(
    app: FastAPI, admin: ApiUser, change: dict[str, Any], code: str, state: str
) -> None:
    app.state.settings = app.state.settings.model_copy(update=change)
    refused = authorise(admin, "5")
    assert (refused.status_code, refused.json()["code"]) == (409, code)
    assert admin.get("/api/cloud").json()["state"] == state


def test_withdrawing_needs_no_credentials(app: FastAPI, admin: ApiUser) -> None:
    authorise(admin, "5")
    app.state.settings = app.state.settings.model_copy(update={"openai_api_key": SecretStr("")})
    assert authorise(admin, "0", expected="5", confirm=False).json()["limit"] == 0


def test_a_new_model_or_price_needs_a_new_approval(
    app: FastAPI, admin: ApiUser, wire: MagicMock
) -> None:
    authorise(admin, "5")
    first = app.state.settings
    for change in ({"openai_price_output_usd_per_mtok": 30.0}, {"openai_model": "gpt-other"}):
        app.state.settings = first.model_copy(update=change)
        assert admin.get("/api/cloud").json()["state"] == "approval_changed"
        with pytest.raises(budget.CloudHoldError, match="approval_changed"):
            ask(app.state.settings)
    wire.assert_not_called()
    assert authorise(admin, "5", expected="5", confirm=False).status_code == 422
    assert authorise(admin, "5", expected="5").json()["state"] == "ready"


# --- prices --------------------------------------------------------------------------------------


@pytest.mark.parametrize("price", ["0", "-0.1", "nan", "inf", "free"])
def test_an_invalid_price_stops_the_start(price: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, openai_price_input_usd_per_mtok=price)  # type: ignore[arg-type]


def test_a_blank_price_is_missing_not_free() -> None:
    blank = Settings(_env_file=None, openai_price_input_usd_per_mtok=" ")  # type: ignore[arg-type]
    assert blank.openai_price_input_usd_per_mtok is None


@pytest.mark.parametrize("price", [0.0, -2.0, float("nan"), float("inf"), 1e-9])
def test_the_ledger_refuses_an_invalid_price_itself(
    app: FastAPI, settings: Settings, wire: MagicMock, price: float
) -> None:
    bad = live(settings, openai_price_output_usd_per_mtok=price)
    budget.set_limits(bad, budget.CLOUD, requests=10, usd=5)
    with pytest.raises(budget.CloudHoldError, match="price_invalid"):
        ask(bad)
    wire.assert_not_called()


# --- pause ---------------------------------------------------------------------------------------


def test_a_pause_binds_every_process_at_its_next_request(
    app: FastAPI, admin: ApiUser, wire: MagicMock
) -> None:
    authorise(admin, "5")
    assert ask(app.state.settings)
    assert admin.put("/api/cloud/pause", json={"paused": True}).json()["state"] == "cloud_paused"
    budget._engines.clear()  # another process: its own connections, no shared memory
    calls = wire.call_count
    with pytest.raises(budget.CloudHoldError, match="cloud_paused"):
        ask(app.state.settings)
    assert admin.post("/api/cloud/test", json={"paid": False}).json()["problem"] == "cloud_paused"
    assert wire.call_count == calls
    # More money does not undo a pause.
    assert authorise(admin, "9", expected="5").json()["state"] == "cloud_paused"
    assert admin.put("/api/cloud/pause", json={"paused": False}).json()["state"] == "ready"
    assert ask(app.state.settings)
    actions = [h["action"] for h in admin.get("/api/cloud").json()["history"]]
    assert actions[0] == "cloud_resumed"
    assert "cloud_paused" in actions


# --- connection test -----------------------------------------------------------------------------


def test_the_free_test_sends_no_paid_request(admin: ApiUser, app: FastAPI, wire: MagicMock) -> None:
    authorise(admin, "5")
    result = admin.post("/api/cloud/test", json={"paid": False}).json()
    assert result == {"ok": True, "problem": None, "cost": None}
    assert wire.return_value.request.call_args.args == ("GET", "/v1/models/gpt-6-luna")
    assert admin.get("/api/cloud").json()["spent"] == 0


def test_the_paid_test_needs_its_cost_approved_and_uses_the_ledger(
    admin: ApiUser, app: FastAPI, wire: MagicMock
) -> None:
    authorise(admin, "5")
    refused = admin.post("/api/cloud/test", json={"paid": True, "approve_usd": "0.01"})
    assert (refused.status_code, refused.json()["code"]) == (409, "cloud.test_approval")
    wire.assert_not_called()
    result = admin.post("/api/cloud/test", json={"paid": True, "approve_usd": CEILING / 1e6})
    assert result.json() == {"ok": True, "problem": None, "cost": 0.00028}
    paid = rows(app)[-1]
    assert (paid.scope, paid.purpose, paid.status) == ("cloud", "connection_test", "settled")
    assert admin.get("/api/cloud").json()["spent"] == 0.00028
    # A refused test reports no cost, never the previous one.
    admin.put("/api/cloud/pause", json={"paused": True})
    again = admin.post("/api/cloud/test", json={"paid": True, "approve_usd": "1"}).json()
    assert again == {"ok": False, "problem": "cloud_paused", "cost": None}


@pytest.mark.parametrize(
    ("status", "problem"),
    [(401, "credentials"), (403, "permission"), (404, "model"), (429, "quota"), (503, "service")],
)
def test_provider_refusals_are_explained_without_their_text(
    admin: ApiUser, app: FastAPI, wire: MagicMock, status: int, problem: str
) -> None:
    authorise(admin, "5")
    wire.return_value.getresponse.return_value.status = status
    response = admin.post("/api/cloud/test", json={"paid": False})
    assert response.json() == {"ok": False, "problem": problem, "cost": None}
    shown = admin.get("/api/cloud")
    assert shown.json()["last_problem"] == problem
    assert DUMMY not in response.text + shown.text


# --- accounting ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kept"),
    [(401, False), (403, False), (404, False), (429, False), (400, True), (500, True)],
)
def test_only_a_refusal_before_any_model_ran_is_free(
    app: FastAPI, settings: Settings, wire: MagicMock, status: int, kept: bool
) -> None:
    cloud = live(settings)
    budget.set_limits(cloud, budget.CLOUD, requests=10, usd=5)
    wire.return_value.getresponse.return_value.status = status
    with pytest.raises(ModelUnavailableError, match=f"openai_http_{status}"):
        ask(cloud)
    assert pool(app).usd_micros_reserved == (CEILING if kept else 0)
    assert rows(app)[-1].status == ("unknown" if kept else "failed")


@pytest.mark.parametrize(
    "usage", [None, {}, {"input_tokens": 0, "output_tokens": 0}, {"input_tokens": 5}, "free"]
)
def test_a_reply_without_a_real_usage_report_is_never_free(
    app: FastAPI, settings: Settings, usage: Any
) -> None:
    cloud = live(settings)
    budget.set_limits(cloud, budget.CLOUD, requests=10, usd=5)
    ticket = budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
    budget.settle(cloud, ticket, sent=True, usage=usage if isinstance(usage, dict) else None)
    assert rows(app)[-1].status == "unknown"
    assert pool(app).usd_micros_reserved == CEILING


def test_a_simulation_label_never_opens_a_real_connection(settings: Settings) -> None:
    """Simulated work has no dollar limit, so the label must not reach the provider."""
    with (
        patch("socket.create_connection") as opened,
        pytest.raises(budget.BudgetRefusedError, match="simulation_transport"),
    ):
        ask(live(settings, provider_simulation="rehearsal"))
    opened.assert_not_called()


def test_interrupted_requests_keep_their_cost_and_a_late_reply_settles(
    app: FastAPI, settings: Settings
) -> None:
    cloud = live(settings)
    budget.set_limits(cloud, budget.CLOUD, requests=10, usd=5)
    old = budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
    budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)  # still open
    with app.state.sessionmaker() as db:
        db.execute(
            update(ProviderRequest)
            .where(ProviderRequest.id == old.id)
            .values(created_at=utcnow() - timedelta(days=1))
        )
        db.commit()
    assert budget.mark_interrupted(cloud) == 1
    assert [r.status for r in rows(app)] == ["unknown", "reserved"]
    assert pool(app).usd_micros_reserved == 2 * CEILING  # a label, never a refund
    usage = {"input_tokens": 1000, "output_tokens": 100}
    for _ in range(2):  # settling twice counts once
        budget.settle(cloud, old, sent=True, usage=usage)
    assert (pool(app).usd_micros_reserved, pool(app).usd_micros_spent) == (CEILING, 2800)


def test_an_amount_held_only_by_open_requests_is_looked_at_again_soon(
    app: FastAPI, settings: Settings
) -> None:
    cloud = live(settings)
    budget.set_limits(cloud, budget.CLOUD, requests=10, usd=CEILING * 1.5 / 1e6)
    ticket = budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
    with pytest.raises(budget.CloudHoldError) as soon:
        budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
    assert soon.value.retry_seconds == budget.IN_FLIGHT_SECONDS
    budget.settle(cloud, ticket, sent=True)  # no usage: the cost stays counted
    with pytest.raises(budget.CloudHoldError) as later:
        budget.reserve(cloud, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
    assert later.value.retry_seconds == budget.HOLD_SECONDS


def _reserve_in_another_process(url: str, data_dir: str, out: Any) -> None:
    worker = live(Settings(_env_file=None, env="test", data_dir=Path(data_dir), database_url=url))
    done = 0
    for _ in range(12):
        try:
            budget.reserve(worker, cloud=True, model="gpt-6-luna", max_output_tokens=2048)
            done += 1
        except budget.CloudHoldError:
            pass
    out.put(done)


def test_simultaneous_workers_never_overspend(app: FastAPI, settings: Settings) -> None:
    cloud = live(settings)
    # Room for exactly seven reservations, and almost an eighth.
    budget.set_limits(cloud, budget.CLOUD, requests=1000, usd=(8 * CEILING - 1) / 1e6)
    context = multiprocessing.get_context("spawn")
    out = context.Queue()
    args = (settings.resolved_database_url, str(settings.data_dir), out)
    workers = [context.Process(target=_reserve_in_another_process, args=args) for _ in range(3)]
    for process in workers:
        process.start()
    for process in workers:
        process.join(120)
    assert sum(out.get(timeout=5) for _ in workers) == 7
    assert pool(app).usd_micros_reserved == 7 * CEILING <= pool(app).usd_micros_limit


# --- the key -------------------------------------------------------------------------------------


def test_the_key_reaches_only_the_provider(
    app: FastAPI,
    admin: ApiUser,
    settings: Settings,
    wire: MagicMock,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    caplog.set_level(logging.DEBUG)
    authorise(admin, "5")
    replies = [
        admin.post("/api/cloud/test", json={"paid": True, "approve_usd": "1"}),
        admin.put("/api/cloud/pause", json={"paused": True}),
        admin.put("/api/cloud/pause", json={"paused": False}),
    ]
    wire.return_value.getresponse.side_effect = OSError(f"refused Bearer {DUMMY}")
    replies.append(admin.post("/api/cloud/test", json={"paid": False}))
    replies += [
        admin.get(u) for u in ("/api/cloud", "/api/system/status", "/api/admin/model-config")
    ]
    sent = wire.return_value.request.call_args.kwargs["headers"]["Authorization"]
    assert sent == f"Bearer {DUMMY}"  # the check below would otherwise prove nothing
    assert all(r.status_code == 200 for r in replies)
    assert DUMMY not in "".join(r.text for r in replies)
    assert DUMMY not in caplog.text
    archive = backup.backup(settings, tmp_path / "backup.zip")
    with zipfile.ZipFile(archive) as z:
        assert z.namelist()
        assert all(DUMMY.encode() not in z.read(name) for name in z.namelist())
    for path in settings.data_dir.rglob("*"):
        if path.is_file():
            assert DUMMY.encode() not in path.read_bytes(), path


# --- launchers -----------------------------------------------------------------------------------


def test_the_launchers_ask_for_prices_and_never_supply_them(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = Path(__file__).resolve().parents[2]
    ask_price = runpy.run_path(str(root / "Launch.py"))["ask_price"]
    answers = iter(["free", "0", "-1", "nan", "0.125"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert ask_price("Input") == "0.125"
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert ask_price("Input") == ""
    select = runpy.run_path(str(root / "scripts/run.py"))["_select_marker"]
    env = {"MARGIN_OPENAI_API_KEY": DUMMY}
    capsys.readouterr()
    select(env, "gpt-6-luna")
    shown = capsys.readouterr().out
    assert "stays locked until both prices are set" in shown
    assert DUMMY not in shown
    assert not any("PRICE" in name for name in env)
