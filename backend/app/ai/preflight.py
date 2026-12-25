"""v10.1 (G-D02-3): no-network provider preflight.

    uv run python -m app.ai.preflight

Prints every provider path, its bounds, the shared budget and any outstanding exposure,
from the local configuration and database only. It opens no socket, sends no request and
never prints a key. A price that is not configured is reported as unknown: paid dispatch is
then refused, and no price is ever filled in.
"""

import json
import sys
from typing import Any

from app.config import Settings

PATHS = (
    {
        "path": "cloud marking reads (first, second, third, rechecks)",
        "transport": "app.ai.openai_client.OpenAIClient._request POST /v1/responses",
        "scope": "cloud (live) or simulated",
        "billed": True,
    },
    {
        "path": "cloud model metadata probe (system status)",
        "transport": "app.ai.openai_client.OpenAIClient._request GET /v1/models/{model}",
        "scope": "cloud (live) or simulated",
        "billed": False,
    },
    {
        "path": "school model server: transcription, name and candidate reads, roster and "
        "guide extraction, local marking, model list",
        "transport": "app.ai.ollama_client.OllamaClient._request",
        "scope": "local or simulated",
        "billed": False,
    },
)


def report(settings: Settings) -> dict[str, Any]:
    from sqlalchemy.exc import OperationalError

    from app.db.session import make_engine, make_sessionmaker
    from app.services import budget

    prices = {
        "input_usd_per_mtok": settings.openai_price_input_usd_per_mtok,
        "output_usd_per_mtok": settings.openai_price_output_usd_per_mtok,
    }
    known = all(v is not None for v in prices.values())
    try:
        engine = make_engine(settings)
        with make_sessionmaker(engine)() as db:
            ledger: dict[str, Any] | str = budget.summary(db)
        engine.dispose()
    except OperationalError:
        ledger = "no budget table: run the database migration first; every request is refused"
    return {
        "network": "none (this preflight opens no connection)",
        "simulation_label": settings.provider_simulation or None,
        "cloud_marking_selected": settings.cloud_marking,
        "cloud_key_present": settings.openai_key_valid,
        "prices": prices if known else "unknown: paid dispatch refused",
        "bounds": {
            "max_images_per_request": settings.openai_max_images,
            "max_output_tokens": settings.model_max_output_tokens,
            "timeout_seconds": settings.model_timeout_seconds,
            "output_retries": settings.model_output_retries,
            "parallel_questions": settings.openai_parallel_questions,
            "reserve_input_tokens": settings.openai_reserve_input_tokens,
        },
        "paths": PATHS,
        "budget": ledger,
    }


def main() -> int:
    print(json.dumps(report(Settings()), indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
