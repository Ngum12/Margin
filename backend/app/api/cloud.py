"""AI Model & Spending (administrators only). The API key is never accepted or returned here."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field

from app.api.deps import AdminUser, AppSettings, DbSession
from app.schemas.common import ApiModel
from app.services import cloud

router = APIRouter(prefix="/cloud", tags=["cloud"])

Usd = Annotated[Decimal, Field(ge=0, le=100_000, decimal_places=2, allow_inf_nan=False)]


class ChangeOut(ApiModel):
    at: datetime
    by: str | None
    action: str
    old: dict[str, Any] | None
    new: dict[str, Any] | None


class CloudOut(ApiModel):
    """Amounts in US dollars. ``pending``: sent, no reply yet. ``unconfirmed``: cost unknown,
    counted at the full reservation."""

    provider: str
    model: str
    state: str
    key_configured: bool
    simulated: bool
    paused: bool
    price_input: float | None
    price_output: float | None
    request_ceiling: float | None
    limit: float
    spent: float
    pending: float
    unconfirmed: float
    unconfirmed_requests: int
    remaining: float
    requests: int
    waiting_jobs: int
    last_problem: str | None
    last_problem_at: datetime | None
    history: list[ChangeOut]


class BudgetIn(ApiModel):
    limit_usd: Usd
    # The amount the administrator was looking at. Refused when it changed meanwhile.
    expected_usd: Usd
    confirm: bool = False


class PauseIn(ApiModel):
    paused: bool


class ConnectionTestIn(ApiModel):
    paid: bool = False
    # The highest cost shown to the administrator for the paid test.
    approve_usd: Annotated[Decimal, Field(ge=0, le=1000, allow_inf_nan=False)] = Decimal(0)


class ConnectionTestOut(ApiModel):
    ok: bool
    problem: str | None
    cost: float | None


def _usd(micros: int) -> float:
    return micros / cloud.MICROS


def _maybe(micros: int | None) -> float | None:
    return None if micros is None else _usd(micros)


def _out(db: DbSession, admin: AdminUser, settings: AppSettings) -> CloudOut:
    o = cloud.overview(db, admin, settings)
    return CloudOut(
        provider=o.provider,
        model=o.model,
        state=o.state,
        key_configured=o.key_configured,
        simulated=o.simulated,
        paused=o.paused,
        price_input=_maybe(o.price_in),
        price_output=_maybe(o.price_out),
        request_ceiling=_maybe(o.request_ceiling),
        limit=_usd(o.limit),
        spent=_usd(o.spent),
        pending=_usd(o.pending),
        unconfirmed=_usd(o.unconfirmed),
        unconfirmed_requests=o.unconfirmed_requests,
        remaining=_usd(o.remaining),
        requests=o.requests,
        waiting_jobs=o.waiting_jobs,
        last_problem=o.last_problem,
        last_problem_at=o.last_problem_at,
        history=[ChangeOut.model_validate(c) for c in o.history],
    )


@router.get("")
def read(db: DbSession, admin: AdminUser, settings: AppSettings) -> CloudOut:
    return _out(db, admin, settings)


@router.put("/budget")
def budget(body: BudgetIn, db: DbSession, admin: AdminUser, settings: AppSettings) -> CloudOut:
    cloud.set_budget(
        db,
        admin,
        settings,
        limit=body.limit_usd,
        expected=body.expected_usd,
        confirm=body.confirm,
    )
    return _out(db, admin, settings)


@router.put("/pause")
def pause(body: PauseIn, db: DbSession, admin: AdminUser, settings: AppSettings) -> CloudOut:
    cloud.set_paused(db, admin, settings, body.paused)
    return _out(db, admin, settings)


@router.post("/test")
def connection_test(
    body: ConnectionTestIn, db: DbSession, admin: AdminUser, settings: AppSettings
) -> ConnectionTestOut:
    result = cloud.check_connection(
        db, admin, settings, paid=body.paid, approved_micros=int(body.approve_usd * cloud.MICROS)
    )
    return ConnectionTestOut(ok=result.ok, problem=result.problem, cost=_maybe(result.cost))
