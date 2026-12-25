"""The administrator's control of cloud marking (v10.2): amount, pause and connection test.

- The authorised amount starts at USD 0.00 and only an administrator changes it here.
- An increase needs explicit confirmation, valid credentials and valid prices, and names the
  amount it replaces, so two administrators (or a repeated click) can never add up by accident.
- Every change is written to the append-only audit log in the same transaction.
- Nothing here, in the audit log or in a reply contains the key. Only its presence is shown.
- Margin counts what it sends. It cannot limit what the provider bills: a hard limit belongs
  in the provider's own project settings as well."""

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from PIL import Image, ImageDraw
from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.ai.openai_client import OpenAIClient
from app.ai.types import ModelOutputInvalidError, ModelUnavailableError
from app.clock import utcnow
from app.config import Settings
from app.db.models import AuditEvent, ProviderBudget, ProviderRequest, User
from app.errors import ConflictError, ValidationFailedError
from app.services import audit, budget, jobs, system_status
from app.services.access import require_admin

ENTITY = "provider_budget"
MICROS = 1_000_000
# The amount is what limits spending. The request count is only a backstop against a loop.
REQUEST_BACKSTOP = 1_000_000
TEST_TIMEOUT_SECONDS = 60
HISTORY = 20


@dataclass(frozen=True)
class Change:
    at: datetime
    by: str | None
    action: str
    old: dict[str, Any] | None
    new: dict[str, Any] | None


@dataclass(frozen=True)
class Overview:
    provider: str
    model: str
    state: str
    key_configured: bool
    simulated: bool
    paused: bool
    price_in: int | None
    price_out: int | None
    request_ceiling: int | None
    limit: int
    spent: int
    pending: int
    unconfirmed: int
    unconfirmed_requests: int
    requests: int
    waiting_jobs: int
    last_problem: str | None
    last_problem_at: datetime | None
    history: list[Change]

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.spent - self.pending - self.unconfirmed)


def problem(code: str) -> str:
    """The kind of failure, for a plain explanation. Never the provider's own text."""
    if code == "openai_http_401":
        return "credentials"
    if code == "openai_http_403":
        return "permission"
    if code in ("openai_http_404", "openai_metadata_mismatch", "openai_version_changed"):
        return "model"
    if code == "openai_http_429":
        return "quota"
    if code == "openai_http_400":
        return "rejected"
    if code.startswith("openai_http_"):
        return "service"
    if code in ("openai_connection", "openai_timeout", "timeout"):
        return "network"
    if code == budget.INTERRUPTED:
        return "interrupted"
    if code in (
        "budget_exhausted",
        "cloud_paused",
        "approval_changed",
        "price_unknown",
        "price_invalid",
    ):
        return code
    return "reply"


def _exposure(db: Session, status: str) -> int:
    return int(
        db.scalar(
            select(func.coalesce(func.sum(ProviderRequest.reserved_usd_micros), 0)).where(
                ProviderRequest.scope == budget.CLOUD, ProviderRequest.status == status
            )
        )
        or 0
    )


def overview(db: Session, actor: User, settings: Settings) -> Overview:
    require_admin(actor)
    row = budget.cloud_row(db)
    price_in: int | None = None
    price_out: int | None = None
    ceiling: int | None = None
    try:
        price_in, price_out = budget.prices(settings)
        ceiling = budget.ceiling(settings, settings.model_max_output_tokens)
    except budget.CloudHoldError:
        pass  # shown as "not configured"
    last = db.scalar(
        select(ProviderRequest)
        .where(ProviderRequest.scope == budget.CLOUD)
        .order_by(ProviderRequest.id.desc())
        .limit(1)
    )
    failing = last if last and last.error_code else None
    events = db.execute(
        select(AuditEvent, User.display_name)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.entity_type == ENTITY)
        .order_by(AuditEvent.id.desc())
        .limit(HISTORY)
    ).all()
    return Overview(
        provider=settings.marking_provider if settings.ai_backend == "ollama" else "mock",
        model=settings.openai_model if settings.cloud_marking else settings.active_marker,
        state=budget.cloud_state(db, settings),
        key_configured=settings.openai_key_valid,
        simulated=bool(settings.provider_simulation),
        paused=bool(row and row.paused),
        price_in=price_in,
        price_out=price_out,
        request_ceiling=ceiling,
        limit=row.usd_micros_limit if row else 0,
        spent=row.usd_micros_spent if row else 0,
        pending=_exposure(db, "reserved"),
        unconfirmed=_exposure(db, "unknown"),
        unconfirmed_requests=db.scalar(
            select(func.count())
            .select_from(ProviderRequest)
            .where(ProviderRequest.scope == budget.CLOUD, ProviderRequest.status == "unknown")
        )
        or 0,
        requests=row.requests_used if row else 0,
        waiting_jobs=len(jobs.held(db)),
        last_problem=problem(failing.error_code or "") if failing else None,
        last_problem_at=failing.created_at if failing else None,
        history=[
            Change(e.created_at, name, e.action, e.old_value, e.new_value) for e, name in events
        ],
    )


def _row(db: Session, settings: Settings) -> ProviderBudget:
    budget.ensure(db, budget.CLOUD, settings)
    return db.scalars(select(ProviderBudget).where(ProviderBudget.scope == budget.CLOUD)).one()


