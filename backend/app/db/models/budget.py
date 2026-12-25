"""v10.1 (G-D02-3): one persistent, shared provider budget and a per-request ledger.

Every model dispatch reserves against ``ProviderBudget`` with a single conditional UPDATE
before any byte is sent, so separate worker processes share the same limits. A request
whose cost cannot be known keeps its conservative reservation as outstanding exposure: a
lost reply is never assumed to be free. No prompt, image, transcript, key or name is stored.
"""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.clock import utcnow
from app.db.base import Base, IdMixin, UTCDateTime


class ProviderBudget(IdMixin, Base):
    __tablename__ = "provider_budget"

    # "cloud" for the opt-in external provider, "local" for the LAN model server.
    scope: Mapped[str] = mapped_column(String(20), unique=True)
    request_limit: Mapped[int] = mapped_column(Integer, default=0)
    # Millionths of a US dollar. A zero limit refuses every paid request.
    usd_micros_limit: Mapped[int] = mapped_column(BigInteger, default=0)
    requests_used: Mapped[int] = mapped_column(Integer, default=0)
    usd_micros_reserved: Mapped[int] = mapped_column(BigInteger, default=0)
    usd_micros_spent: Mapped[int] = mapped_column(BigInteger, default=0)
    # An administrator's pause: refuses every new request of this scope at once.
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    # What the administrator approved together with the amount. A different model or price
    # needs a new approval. Null: no such restriction (limits set outside the dashboard).
    approved_model: Mapped[str | None] = mapped_column(String(100))
    approved_price_in: Mapped[int | None] = mapped_column(BigInteger)
    approved_price_out: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class ProviderRequest(IdMixin, Base):
    __tablename__ = "provider_request"

    scope: Mapped[str] = mapped_column(String(20), index=True)
    run_key: Mapped[str] = mapped_column(String(80), index=True)
    purpose: Mapped[str] = mapped_column(String(40))
    model_name: Mapped[str] = mapped_column(String(100))
    model_version: Mapped[str | None] = mapped_column(String(100))
    provenance: Mapped[str] = mapped_column(String(20))
    script_id: Mapped[int | None] = mapped_column(ForeignKey("script.id"))
    question_id: Mapped[int | None] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    images: Mapped[int] = mapped_column(Integer, default=0)
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # reserved -> settled | failed | unknown. "unknown" keeps its reservation as exposure.
    status: Mapped[str] = mapped_column(String(20), default="reserved", index=True)
    reserved_usd_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    # Prices in force at reservation (micro-USD per million tokens); null when unknown.
    price_in_micros: Mapped[int | None] = mapped_column(BigInteger)
    price_out_micros: Mapped[int | None] = mapped_column(BigInteger)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class ProviderReply(IdMixin, Base):
    """A paid reply kept only until its question is stored as mark decisions.

    When a question stops half way (budget used up, pause, crash), the replies already paid
    for are used again on resume instead of being bought twice. Deleted with the question's
    checkpoint. It holds the same kind of content as ``MarkDecision.evidence``."""

    __tablename__ = "provider_reply"
    __table_args__ = (UniqueConstraint("run_key", "question_id", "purpose", "ordinal"),)

    script_id: Mapped[int] = mapped_column(Integer, index=True)
    run_key: Mapped[str] = mapped_column(String(80))
    question_id: Mapped[int] = mapped_column(Integer)
    purpose: Mapped[str] = mapped_column(String(40))
    # The nth request with this purpose in the question; a retry is a different ordinal.
    ordinal: Mapped[int] = mapped_column(Integer)
    # SHA-256 of the exact request. Any change in prompt, guide, model or image is a new request.
    request_hash: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str] = mapped_column(String(100))
    reply: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
