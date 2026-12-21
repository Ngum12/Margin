"""Local launcher for the prebuilt Windows practice package. Requires Python 3 and uv."""

import getpass
import os
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
PORT = 8016
HOST = "127.0.0.1"
URL = f"http://{HOST}:{PORT}"


def main() -> None:
    if not sys.stdin.isatty():
        raise SystemExit("Start from a private terminal so credentials can be hidden.")
    if (ROOT / ".env").exists() or (BACKEND / ".env").exists():
        raise SystemExit("Use a clean extraction away from your existing Margin installation.")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise SystemExit("Extract the full ZIP before starting the prebuilt dashboard.")
    with closing(socket.socket()) as s:
        try:
            s.bind((HOST, PORT))
        except OSError:
            raise SystemExit("Port 8016 is busy. Close the other practice window first.") from None
    for name in list(os.environ):
        if name.upper().startswith(("MARGIN_", "OPENAI_")) or name.upper() in {
            "VIRTUAL_ENV",
            "UV_PROJECT_ENVIRONMENT",
            "PYTHONHOME",
            "PYTHONPATH",
            "UV_ENV_FILE",
        }:
            del os.environ[name]
    env = dict(
        os.environ,
        MARGIN_DATA_DIR=str(ROOT / "practice-data"),
        MARGIN_AI_BACKEND="ollama",
        MARGIN_MARKING_PROVIDER="openai",
        MARGIN_OPENAI_DIRECT_NAMED="true",
        MARGIN_OPENAI_MODEL="gpt-6-luna",
        MARGIN_OPENAI_PARALLEL_QUESTIONS="4",
        MARGIN_HOST=HOST,
        MARGIN_PORT=str(PORT),
        UV_PROJECT_ENVIRONMENT=str(BACKEND / ".venv"),
        UV_NO_ENV_FILE="1",
    )
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("Install uv first. In PowerShell run: python -m pip install uv")
    print("Margin  |  Chemistry practice  |  GPT-6 Luna")
    print(
        "Preparing the locked Python environment. First launch needs internet.",
        flush=True,
    )
    subprocess.run(  # noqa: S603
        [uv, "sync", "--frozen", "--no-dev"], env=env, cwd=BACKEND, check=True
    )
    python = str(BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    subprocess.run([python, "-m", "practice"], env=env, cwd=BACKEND, check=True)  # noqa: S603
    print("Live mode sends answer crops and the rubric to OpenAI. API charges apply.")
    print("Existing pending practice jobs resume at startup. Press Ctrl+C to cancel.")
    key = getpass.getpass("OpenAI project key (hidden, for this launch only): ").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise SystemExit("No usable project key entered.")
    env["MARGIN_OPENAI_API_KEY"] = key
    children = []
    try:
        server = subprocess.Popen(  # noqa: S603
            [
                python,
                "-m",
                "uvicorn",
                "--factory",
                "app.main:app_factory",
                "--host",
                HOST,
                "--port",
                str(PORT),
            ],
            env=env,
            cwd=BACKEND,
        )
        children.append(server)
        for _ in range(120):
            if server.poll() is not None:
                raise SystemExit("Dashboard startup failed. Check the message above.")
            try:
                with socket.create_connection((HOST, PORT), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise SystemExit("The dashboard took too long to start.")
        children.append(
            subprocess.Popen([python, "-m", "app.worker"], env=env, cwd=BACKEND)  # noqa: S603
        )
        del env["MARGIN_OPENAI_API_KEY"], key
        print(
            f"Open {URL} and sign in as teacher. Keep open. Ctrl+C to stop.",
            flush=True,
        )
        webbrowser.open(URL)
        while all(p.poll() is None for p in children):
            time.sleep(1)
        raise SystemExit("A process stopped. Check the messages above before restarting.")
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Practice session stopped.")
    except subprocess.CalledProcessError:
        raise SystemExit(
            "Setup did not complete. See the error above and START-HERE.txt."
        ) from None