def _require_configured(settings: Settings) -> tuple[int, int]:
    if not settings.cloud_marking:
        raise ConflictError("Cloud marking is not selected", code="cloud.not_selected")
    if not settings.openai_key_valid:
        raise ConflictError("No API key is configured", code="cloud.key_missing")
    try:
        return budget.prices(settings)
    except budget.CloudHoldError:
        raise ConflictError("Model prices are not configured", code="cloud.price_missing") from None


def _usd(micros: int) -> str:
    return f"{Decimal(micros) / MICROS:.2f}"


def set_budget(
    db: Session,
    actor: User,
    settings: Settings,
    *,
    limit: Decimal,
    expected: Decimal,
    confirm: bool,
) -> None:
    """Replace the total authorised amount. Keeping the same amount approves a new model or
    price. Lowering it (also to zero) is always possible and needs no credentials."""
    require_admin(actor)
    row = _row(db, settings)
    new, old = int(limit * MICROS), int(expected * MICROS)
    if new == old == row.usd_micros_limit == 0:
        return
    approval: dict[str, Any] = {}
    details: dict[str, Any] = {}
    if new > 0 and new >= old:
        price_in, price_out = _require_configured(settings)
        if not confirm:
            raise ValidationFailedError(
                "Confirm the authorised amount", code="cloud.confirmation_required"
            )
        approval = {
            "approved_model": settings.openai_model,
            "approved_price_in": price_in,
            "approved_price_out": price_out,
        }
        details = {
            "model": settings.openai_model,
            "price_input_usd_per_mtok": settings.openai_price_input_usd_per_mtok,
            "price_output_usd_per_mtok": settings.openai_price_output_usd_per_mtok,
        }
    changed = db.execute(
        update(ProviderBudget)
        .where(ProviderBudget.id == row.id, ProviderBudget.usd_micros_limit == old)
        .values(
            usd_micros_limit=new,
            request_limit=ProviderBudget.requests_used + REQUEST_BACKSTOP if new else 0,
            updated_at=utcnow(),
            **approval,
        )
        .execution_options(synchronize_session=False)
    )
    if not isinstance(changed, CursorResult) or changed.rowcount != 1:
        raise ConflictError("The amount changed since it was shown", code="cloud.budget_changed")
    audit.record(
        db,
        actor=actor,
        entity_type=ENTITY,
        entity_id=row.id,
        action="budget_increased"
        if new > old
        else "budget_reduced"
        if new < old
        else "budget_approved",
        old_value={"limit_usd": _usd(old)},
        new_value={"limit_usd": _usd(new), **details},
    )
    if approval:
        jobs.release_held(db)


def set_paused(db: Session, actor: User, settings: Settings, paused: bool) -> None:
    """Takes effect at the next request of every process. Requests already sent finish."""
    require_admin(actor)
    row = _row(db, settings)
    if row.paused is paused:
        return
    db.execute(
        update(ProviderBudget)
        .where(ProviderBudget.id == row.id)
        .values(paused=paused, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    audit.record(
        db,
        actor=actor,
        entity_type=ENTITY,
        entity_id=row.id,
        action="cloud_paused" if paused else "cloud_resumed",
        old_value={"paused": not paused},
        new_value={"paused": paused},
    )
    if not paused:
        jobs.release_held(db)


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    problem: str | None
    cost: int | None


def _test_image() -> bytes:
    image = Image.new("RGB", (96, 48), "white")
    ImageDraw.Draw(image).text((20, 16), "MARGIN", fill="black")
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


_TEST_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def check_connection(
    db: Session, actor: User, settings: Settings, *, paid: bool, approved_micros: int
) -> CheckResult:
    """An administrator's explicit check. The free one reads the model's description. The paid
    one sends a generated picture, never school data, through the same ledger and limits."""
    require_admin(actor)
    _require_configured(settings)
    if paid and approved_micros < budget.ceiling(settings, settings.model_max_output_tokens):
        raise ConflictError("Approve the cost of this test", code="cloud.test_approval")
    entity_id = _row(db, settings).id
    db.commit()  # the ledger writes on its own connection: hold no lock while it does
    short = settings.model_copy(
        update={"model_timeout_seconds": min(settings.model_timeout_seconds, TEST_TIMEOUT_SECONDS)}
    )
    code: str | None = None
    before = db.scalar(select(func.max(ProviderRequest.id))) or 0
    with budget.call(purpose="connection_test", run_key="admin_test"):
        try:
            client = OpenAIClient(short)
            if paid:
                client.inspect(
                    "Connection test. Reply with ok = true.", _TEST_SCHEMA, [_test_image()]
                )
            else:
                client.shutdown_date()
        except (ModelUnavailableError, ModelOutputInvalidError) as exc:
            code = str(exc)
    cost = db.scalar(
        select(ProviderRequest.cost_usd_micros)
        .where(ProviderRequest.run_key == "admin_test", ProviderRequest.id > before)
        .order_by(ProviderRequest.id.desc())
        .limit(1)
    )
    result = CheckResult(code is None, problem(code) if code else None, cost if paid else None)
    audit.record(
        db,
        actor=actor,
        entity_type=ENTITY,
        entity_id=entity_id,
        action="connection_tested",
        new_value={"paid": paid, "ok": result.ok, "problem": result.problem},
    )
    if result.ok:
        jobs.release_held(db)
    system_status.forget_cloud_probe()
    return result
