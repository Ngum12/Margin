"""v10.1 G-D02-3: one persistent, shared, atomic provider budget on every path.

Synthetic transports only: ``http.client.HTTPSConnection`` is replaced by a mock or a fake;
no key is real, no socket reaches the network and nothing is paid. "Live" below means the
product's live scope (no simulation label), exercised against a fake transport.
"""

import contextlib
import json
import multiprocessing
import socket
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select

from app.ai.openai_client import OpenAIClient
from app.ai.types import ModelCallTimeoutError, ModelUnavailableError
from app.config import Settings
from app.db.models import ProviderBudget, ProviderRequest
from app.services import budget

DUMMY = "test-private-value"


def _live(settings: Settings, **extra: Any) -> Settings:
    return settings.model_copy(
        update={
            "ai_backend": "ollama",
            "marking_provider": "openai",
            "openai_api_key": SecretStr(DUMMY),
            "provider_simulation": "",
            **extra,
        }
    )


def _priced(settings: Settings, usd: float = 1.0, **extra: Any) -> Settings:
    live = _live(
        settings,
        openai_price_input_usd_per_mtok=2.0,
        openai_price_output_usd_per_mtok=8.0,
        **extra,
    )
    budget.set_limits(live, budget.CLOUD, requests=1000, usd=usd)
    return live


def _reply(usage: dict[str, int] | None = None) -> bytes:
    body: dict[str, Any] = {
        "model": "gpt-6-luna",
        "status": "completed",
        "error": None,
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": '{"points": {}}'}],
            }
        ],
    }
    if usage is not None:
        body["usage"] = usage
    return json.dumps(body).encode()


