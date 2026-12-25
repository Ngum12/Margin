"""v10.1 (G-D02-3): every model request passes one persistent, shared budget first.

* ``reserve`` runs before any byte is sent. One conditional UPDATE on ``provider_budget``
  (in its own committed transaction) makes the check atomic across threads and processes.
* Scopes: ``cloud`` (live external provider), ``simulated`` (a test or evaluation transport,
  ``Settings.provider_simulation``) and ``local`` (the school model server).
* Live: an unknown price refuses the request (no price is ever assumed). The reservation is
  the conservative ceiling (input ceiling + output cap at the prices in force) and stays as
  outstanding exposure until a reply with usage settles it. A request whose reply was lost
  is never assumed free: it stays ``unknown`` and keeps its reservation.
* The ledger keeps model, version, run, purpose, attempt, reservation, usage, known cost and
  status. Never prompts, images, transcripts, names or keys.
* v10.2: an administrator authorises the cloud amount in Settings (``app.services.cloud``) and
  can pause it. Both are part of the same conditional UPDATE, so they bind every process at
  its next request. A refusal is a ``CloudHoldError``: the job waits, nothing is failed.
"""

import contextvars
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.types import ModelUnavailableError
from app.clock import utcnow
from app.config import Settings
from app.db.models import ProviderBudget, ProviderRequest

CLOUD, SIMULATED, LOCAL = "cloud", "simulated", "local"
_engines: dict[str, sessionmaker[Session]] = {}

# What the current thread is asking for; set by the marking code, read by the transports.
CALL: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "margin_provider_call", default=None
)


class BudgetRefusedError(ModelUnavailableError):
    """The shared budget refuses this request. Nothing was sent."""


# Wait this long before a held job looks again. An administrator's action releases it at once.
HOLD_SECONDS = 300
# The amount only looks used up because other requests are still open: look again soon.
IN_FLIGHT_SECONDS = 15
# The provider refused the key or its permission.
CREDENTIAL_SECONDS = 900
# The provider refused the request before any model ran (key, permission, model name, rate).
REJECTED_UNBILLED = frozenset({401, 403, 404, 429})


class CloudHoldError(BudgetRefusedError):
    """Cloud work must wait for an administrator (amount, pause, price, approval)."""

    def __init__(self, code: str, retry_seconds: int = HOLD_SECONDS) -> None:
        super().__init__(code)
        self.code = code
        self.retry_seconds = retry_seconds


@dataclass(frozen=True)
class Ticket:
    id: int
    scope: str
    reserved: int


@contextmanager
def call(**fields: Any) -> Iterator[None]:
    """Label requests made inside the block (purpose, run_key, script_id, question_id)."""
    merged = {**(CALL.get() or {}), **fields}
    token = CALL.set(merged)
    try:
        yield
    finally:
        CALL.reset(token)


def _factory(settings: Settings) -> sessionmaker[Session]:
    from app.db.session import make_engine, make_sessionmaker

    url = settings.resolved_database_url
    if url not in _engines:
        engine: Engine = make_engine(settings)
        _engines[url] = make_sessionmaker(engine)
    return _engines[url]


def session(settings: Settings) -> Session:
    """A separate short transaction on the ledger's own connections."""
    return _factory(settings)()


def scope_for(settings: Settings, *, cloud: bool) -> str:
    if settings.provider_simulation:
        return SIMULATED
    return CLOUD if cloud else LOCAL


def provenance(settings: Settings, *, cloud: bool) -> str:
    return {SIMULATED: "simulated", CLOUD: "live", LOCAL: "local"}[scope_for(settings, cloud=cloud)]


def _micros_per_mtok(value: float | None) -> int | None:
    return None if value is None or not math.isfinite(value) else round(value * 1_000_000)


def prices(settings: Settings) -> tuple[int, int]:
    """Prices in micro-USD per million tokens. A missing, zero, negative or non-finite price
    refuses the request: it would make spending look free."""
    values = (settings.openai_price_input_usd_per_mtok, settings.openai_price_output_usd_per_mtok)
    if any(v is None for v in values):
        raise CloudHoldError("price_unknown")
    price_in, price_out = (_micros_per_mtok(v) for v in values)
    if not price_in or not price_out or price_in < 0 or price_out < 0:
        raise CloudHoldError("price_invalid")
    return price_in, price_out


