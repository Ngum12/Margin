"""Is the background worker running, and can the model server be reached? Shown to teachers so
the app says what is wrong instead of waiting silently."""

from dataclasses import dataclass
from datetime import date, timedelta
from threading import Lock
from time import monotonic

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.ollama_client import OllamaClient
from app.ai.openai_client import OpenAIClient
from app.ai.types import ModelOutputInvalidError, ModelUnavailableError
from app.clock import utcnow
from app.config import Settings
from app.db.models import WorkerHeartbeat

WORKER_ONLINE_WITHIN = timedelta(seconds=60)
MODEL_CHECK_TIMEOUT_SECONDS = 3.0


@dataclass(frozen=True)
class ModelServerStatus:
    backend: str
    reachable: bool
    reader_model_installed: bool
    marker_model_installed: bool
    marker_shutdown_date: date | None = None


def worker_online(db: Session) -> bool:
    last = db.scalar(select(func.max(WorkerHeartbeat.seen_at)))
    return last is not None and utcnow() - last < WORKER_ONLINE_WITHIN


# Dashboard polling must not issue one external request per teacher every five seconds.
_probe_lock = Lock()
_probe: tuple[Settings, float, tuple[bool, date | None]] | None = None


def forget_cloud_probe() -> None:
    """After an administrator's own test: show its outcome, not the remembered one."""
    global _probe
    with _probe_lock:
        _probe = None


def _cloud_access(settings: Settings) -> tuple[bool, date | None]:
    global _probe
    with _probe_lock:
        if _probe and _probe[0] is settings and monotonic() < _probe[1]:
            return _probe[2]
        info: tuple[bool, date | None]
        try:
            from app.services import budget

            with budget.call(purpose="metadata_probe", run_key="system_status"):
                info = True, OpenAIClient(settings).shutdown_date()
        except (ModelUnavailableError, ModelOutputInvalidError):
            info = False, None
        _probe = settings, monotonic() + 60, info
        return info


def model_server_status(settings: Settings, cloud_state: str | None = None) -> ModelServerStatus:
    """``cloud_state``: from ``budget.cloud_state``. When it is not "ready" no request may be
    sent, so none is attempted."""
    if settings.ai_backend == "mock":
        return ModelServerStatus("mock", True, True, True)
    backend = "openai" if settings.cloud_marking else "ollama"
    ask = settings.cloud_marking and cloud_state in (None, "ready")
    cloud_ok, shutdown = _cloud_access(settings) if ask else (False, None)
    client = OllamaClient(settings.model_base_url, MODEL_CHECK_TIMEOUT_SECONDS)
    try:
        models = client.list_models()
    except ModelUnavailableError:
        return ModelServerStatus(backend, False, False, cloud_ok, shutdown)

    def installed(name: str) -> bool:
        return name in models or f"{name}:latest" in models

    return ModelServerStatus(
        backend,
        True,
        installed(settings.reader_model),
        cloud_ok if settings.cloud_marking else installed(settings.marker_model),
        shutdown,
    )
