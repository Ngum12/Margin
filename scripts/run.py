#!/usr/bin/env python3
"""Start the Marking Assistant with one command. Standard library only.

    python scripts/run.py           # production mode: build frontend if needed, serve it,
                                    # and run the background worker
    python scripts/run.py --dev     # development: FastAPI with reload + Vite dev server
    python scripts/run.py --rebuild # force a fresh frontend build first

Host and port come from MARGIN_HOST / MARGIN_PORT (or .env), defaulting to 127.0.0.1:8000.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PRICES = ("MARGIN_OPENAI_PRICE_INPUT_USD_PER_MTOK", "MARGIN_OPENAI_PRICE_OUTPUT_USD_PER_MTOK")


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        sys.exit(f"error: `{name}` not found on PATH. See CLAUDE.md for setup instructions.")
    return path


def _read_dotenv() -> dict[str, str]:
    values: dict[str, str] = {}
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _frontend_is_stale() -> bool:
    index = FRONTEND / "dist" / "index.html"
    if not index.is_file():
        return True
    built = index.stat().st_mtime
    sources = [FRONTEND / "index.html", *(FRONTEND / "src").rglob("*")]
    return any(p.is_file() and p.stat().st_mtime > built for p in sources)


def _select_marker(env: dict[str, str], marker: str | None) -> None:
    """A one-launch override shared by the worker and web server. Never edit .env."""
    if marker is None:
        return
    if marker == "ollama":
        env.update(MARGIN_AI_BACKEND="ollama", MARGIN_MARKING_PROVIDER="ollama")
        return
    if not re.fullmatch(r"gpt-[A-Za-z0-9._-]{1,70}", marker):
        sys.exit("Choose ollama or an OpenAI model ID such as gpt-6-luna.")
    print(
        f"OpenAI marking enabled for this launch ({marker}). "
        "Answer crops, questions, figures and marking criteria will be sent to OpenAI. "
        "Check pending scripts and school permission before proceeding."
    )
    if not env.get("MARGIN_OPENAI_API_KEY"):
        if not sys.stdin.isatty():
            sys.exit("Set MARGIN_OPENAI_API_KEY in the private server environment.")
        key = getpass.getpass("OpenAI API key (hidden, Enter to cancel) ").strip()
        if not key:
            sys.exit("No key supplied. Margin has not started.")
        env["MARGIN_OPENAI_API_KEY"] = key
    env.update(
        MARGIN_AI_BACKEND="ollama", MARGIN_MARKING_PROVIDER="openai", MARGIN_OPENAI_MODEL=marker
    )
    if not all(env.get(name) for name in PRICES):
        print("Cloud marking stays locked until both prices are set: " + " and ".join(PRICES))
    print("An administrator authorises the amount under Settings > AI Model & Spending.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", action="store_true", help="reload + Vite dev server")
    parser.add_argument("--rebuild", action="store_true", help="force a frontend rebuild")
    parser.add_argument(
        "--marker",
        metavar="MODEL",
        help="use ollama or an OpenAI vision model (gpt-6-luna) for this launch",
    )
    args = parser.parse_args()

    env = {**_read_dotenv(), **os.environ, "UV_PYTHON_PREFERENCE": "only-managed"}
    _select_marker(env, args.marker)
    # Runtime uses installed packages/cache; installation is an explicit step.
    env.setdefault("UV_OFFLINE", "true")
    env.setdefault("npm_config_offline", "true")
    host = env.get("MARGIN_HOST", "127.0.0.1")
    port = env.get("MARGIN_PORT", "8000")
    npm = _tool("npm")
    uvicorn = [
        _tool("uv"),
        "run",
        "--frozen",
        "uvicorn",
        "--factory",
        "app.main:app_factory",
        "--host",
        host,
        "--port",
        port,
    ]

    frontend_env = {
        k: v for k, v in env.items() if k.upper() not in {"MARGIN_OPENAI_API_KEY", "OPENAI_API_KEY"}
    }
    if not (FRONTEND / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=FRONTEND, env=frontend_env, check=True)  # noqa: S603

    # Bring the database schema up to date before serving (safe to run every time).
    migrate = [_tool("uv"), "run", "--frozen", "python", "-m", "app.cli", "migrate"]
    subprocess.run(migrate, cwd=BACKEND, env=env, check=True)  # noqa: S603

    worker_cmd = [_tool("uv"), "run", "--frozen", "python", "-m", "app.worker"]

    if args.dev:
        env.setdefault("MARGIN_ENV", "development")
        env["MARGIN_BACKEND_URL"] = f"http://{host}:{port}"
        frontend_env["MARGIN_BACKEND_URL"] = env["MARGIN_BACKEND_URL"]
        vite = subprocess.Popen([npm, "run", "dev"], cwd=FRONTEND, env=frontend_env)  # noqa: S603
        worker = subprocess.Popen(worker_cmd, cwd=BACKEND, env=env)  # noqa: S603
        try:
            dev = subprocess.run([*uvicorn, "--reload"], cwd=BACKEND, env=env, check=False)  # noqa: S603
            return dev.returncode
        finally:
            worker.terminate()
            vite.terminate()

    if args.rebuild or _frontend_is_stale():
        print("Building frontend...", flush=True)
        subprocess.run([npm, "run", "build"], cwd=FRONTEND, env=frontend_env, check=True)  # noqa: S603

    # The background worker (uploads, AI marking) runs next to the web app.
    worker = subprocess.Popen(worker_cmd, cwd=BACKEND, env=env)  # noqa: S603
    print(f"Marking Assistant: http://{host}:{port}", flush=True)
    try:
        return subprocess.run(uvicorn, cwd=BACKEND, env=env, check=False).returncode  # noqa: S603
    finally:
        worker.terminate()
        worker.wait(timeout=30)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
