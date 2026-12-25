"""Local launcher for the prebuilt Windows practice package. Requires Python 3 and uv."""

import getpass
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import webbrowser
from contextlib import closing
from pathlib import Path

PRICES = ("MARGIN_OPENAI_PRICE_INPUT_USD_PER_MTOK", "MARGIN_OPENAI_PRICE_OUTPUT_USD_PER_MTOK")
ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
PORT = 8016
HOST = "127.0.0.1"
URL = f"http://{HOST}:{PORT}"


def ask_price(label: str) -> str:
    """The provider's own price. Never a built-in value: prices change. Enter leaves it unset."""
    while True:
        text = input(f"{label} price, US dollars per million tokens (Enter to skip): ").strip()
        if not text:
            return ""
        try:
            value = float(text)
        except ValueError:
            value = 0.0
        if 0 < value <= 10_000:
            return text
        print("Enter a number above zero, for example 0.25.")


def copy_practice(source: Path, root: Path) -> None:
    """Import only a closed practice database, scan storage and matching practice PDF."""
    source = source.resolve(strict=True)
    data = source / "practice-data"
    pdf = source / "Practice-stack.pdf"
    db = data / "margin.db"
    files = data / "uploads"
    if (root / "practice-data").exists() or (root / pdf.name).exists():
        raise SystemExit("Use a fresh extraction. Nothing was overwritten.")
    if not (db.is_file() and pdf.is_file() and files.is_dir()) or root.is_relative_to(data):
        raise SystemExit("Select the old Margin-Luna folder containing Practice-stack.pdf.")
    for path in (data, pdf, db, files, *files.rglob("*")):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise SystemExit("Linked practice files are unsupported.")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staging = Path(tmp)
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            if (
                conn.execute("select name from school").fetchall() != [("Margin practice",)]
                or conn.execute("select count(*) from script").fetchone() != (6,)
                or conn.execute("select count(*) from script where status='confirmed'").fetchone()
                != (6,)
            ):
                raise SystemExit(
                    "Expected six confirmed practice scripts. Original files unchanged."
                )
            with closing(sqlite3.connect(staging / "margin.db")) as dest:
                conn.backup(dest)
                if dest.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise SystemExit("Practice database check failed.")
        shutil.copytree(files, staging / "uploads")
        shutil.copyfile(pdf, staging / pdf.name)
        (staging / pdf.name).rename(root / pdf.name)
        staging.rename(root / "practice-data")
    print("Practice copy ready. Sign in with the same practice password.")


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
    five = sys.argv[1:] == ["--five"]
    if five and not (
        (BACKEND / "five_school.py").is_file() and (ROOT / "Five" / "guides.json").is_file()
    ):
        raise SystemExit(
            "The five-subject practice set is distributed separately. Nothing changed."
        )
    locate = sys.argv[1:] == ["--locate"]
    if locate and not (ROOT / "practice-data/margin.db").is_file():
        folder = input("Paste the OLD Margin-Luna folder path and press Enter: ").strip().strip('"')
        if not folder:
            raise SystemExit("Cancelled.")
        copy_practice(Path(folder), ROOT)
    prices = {name: os.environ[name] for name in PRICES if os.environ.get(name, "").strip()}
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
        MARGIN_DATA_DIR=str(ROOT / ("five-data" if five else "practice-data")),
        MARGIN_AI_BACKEND="ollama",
        MARGIN_MARKING_PROVIDER="openai",
        MARGIN_OPENAI_DIRECT_NAMED="true",
        MARGIN_OPENAI_MODEL="gpt-6-luna",
        MARGIN_OPENAI_PARALLEL_QUESTIONS="4",
        MARGIN_HOST=HOST,
        MARGIN_PORT=str(PORT),
        UV_PROJECT_ENVIRONMENT=str(BACKEND / ".venv"),
        UV_NO_ENV_FILE="1",
        **prices,
    )
    python_flags = (
        ["--no-managed-python", "--python", sys.executable]
        if sys.version_info[:2] == (3, 12)
        else []
    )
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("Install uv first. In PowerShell run: python -m pip install uv")
    print("Margin  |  GPT-6 Luna  |", "Five subjects" if five else "Chemistry practice")
    print(
        "Preparing the locked Python environment. First launch needs internet.",
        flush=True,
    )
    subprocess.run(  # noqa: S603
        [uv, "sync", "--frozen", "--no-dev", *python_flags],
        env=env,
        cwd=BACKEND,
        check=True,
    )
    python = str(BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    subprocess.run(  # noqa: S603 - fixed local module
        [python, "-m", "five_school" if five else "practice"], env=env, cwd=BACKEND, check=True
    )
    print("Live mode sends answer crops and the rubric to OpenAI. API charges apply.")
    print("Existing pending practice jobs resume at startup. Press Ctrl+C to cancel.")
    if locate:
        print("Optional location recheck of confirmed practice scripts. Grades stay fixed.")
        print("Up to 160 paid model calls before retries. Completed questions are skipped.")
        if input("Type LOCATE to continue: ").strip() != "LOCATE":
            raise SystemExit("Cancelled before any model calls.")
    key = getpass.getpass("OpenAI project key (hidden, for this launch only): ").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise SystemExit("No usable project key entered.")
    env["MARGIN_OPENAI_API_KEY"] = key
    print("Current prices: https://developers.openai.com/api/docs/pricing")
    for name, label in zip(PRICES, ("Input", "Output"), strict=True):
        if name not in env and (price := ask_price(label)):
            env[name] = price
    if not all(name in env for name in PRICES):
        print("Without both prices Margin starts, but cloud marking stays locked.")
    print("Cloud marking also needs an authorised amount: Settings > AI Model & Spending.")
    if locate:
        subprocess.run([python, "-m", "locate"], env=env, cwd=BACKEND, check=True)  # noqa: S603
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