def ceiling(settings: Settings, max_output_tokens: int) -> int:
    """The most one request is expected to cost, in micro-USD: what is reserved for it."""
    price_in, price_out = prices(settings)
    return math.ceil(
        (settings.openai_reserve_input_tokens * price_in + max_output_tokens * price_out)
        / 1_000_000
    )


def ensure(db: Session, scope: str, settings: Settings) -> None:
    """Create the scope's row on first use. A new cloud row authorises nothing."""
    if db.scalar(select(ProviderBudget.id).where(ProviderBudget.scope == scope)):
        return
    limit = {
        SIMULATED: settings.simulated_request_limit,
        LOCAL: settings.local_request_limit,
        CLOUD: 0,  # live spending needs an explicit owner limit (set_limits), never a default
    }[scope]
    try:
        with db.begin_nested():
            db.add(ProviderBudget(scope=scope, request_limit=limit, usd_micros_limit=0))
    except IntegrityError:
        pass  # another process created it first


def reserve(
    settings: Settings,
    *,
    cloud: bool,
    model: str,
    images: int = 0,
    max_output_tokens: int = 0,
    priced: bool = True,
) -> Ticket:
    """Atomically count and reserve one request, or refuse it. ``priced``: False for a
    metadata request the provider does not bill (still counted)."""
    scope = scope_for(settings, cloud=cloud)
    label = CALL.get() or {}
    price_in = _micros_per_mtok(settings.openai_price_input_usd_per_mtok)
    price_out = _micros_per_mtok(settings.openai_price_output_usd_per_mtok)
    reserved = 0
    if scope == CLOUD and priced:
        reserved = ceiling(settings, max_output_tokens)
    try:
        return _reserve(
            settings,
            scope,
            label,
            model,
            images,
            max_output_tokens,
            reserved,
            price_in,
            price_out,
            cloud,
        )
    except OperationalError:
        raise BudgetRefusedError("budget_unavailable") from None  # no ledger, no request


def _reserve(
    settings: Settings,
    scope: str,
    label: dict[str, Any],
    model: str,
    images: int,
    max_output_tokens: int,
    reserved: int,
    price_in: int | None,
    price_out: int | None,
    cloud: bool,
) -> Ticket:
    with _factory(settings)() as db:
        ensure(db, scope, settings)
        conditions = [ProviderBudget.scope == scope]
        uncapped_local = scope == LOCAL and settings.local_request_limit == 0
        if not uncapped_local:
            conditions.append(ProviderBudget.requests_used < ProviderBudget.request_limit)
        if scope == CLOUD:
            conditions += [
                ProviderBudget.usd_micros_limit > 0,
                ProviderBudget.usd_micros_reserved + ProviderBudget.usd_micros_spent + reserved
                <= ProviderBudget.usd_micros_limit,
                ProviderBudget.paused.is_(False),
                or_(
                    ProviderBudget.approved_model.is_(None),
                    ProviderBudget.approved_model == model[:100],
                ),
            ]
            if reserved:
                conditions += [
                    or_(
                        ProviderBudget.approved_price_in.is_(None),
                        ProviderBudget.approved_price_in == price_in,
                    ),
                    or_(
                        ProviderBudget.approved_price_out.is_(None),
                        ProviderBudget.approved_price_out == price_out,
                    ),
                ]
        done = db.execute(
            update(ProviderBudget)
            .where(*conditions)
            .values(
                requests_used=ProviderBudget.requests_used + 1,
                usd_micros_reserved=ProviderBudget.usd_micros_reserved + reserved,
                updated_at=utcnow(),
            )
            .execution_options(synchronize_session=False)
        )
        if done.rowcount != 1:  # type: ignore[attr-defined]
            db.rollback()
            if scope != CLOUD:
                raise BudgetRefusedError("budget_exhausted")
            raise _why_held(db, settings, model, reserved, price_in, price_out)
        run_key = str(label.get("run_key") or "unscoped")[:80]
        purpose = str(label.get("purpose") or "unlabelled")[:40]
        question = label.get("question_id")
        attempt = 1 + (
            db.scalar(
                select(func.count())
                .select_from(ProviderRequest)
                .where(
                    ProviderRequest.run_key == run_key,
                    ProviderRequest.purpose == purpose,
                    ProviderRequest.question_id.is_(None)
                    if question is None
                    else ProviderRequest.question_id == int(question),
                )
            )
            or 0
        )
        row = ProviderRequest(
            scope=scope,
            run_key=run_key,
            purpose=purpose,
            model_name=model[:100],
            provenance=provenance(settings, cloud=cloud),
            script_id=label.get("script_id"),
            question_id=None if question is None else int(question),
            attempt=attempt,
            images=images,
            max_output_tokens=max_output_tokens,
            status="reserved",
            reserved_usd_micros=reserved,
            price_in_micros=price_in if scope == CLOUD else None,
            price_out_micros=price_out if scope == CLOUD else None,
        )
        db.add(row)
        db.commit()
        return Ticket(row.id, scope, reserved)