@pytest.fixture
def wire() -> Iterator[MagicMock]:
    with patch("http.client.HTTPSConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = _reply({"input_tokens": 1000, "output_tokens": 100})
        yield conn


def _rows(app: FastAPI) -> list[ProviderRequest]:
    with app.state.sessionmaker() as db:
        return list(db.scalars(select(ProviderRequest).order_by(ProviderRequest.id)))


def _scope(app: FastAPI, scope: str) -> ProviderBudget:
    with app.state.sessionmaker() as db:
        row: ProviderBudget = db.scalars(
            select(ProviderBudget).where(ProviderBudget.scope == scope)
        ).one()
        return row


def test_unknown_price_refuses_before_any_connection(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    with pytest.raises(ModelUnavailableError, match="price_unknown"):
        OpenAIClient(_live(settings)).inspect("p", {}, [b"image"])
    wire.assert_not_called()


def test_zero_live_limit_refuses_even_with_prices(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _live(
        settings, openai_price_input_usd_per_mtok=2.0, openai_price_output_usd_per_mtok=8.0
    )
    with pytest.raises(ModelUnavailableError, match="budget_exhausted"):
        OpenAIClient(live).inspect("p", {}, [b"image"])
    wire.assert_not_called()


def test_insufficient_credit_refuses_the_conservative_reservation(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    # Ceiling: 40 000 input tokens at $2/M + 2048 output at $8/M = $0.096384 > $0.05.
    live = _priced(settings, usd=0.05)
    with pytest.raises(ModelUnavailableError, match="budget_exhausted"):
        OpenAIClient(live).inspect("p", {}, [b"image"])
    wire.assert_not_called()


def test_settled_cost_uses_usage_and_the_prices_in_force_at_dispatch(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _priced(settings)
    with budget.call(purpose="first_read", run_key="script:1:run:0", question_id=4):
        OpenAIClient(live).inspect("p", {}, [b"image"])
    # A price change after dispatch never reprices the settled request.
    row = _rows(app)[-1]
    assert (row.status, row.input_tokens, row.output_tokens) == ("settled", 1000, 100)
    assert row.cost_usd_micros == 1000 * 2 + 100 * 8  # $0.0028
    assert (row.purpose, row.run_key, row.question_id, row.attempt) == (
        "first_read",
        "script:1:run:0",
        4,
        1,
    )
    assert row.provenance == "live"
    assert row.model_version == "gpt-6-luna"
    pool = _scope(app, budget.CLOUD)
    assert (pool.usd_micros_spent, pool.usd_micros_reserved) == (2800, 0)


def test_missing_usage_is_unknown_and_keeps_its_exposure(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _priced(settings)
    wire.return_value.getresponse.return_value.read.return_value = _reply(None)
    OpenAIClient(live).inspect("p", {}, [b"image"])
    row = _rows(app)[-1]
    assert row.status == "unknown"
    assert row.cost_usd_micros is None
    assert _scope(app, budget.CLOUD).usd_micros_reserved == row.reserved_usd_micros > 0


def test_lost_reply_is_never_assumed_free_and_survives_restart(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _priced(settings)
    wire.return_value.getresponse.side_effect = TimeoutError
    with pytest.raises(ModelCallTimeoutError):
        OpenAIClient(live).inspect("p", {}, [b"image"])
    budget._engines.clear()  # a restarted process rebuilds its connections
    with app.state.sessionmaker() as db:
        figures = budget.summary(db)["cloud"]
    assert figures["unknown_requests"] == 1
    assert figures["usd_outstanding_exposure"] > 0


def test_connection_refused_before_sending_releases_the_reservation(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _priced(settings)
    wire.return_value.connect.side_effect = OSError
    with pytest.raises(ModelUnavailableError):
        OpenAIClient(live).inspect("p", {}, [b"image"])
    row = _rows(app)[-1]
    assert row.status == "failed"
    assert _scope(app, budget.CLOUD).usd_micros_reserved == 0


def test_partial_write_crash_leaves_a_reserved_exposure(app: FastAPI, settings: Settings) -> None:
    live = _priced(settings)
    ticket = budget.reserve(live, cloud=True, model="gpt-6-luna", images=1, max_output_tokens=10)
    # The process dies here: no settle. The reservation is still counted and visible.
    with app.state.sessionmaker() as db:
        assert budget.summary(db)["cloud"]["usd_outstanding_exposure"] * 1e6 == ticket.reserved


def test_request_bounds_refuse_oversized_requests(
    app: FastAPI, settings: Settings, wire: MagicMock
) -> None:
    live = _priced(settings)
    with pytest.raises(ModelUnavailableError, match="request_bounds"):
        OpenAIClient(live).inspect("p", {}, [b"i"] * (live.openai_max_images + 1))
    wire.assert_not_called()


def test_concurrent_threads_never_exceed_the_request_cap(app: FastAPI, settings: Settings) -> None:
    sim = settings.model_copy(update={"simulated_request_limit": 25})
    ok: list[int] = []

    def attempt(_: int) -> None:
        with contextlib.suppress(budget.BudgetRefusedError):
            ok.append(budget.reserve(sim, cloud=True, model="m").id)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(attempt, range(60)))
    assert len(ok) == 25
    assert _scope(app, budget.SIMULATED).requests_used == 25


def _other_process(url: str, data_dir: str, n: int, out: Any) -> None:
    worker = Settings(
        _env_file=None,
        env="test",
        data_dir=Path(data_dir),
        database_url=url,
        provider_simulation="pytest",
        simulated_request_limit=30,
    )
    count = 0
    for _ in range(n):
        try:
            budget.reserve(worker, cloud=True, model="m")
            count += 1
        except budget.BudgetRefusedError:
            pass
    out.put(count)


def test_two_processes_share_one_cap(app: FastAPI, settings: Settings) -> None:
    sim = settings.model_copy(update={"simulated_request_limit": 30})
    budget.reserve(sim, cloud=True, model="m")  # creates the shared row
    ctx = multiprocessing.get_context("spawn")
    out = ctx.Queue()
    url = settings.resolved_database_url
    procs = [
        ctx.Process(target=_other_process, args=(url, str(settings.data_dir), 25, out))
        for _ in range(2)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    counts = [out.get(timeout=5) for _ in procs]
    assert sum(counts) == 29  # 30 in all, one taken above
    assert _scope(app, budget.SIMULATED).requests_used == 30


def test_retries_are_each_counted_with_their_attempt_number(
    app: FastAPI, settings: Settings
) -> None:
    with budget.call(purpose="first_read", run_key="script:9:run:0", question_id=2):
        for _ in range(3):
            budget.reserve(settings, cloud=True, model="m")
    assert [r.attempt for r in _rows(app)] == [1, 2, 3]
    assert {r.provenance for r in _rows(app)} == {"simulated"}


def test_local_model_requests_are_ledgered(app: FastAPI, settings: Settings) -> None:
    from app.ai.factory import ollama_client
    from tests.fake_ollama import FakeOllama

    with FakeOllama() as fake:
        local = settings.model_copy(
            update={"ai_backend": "ollama", "model_base_url": fake.url, "provider_simulation": ""}
        )
        ollama_client(local).list_models()
    row = _rows(app)[-1]
    assert (row.scope, row.provenance, row.status) == ("local", "local", "settled")


def test_simulation_label_is_refused_in_production(settings: Settings) -> None:
    from app.startup_checks import UnsafeConfigurationError, check_startup_safety

    production = settings.model_copy(
        update={"env": "production", "ai_backend": "ollama", "cookie_secure": True}
    )
    with pytest.raises(UnsafeConfigurationError, match="PROVIDER_SIMULATION"):
        check_startup_safety(production)


def test_no_provider_transport_bypasses_the_budget() -> None:
    """Only the two ledgered clients and the printer module may open HTTP connections."""
    root = Path(__file__).resolve().parents[1] / "app"
    allowed = {"ai/openai_client.py", "ai/ollama_client.py", "services/ipp.py"}
    found = set()
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if any(
            token in text
            for token in ("HTTPSConnection(", "HTTPConnection(", "urlopen(", "create_connection(")
        ):
            found.add(path.relative_to(root).as_posix())
    assert found <= allowed, found - allowed


def test_preflight_opens_no_socket(
    app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai import preflight

    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("preflight tried to connect")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    report = preflight.report(_live(settings))
    assert report["prices"] == "unknown: paid dispatch refused"
    assert DUMMY not in json.dumps(report, default=str)
