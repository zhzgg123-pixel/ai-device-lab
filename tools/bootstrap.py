"""Local launcher preparing .venv, dependencies, and Playwright Chromium shell."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
CACHE = ROOT / ".cache"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
LOCK = ROOT / "requirements.txt"
OP = sys.argv[1] if len(sys.argv) > 1 else "open"


def run(*cmd):
    subprocess.run([str(a) for a in cmd], cwd=ROOT, check=True)


def ensure():
    if not PYTHON.is_file():
        print("Creating project virtual environment...", flush=True)
        run(sys.executable, "-m", "venv", ENV)
    identity = hashlib.sha256(LOCK.read_bytes()).hexdigest()
    stamp = ENV / ".lab-deps"
    if not stamp.exists() or stamp.read_text(encoding="ascii").strip() != identity:
        print("Installing pinned Python dependencies...", flush=True)
        run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check", "-r", LOCK)
        stamp.write_text(identity, encoding="ascii")
    if OP in ("stop", "status"):
        return
    browsers = CACHE / "browsers"
    if not any(browsers.glob("chromium_headless_shell-*/**/*")):
        print("Installing Playwright Chromium shell...", flush=True)
        run(PYTHON, "-m", "playwright", "install", "chromium", "--only-shell")


def main():
    if OP not in ("open", "start", "status", "restart", "stop", "prepare"):
        raise SystemExit("Use open / start / status / restart / stop / prepare")
    CACHE.mkdir(exist_ok=True)
    os.environ.update(
        PLAYWRIGHT_BROWSERS_PATH=str(CACHE / "browsers"),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    ensure()
    if OP != "prepare":
        run(PYTHON, "-m", "tools.control", OP)


if __name__ == "__main__":
    main()