def _approval_changed(
    row: ProviderBudget, model: str, price_in: int | None, price_out: int | None
) -> bool:
    return any(
        approved is not None and approved != now
        for approved, now in (
            (row.approved_model, model[:100]),
            (row.approved_price_in, price_in),
            (row.approved_price_out, price_out),
        )
    )


def _why_held(
    db: Session,
    settings: Settings,
    model: str,
    needed: int,
    price_in: int | None,
    price_out: int | None,
) -> CloudHoldError:
    """Explain a refusal of the cloud scope, after the fact. It never permits anything."""
    row = db.scalars(select(ProviderBudget).where(ProviderBudget.scope == CLOUD)).one()
    if row.paused:
        return CloudHoldError("cloud_paused")
    if row.usd_micros_limit > 0 and _approval_changed(row, model, price_in, price_out):
        return CloudHoldError("approval_changed")
    open_now = db.scalar(
        select(func.coalesce(func.sum(ProviderRequest.reserved_usd_micros), 0)).where(
            ProviderRequest.scope == CLOUD,
            ProviderRequest.status == "reserved",
            ProviderRequest.created_at > utcnow() - _open_for(settings),
        )
    )
    settled = row.usd_micros_spent + row.usd_micros_reserved - (open_now or 0)
    if open_now and settled + needed <= row.usd_micros_limit:
        return CloudHoldError("budget_exhausted", IN_FLIGHT_SECONDS)
    return CloudHoldError("budget_exhausted")


def _open_for(settings: Settings) -> timedelta:
    """How long a request can still be waiting for its reply. Generous on purpose."""
    return timedelta(seconds=2 * settings.model_timeout_seconds + 120)


def cloud_row(db: Session) -> ProviderBudget | None:
    return db.scalar(select(ProviderBudget).where(ProviderBudget.scope == CLOUD))


def cloud_state(db: Session, settings: Settings) -> str:
    """Can cloud marking send a request now? Read only, no amounts: safe for every teacher.

    off | no_key | price_unknown | price_invalid | not_authorised | cloud_paused |
    approval_changed | budget_exhausted | ready"""
    if not settings.cloud_marking:
        return "off"
    if not settings.openai_key_valid:
        return "no_key"
    if settings.provider_simulation:
        return "ready"
    try:
        price_in, price_out = prices(settings)
        needed = ceiling(settings, settings.model_max_output_tokens)
    except CloudHoldError as exc:
        return exc.code
    row = cloud_row(db)
    if row is None or row.usd_micros_limit <= 0:
        return "cloud_paused" if row and row.paused else "not_authorised"
    if row.paused:
        return "cloud_paused"
    if _approval_changed(row, settings.openai_model, price_in, price_out):
        return "approval_changed"
    if row.usd_micros_spent + row.usd_micros_reserved + needed > row.usd_micros_limit:
        return "budget_exhausted"
    return "ready"


def require_open(settings: Settings) -> None:
    """Stop before any page is prepared when no request could be sent. ``reserve`` still
    decides every request; an amount that looks used up is left to it."""
    with session(settings) as db:
        state = cloud_state(db, settings)
    if state not in ("ready", "budget_exhausted"):
        raise CloudHoldError(state)


