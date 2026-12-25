"""v10.1 G-D02-3: every model request is ledgered with its purpose (C13 needs requests by
purpose). A request without one is recorded as "unlabelled"; this keeps that from happening.
"""

import ast
import contextlib
from pathlib import Path
from typing import Any

from app.services import budget

APP = Path(__file__).resolve().parents[1] / "app"
TRANSPORTS = {"ai/ollama_client.py", "ai/openai_client.py"}


def _labels(node: ast.With) -> bool:
    for item in node.items:
        call = item.context_expr
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "call"
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "budget"
            and any(k.arg == "purpose" for k in call.keywords)
        ):
            return True
    return False


def _unlabelled_chat_calls() -> list[str]:
    found = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        if rel in TRANSPORTS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        stack: list[tuple[ast.AST, bool]] = [(tree, False)]
        while stack:
            node, labelled = stack.pop()
            if isinstance(node, ast.With) and _labels(node):
                labelled = True
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "chat_json"
                and not labelled
            ):
                found.append(f"{rel}:{node.lineno}")
            stack += [(child, labelled) for child in ast.iter_child_nodes(node)]
    return found


def test_every_local_model_call_site_names_its_purpose() -> None:
    assert _unlabelled_chat_calls() == []


def test_model_list_lookups_are_labelled_as_metadata(monkeypatch: Any) -> None:
    from app.ai import ollama_client

    seen: list[str | None] = []

    def reserve(*_: Any, **__: Any) -> None:
        seen.append((budget.CALL.get() or {}).get("purpose"))
        raise budget.BudgetRefusedError("stop before any connection")

    monkeypatch.setattr(budget, "reserve", reserve)
    client = ollama_client.OllamaClient("http://127.0.0.1:9", 1.0, settings=object())  # type: ignore[arg-type]
    with contextlib.suppress(budget.BudgetRefusedError):
        client.list_models()
    with budget.call(purpose="candidate_read"), contextlib.suppress(budget.BudgetRefusedError):
        client.list_models()
    assert seen == ["model_metadata", "model_metadata"]
