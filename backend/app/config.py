"""Application settings, loaded from environment variables (prefix ``MARGIN_``) or a local ``.env``.

Every setting here must also be documented in ``.env.example`` at the repository root.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MARGIN_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    env: Literal["development", "production", "test"] = "development"
    student_public_host: str = ""
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Uploaded scans, page images, logs and the database live here. Never publicly served.
    data_dir: Path = REPO_ROOT / "data"

    # Built frontend (``npm run build`` output). Served by the backend when it exists.
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    # School model server for identity, transcription and optional local marking.
    model_base_url: str = "http://127.0.0.1:11434"
    # Refuse to start with a public model host unless explicitly allowed (D-040).
    allow_public_model_host: bool = False

    # AI backend: "mock" (deterministic, no model server) or "ollama".
    ai_backend: Literal["mock", "ollama"] = "mock"
    # Selecting openai explicitly allows answer crops and the question rubric to leave school.
    marking_provider: Literal["ollama", "openai"] = "ollama"
    openai_model: str = Field(default="gpt-6-luna", pattern=r"^gpt-[A-Za-z0-9._-]{1,70}$")
    openai_direct_named: bool = False
    openai_parallel_questions: int = Field(default=4, ge=1, le=8)
    openai_api_key: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    # Instruct variants: the plain qwen3-vl tags are "thinking" models (D-046). 4B chosen for a
    # laptop-class machine by the evaluation (D-048).
    reader_model: str = "qwen3-vl:4b-instruct"
    marker_model: str = "qwen3-vl:4b-instruct"
    # Seconds to wait for one model reply; slow machines may need a lot (see the Phase 3 report).
    model_timeout_seconds: int = Field(default=300, ge=5)
    # Extra attempts when the model replies with output that fails validation.
    model_output_retries: int = Field(default=2, ge=0, le=5)
    # Models with a "thinking" mode (e.g. Qwen3-VL) reason before replying when this is true.
    # Off by default: much faster on modest hardware; see docs/DECISIONS.md D-046.
    model_think: bool = False
    # How the Marker cites evidence (D-047): "quote" = the model copies the student's words and
    # Margin checks they are verbatim; "lines" = the model gives line numbers and Margin copies
    # those lines itself, so evidence can never be paraphrased.
    # Owner, 2026-10-15 (D-059): line numbers by default; "quote" stays available.
    marker_evidence: Literal["quote", "lines"] = "lines"
    # Hard cap on tokens per model reply: a model that rambles (or reasons at length) is cut off
    # and its reply treated as invalid, instead of occupying the machine for many minutes.
    model_max_output_tokens: int = Field(default=2048, ge=64)
    # Model context window (prompt + image + reply). Ollama's default of 4096 is too small for a
    # page image plus prompt plus reply.
    model_context_tokens: int = Field(default=8192, ge=2048)
    # v10.1 (G-D02-3): one shared provider budget, checked before every dispatch.
    # A non-empty label marks a test or evaluation transport: requests are ledgered as
    # SIMULATED under their own scope, never as live spend, and production refuses to start.
    provider_simulation: str = Field(default="", max_length=80)
    # Request cap of the simulated scope (created on first use).
    simulated_request_limit: int = Field(default=1_000_000, ge=0)
    # Request cap of the school model server; 0 means uncapped (no cost; still ledgered).
    local_request_limit: int = Field(default=0, ge=0)
    # Live prices in US dollars per million tokens. Unknown (None) refuses every paid request:
    # Margin never assumes a price. Reservations use the conservative input ceiling below.
    openai_price_input_usd_per_mtok: float | None = Field(
        default=None, gt=0, le=10_000, allow_inf_nan=False
    )
    openai_price_output_usd_per_mtok: float | None = Field(
        default=None, gt=0, le=10_000, allow_inf_nan=False
    )
    openai_reserve_input_tokens: int = Field(default=40_000, ge=1_000)
    # Hard bounds on one cloud request.
    openai_max_images: int = Field(default=8, ge=1, le=16)
    # Page images are shrunk to at most this many pixels on the long side before sending.
    reader_max_image_px: int = Field(default=1600, ge=512, le=4000)
    # Orientation layer c (Phase 4, owner change 1): the Reader judges which way up each answer
    # page is in the same call; a page judged not upright with at least this confidence is
    # turned and read once more. "off" ignores the judgement.
    # Off by default (owner, 2026-10-15): qwen3-vl:4b-instruct detected no turned page in the
    # orientation evaluation. Re-enable only for a model that passes `evaluate --orientation`.
    orientation_check: Literal["reader", "off"] = "off"
    orientation_min_confidence: float = Field(default=0.8, ge=0.5, le=1.0)
    # Question papers (D-077): read only the answer boxes, each under its question label, when
    # both codes on the page are found; otherwise the whole page (header masked) is read.
    paper_box_reading: bool = True
    # Mock models only: artificial delay per call in seconds (demos and tests).
    mock_delay_seconds: float = Field(default=0.0, ge=0)

    # Background jobs.
    job_max_attempts: int = Field(default=6, ge=1)
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    # A running job whose worker has not sent a heartbeat for this long is treated as abandoned
    # (crash, power cut) and run again. The worker heartbeats at a third of this interval.
    job_stale_seconds: float = Field(default=120.0, ge=1)

    # Session cookies carry the `Secure` flag (sent over HTTPS only). Unset means: on in
    # production, off in development and test. See docs/DECISIONS.md D-016.
    cookie_secure: bool | None = None

    # Production refuses to start with insecure cookies unless this is explicitly true.
    # Only for a deliberate, temporary plain-HTTP deployment on a trusted network.
    allow_insecure_cookies_in_production: bool = False

    # SQLAlchemy URL. Unset: SQLite file at <data_dir>/margin.db.
    database_url: str | None = None

    # Sessions end after this much inactivity, and in any case after the absolute lifetime.
    session_idle_minutes: int = Field(default=120, ge=5)
    session_absolute_hours: int = Field(default=12, ge=1)

    # Sign-in throttling: this many failures for a username within the window blocks
    # further attempts until the window has passed.
    login_max_failures: int = Field(default=5, ge=1)
    login_failure_window_minutes: int = Field(default=15, ge=1)

    # Scanned PDF uploads. Rendering runs in a child process that is killed after the timeout.
    max_upload_mb: int = Field(default=500, ge=1)
    max_pdf_pages: int = Field(default=1000, ge=1)
    render_timeout_seconds: int = Field(default=900, ge=1)
    # Page images: resolution and JPEG quality (D-031).
    page_dpi: int = Field(default=200, ge=100, le=400)
    page_jpeg_quality: int = Field(default=90, ge=50, le=100)

    @field_validator(
        "openai_price_input_usd_per_mtok", "openai_price_output_usd_per_mtok", mode="before"
    )
    @classmethod
    def _blank_price_is_missing(cls, value: object) -> object:
        """An empty line in .env means "not set", never zero."""
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def cloud_marking(self) -> bool:
        return self.ai_backend == "ollama" and self.marking_provider == "openai"

    @property
    def openai_key_valid(self) -> bool:
        key = self.openai_api_key.get_secret_value()
        return bool(key and key.isascii() and key.isprintable() and " " not in key)

    @property
    def active_marker(self) -> str:
        if self.ai_backend == "mock":
            return "mock"
        return self.openai_model if self.cloud_marking else self.marker_model

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'margin.db').as_posix()}"

    @property
    def session_cookie_secure(self) -> bool:
        if self.cookie_secure is None:
            return self.env == "production"
        return self.cookie_secure


@lru_cache
def get_settings() -> Settings:
    return Settings()