def mark_interrupted(settings: Settings) -> int:
    """Requests whose process died before the reply was recorded. Their cost is unknown, so
    each keeps its reservation. Only the label changes; no amount is released."""
    with _factory(settings)() as db:
        done = db.execute(
            update(ProviderRequest)
            .where(
                ProviderRequest.status == "reserved",
                ProviderRequest.created_at < utcnow() - _open_for(settings),
            )
            .values(status="unknown", error_code=INTERRUPTED)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return int(done.rowcount)  # type: ignore[attr-defined]


INTERRUPTED = "interrupted"


def settle(
    settings: Settings,
    ticket: Ticket,
    *,
    sent: bool,
    usage: dict[str, Any] | None = None,
    model_version: str | None = None,
    error: str | None = None,
) -> None:
    """Close a reservation. Not sent, or refused before any model ran: released. Sent with
    usage: priced at the prices in force at reservation. Sent without usage (lost reply,
    timeout, missing usage): ``unknown``, reservation kept as exposure."""
    with _factory(settings)() as db:
        row = db.get(ProviderRequest, ticket.id)
        if row is None or not (
            row.status == "reserved"
            # A very slow reply that did arrive after the request was labelled interrupted.
            or (row.status == "unknown" and row.error_code == INTERRUPTED)
        ):
            return
        row.model_version = model_version[:100] if model_version else row.model_version
        row.error_code = error[:60] if error else None
        row.settled_at = utcnow()
        raw_in = (usage or {}).get("input_tokens")
        raw_out = (usage or {}).get("output_tokens")
        # A reply always has input. A report of none is no report: never count it as free.
        known = type(raw_in) is int and type(raw_out) is int and raw_in > 0 and raw_out >= 0
        tokens_in = raw_in if isinstance(raw_in, int) else 0
        tokens_out = raw_out if isinstance(raw_out, int) else 0
        release, spend = 0, 0
        if not sent:
            row.status, release = "failed", row.reserved_usd_micros
        elif ticket.scope != CLOUD:
            row.status = "settled"
            row.cost_usd_micros = 0
            if known:
                row.input_tokens, row.output_tokens = tokens_in, tokens_out
        elif known and row.price_in_micros is not None and row.price_out_micros is not None:
            row.input_tokens, row.output_tokens = tokens_in, tokens_out
            spend = math.ceil(
                (tokens_in * row.price_in_micros + tokens_out * row.price_out_micros) / 1_000_000
            )
            row.cost_usd_micros = spend
            row.status = "settled"
            release = row.reserved_usd_micros
        else:
            row.status = "unknown"  # exposure stays reserved
        if release or spend:
            db.execute(
                update(ProviderBudget)
                .where(ProviderBudget.scope == ticket.scope)
                .values(
                    usd_micros_reserved=ProviderBudget.usd_micros_reserved - release,
                    usd_micros_spent=ProviderBudget.usd_micros_spent + spend,
                    updated_at=utcnow(),
                )
                .execution_options(synchronize_session=False)
            )
        db.commit()


def set_limits(settings: Settings, scope: str, *, requests: int, usd: float) -> None:
    """Owner action, local database only. Never called by Margin itself."""
    with _factory(settings)() as db:
        ensure(db, scope, settings)
        db.execute(
            update(ProviderBudget)
            .where(ProviderBudget.scope == scope)
            .values(request_limit=requests, usd_micros_limit=round(usd * 1_000_000))
        )
        db.commit()


def summary(db: Session) -> dict[str, Any]:
    """No-network preflight figures: limits, use, known spend and outstanding exposure."""
    out: dict[str, Any] = {}
    for b in db.scalars(select(ProviderBudget).order_by(ProviderBudget.scope)):
        exposure = db.scalar(
            select(func.coalesce(func.sum(ProviderRequest.reserved_usd_micros), 0)).where(
                ProviderRequest.scope == b.scope,
                ProviderRequest.status.in_(["reserved", "unknown"]),
            )
        )
        out[b.scope] = {
            "request_limit": b.request_limit,
            "requests_used": b.requests_used,
            "usd_limit": b.usd_micros_limit / 1_000_000,
            "usd_spent_known": b.usd_micros_spent / 1_000_000,
            "usd_outstanding_exposure": (exposure or 0) / 1_000_000,
            "unknown_requests": db.scalar(
                select(func.count())
                .select_from(ProviderRequest)
                .where(ProviderRequest.scope == b.scope, ProviderRequest.status == "unknown")
            ),
        }
    return out
