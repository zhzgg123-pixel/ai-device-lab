"""Idempotent local startup, stop, status, and one-time browser login."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import webbrowser

import httpx

from lab.platform.access import issue_ticket
from lab.settings import OFFSETS, PORT, PROFILE, ROLES, ROOT, VAR, atomic, auth, init_dirs, url
from lab.storage import bootstrap

ORDER = [k for k in ("fixture", "ci", "android", "harmony", "ios", "platform", "node") if k in ROLES[PROFILE]]


def health(name):
    try:
        data = httpx.get(url(name) + "/health", trust_env=False, timeout=1.2).json()
        return data if data.get("service") == name else {}
    except Exception:
        return {}


def bound(name):
    try:
        with socket.create_connection(("127.0.0.1", PORT + OFFSETS[name]), timeout=0.3):
            return True
    except OSError:
        return False


def owns(name):
    if not bound(name):
        return False
    try:
        res = httpx.get(url(name) + "/_local/identity", headers=auth("control"), trust_env=False, timeout=2)
        return res.json().get("service") == name
    except Exception:
        return False


def launch(name):
    if bound(name):
        if not owns(name):
            raise RuntimeError(f"{name} port already in use by another process")
        return
    with (VAR / "logs" / (name + ".log")).open("ab") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "lab.service", name],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            start_new_session=os.name != "nt",
        )
        atomic(VAR / "logs" / (name + ".pid"), str(proc.pid))


def start(items=ORDER):
    if "platform" in items:
        bootstrap()
    else:
        init_dirs()
    if "ci" in items and not (VAR / "ci" / "catalog.json").is_file():
        from tools.archive import main as build_archive

        build_archive()
    for name in items:
        launch(name)
    until = time.monotonic() + 60
    while time.monotonic() < until:
        ready = {key: health(key) for key in items}
        bad = [k for k, v in ready.items() if not v.get("ok") or (k == "node" and not v.get("registered"))]
        if not bad:
            print("Ready: " + ", ".join(items), flush=True)
            return
        time.sleep(0.6)
    raise RuntimeError("Service startup incomplete: " + ", ".join(bad))


def stop(items=ORDER):
    for name in reversed(items):
        if owns(name):
            try:
                httpx.post(url(name) + "/_local/stop", headers=auth("control"), trust_env=False, timeout=3)
            except httpx.HTTPError:
                pass
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not any(owns(k) for k in items):
            return
        time.sleep(0.4)


def open_ui():
    addr = url("platform")
    if not webbrowser.open(addr + "/#ticket=" + issue_ticket()):
        raise RuntimeError("Could not open default browser")


if __name__ == "__main__":
    op = sys.argv[1] if len(sys.argv) > 1 else "open"
    items = sys.argv[2:] or ORDER
    if op == "stop":
        stop(items)
    elif op == "status":
        for k in items:
            print(k, health(k).get("ok", False), owns(k))
    elif op in ("start", "open", "restart"):
        if op == "restart":
            stop(items)
        start(items)
        if op == "open":
            open_ui()
    else:
        raise SystemExit("Use start, open, status, restart or stop")
