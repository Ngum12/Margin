"""Opt-in Responses API transport. Fixed HTTPS destination, no redirects or SDK retries."""

import base64
import http.client
import json
import re
from datetime import date
from typing import TYPE_CHECKING, Any

from app.ai.types import (
    ModelCallTimeoutError,
    ModelInfo,
    ModelOutputInvalidError,
    ModelUnavailableError,
)
from app.config import Settings

if TYPE_CHECKING:
    from app.services.paid_replies import Replies

_MAX_RESPONSE = 2 * 1024 * 1024
_REAL_CONNECTION = http.client.HTTPSConnection


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


class OpenAIClient:
    """One instance per marking job. Never include remote errors or credentials in logs."""

    def __init__(self, settings: Settings) -> None:
        if not settings.cloud_marking or not settings.openai_key_valid:
            raise ModelUnavailableError("openai_not_configured")
        self._settings = settings
        self.name = settings.openai_model
        self._version: str | None = None

    def _request(self, body: dict[str, Any] | None) -> dict[str, Any]:
        from app.services import budget

        settings = self._settings
        images = (
            sum(1 for part in body["input"][0]["content"] if part.get("type") == "input_image")
            if body
            else 0
        )
        tokens = int(body.get("max_output_tokens", 0)) if body else 0
        # v10.1 (G-D02-3): bounded before dispatch, then one shared reservation.
        if images > settings.openai_max_images or tokens > settings.model_max_output_tokens:
            raise budget.BudgetRefusedError("request_bounds")
        if settings.provider_simulation and http.client.HTTPSConnection is _REAL_CONNECTION:
            # v10.2: simulated work has no dollar limit, so it must never reach the provider.
            raise budget.BudgetRefusedError("simulation_transport")
        ticket = budget.reserve(
            settings,
            cloud=True,
            model=self.name,
            images=images,
            max_output_tokens=tokens,
            priced=body is not None,
        )
        key = settings.openai_api_key.get_secret_value()
        timeout = settings.model_timeout_seconds if body else 3
        sent = False
        obj: dict[str, Any] | None = None
        error: str | None = None
        try:
            connection = http.client.HTTPSConnection("api.openai.com", 443, timeout=timeout)
            try:
                try:
                    connection.connect()
                except (OSError, http.client.HTTPException):
                    error = "openai_connection"
                    raise ModelUnavailableError("openai_connection") from None
                sent = True  # from here a request may have reached the provider
                connection.request(
                    "POST" if body else "GET",
                    "/v1/responses" if body else "/v1/models/" + self.name,
                    body=json.dumps(body).encode() if body else None,
                    headers={
                        "Authorization": "Bearer " + key,
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                if response.status != 200:
                    error = f"openai_http_{response.status}"
                    # Refused before any model ran: nothing to bill. Every other failure may
                    # have been billed and keeps its reservation.
                    sent = response.status not in budget.REJECTED_UNBILLED
                    if response.status in (401, 403):
                        # A wrong key or missing permission never fixes itself: wait, don't fail.
                        raise budget.CloudHoldError(error, budget.CREDENTIAL_SECONDS)
                    raise ModelUnavailableError(error)
                data = response.read(_MAX_RESPONSE + 1)
            except TimeoutError:
                error = "openai_timeout"
                raise ModelCallTimeoutError from None
            except (OSError, http.client.HTTPException):
                error = "openai_connection"
                raise ModelUnavailableError("openai_connection") from None
            finally:
                connection.close()
            if len(data) > _MAX_RESPONSE:
                error = "openai_oversize"
                raise ModelOutputInvalidError("openai_oversize")
            try:
                parsed = json.loads(data, object_pairs_hook=_unique)
            except (ValueError, RecursionError):
                error = "openai_json"
                raise ModelOutputInvalidError("openai_json") from None
            if not isinstance(parsed, dict):
                error = "openai_envelope"
                raise ModelOutputInvalidError("openai_envelope")
            obj = parsed
            return obj
        finally:
            usage = obj.get("usage") if obj else None
            budget.settle(
                settings,
                ticket,
                sent=sent,
                usage=usage if isinstance(usage, dict) else None,
                model_version=str(obj.get("model")) if obj and obj.get("model") else None,
                error=error,
            )

    def shutdown_date(self) -> date | None:
        """Probe access without sending school data. A missing field is no guarantee."""
        data = self._request(None)
        if data.get("id") != self.name:
            raise ModelUnavailableError("openai_metadata_mismatch")
        announced = data.get("shutdown_date")
        if announced is None:
            return None
        try:
            return date.fromisoformat(announced)
        except (ValueError, TypeError):
            raise ModelOutputInvalidError("openai_metadata_invalid") from None

    @property
    def model(self) -> ModelInfo:
        return ModelInfo(self.name, "openai:" + (self._version or self.name), "openai")

    def inspect(self, prompt: str, schema: dict[str, Any], images: list[bytes]) -> str:
        from app.services import budget

        if not images:
            raise ModelOutputInvalidError("missing_crop")
        parts = [
            {
                "type": "input_image",
                "detail": "high",
                "image_url": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii"),
            }
            for image in images
        ]
        body = {
            "model": self.name,
            "store": False,
            "max_output_tokens": self._settings.model_max_output_tokens,
            "instructions": prompt,
            "input": [{"role": "user", "content": parts}],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "mark_question",
                    "strict": True,
                    "schema": schema,
                }
            },
        }
        # A reply already paid for in this unfinished question is used again, never bought twice.
        replies: Replies | None = (budget.CALL.get() or {}).get("replies")
        slot = replies.slot(body) if replies else None
        if replies and slot and (kept := replies.find(slot)):
            if self._version and self._version != kept.model_version:
                raise ModelUnavailableError("openai_version_changed")
            self._version = kept.model_version
            return kept.reply
        data = self._request(body)
        if data.get("status") != "completed" or data.get("error") is not None:
            raise ModelOutputInvalidError("openai_incomplete")
        actual = data.get("model")
        if (
            not isinstance(actual, str)
            or not re.fullmatch(re.escape(self.name) + r"(?:-\d{4}-\d{2}-\d{2})?", actual)
            or (self._version and self._version != actual)
        ):
            raise ModelUnavailableError("openai_version_changed")
        self._version = actual
        output = data.get("output")
        if not isinstance(output, list) or not all(isinstance(item, dict) for item in output):
            raise ModelOutputInvalidError("openai_output")
        messages = [item for item in output if item.get("type") != "reasoning"]
        if (
            len(messages) != 1
            or messages[0].get("type") != "message"
            or messages[0].get("role") != "assistant"
            or messages[0].get("status") != "completed"
        ):
            raise ModelOutputInvalidError("openai_message")
        content = messages[0].get("content")
        if (
            not isinstance(content, list)
            or len(content) != 1
            or not isinstance(content[0], dict)
            or content[0].get("type") != "output_text"
        ):
            raise ModelOutputInvalidError("openai_refusal")
        raw = content[0].get("text")
        if not isinstance(raw, str):
            raise ModelOutputInvalidError("openai_text")
        try:
            json.loads(raw, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise ModelOutputInvalidError("openai_points") from None
        if replies and slot:
            replies.keep(slot, actual, raw)
        return raw
