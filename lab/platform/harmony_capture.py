"""Read-only Mac side of HarmonyOS preview. Sent over an authenticated SSH pipe, never installed."""

import hashlib
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import time
import uuid


def run(*args, timeout=6):
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=timeout, check=True,
    ).stdout


def connected(hdc):
    routes = {}
    for row in run(hdc, "list", "targets", "-v").decode(errors="replace").splitlines():
        fields = row.split()
        if len(fields) < 3 or fields[2].lower() != "connected":
            continue
        key, kind = fields[:2]
        if kind in ("USB", "TCP") and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:_-]{2,159}", key):
            routes[key] = kind
    return routes


def matches(hdc, key, expected):
    try:
        raw = run(hdc, "-t", key, "shell", "bm", "get", "-u", timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    values = re.findall(rb"\b[0-9a-fA-F]{64}\b", raw)
    return len(values) == 1 and hashlib.sha256(values[0].upper()).hexdigest() == expected


def paired_usb(hdc, routes, expected):
    return next((key for key, kind in routes.items() if kind == "USB" and matches(hdc, key, expected)), None)


def check_target(hdc, target, expected):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:_-]{2,159}", target):
        raise LookupError
    routes = connected(hdc)
    usb = paired_usb(hdc, routes, expected)
    if usb:
        return (hdc, "-t", usb), "USB"
    if not re.fullmatch(r"(?:\d+\.){3}\d+:\d+", target):
        raise LookupError
    if target not in routes:
        try:
            run(hdc, "tconn", target, timeout=4)
        except (OSError, subprocess.SubprocessError):
            pass
        routes = connected(hdc)
        usb = paired_usb(hdc, routes, expected)
        if usb:
            return (hdc, "-t", usb), "USB"
    if routes.get(target) == "TCP" and matches(hdc, target, expected):
        return (hdc, "-t", target), "TCP"
    raise LookupError


def capture(device, folder, compact=False):
    name = "device-lab-preview-" + uuid.uuid4().hex + ".jpeg"
    phone = "/data/local/tmp/" + name
    local = Path(folder) / name
    try:
        run(*device, "shell", "snapshot_display", "-f", phone)
        run(*device, "file", "recv", phone, str(local))
    finally:
        run(*device, "shell", "rm", "-f", phone)
    small = local.with_suffix(".preview.jpeg")
    try:
        if compact and local.stat().st_size > 45_000:
            try:
                run("/usr/bin/sips", "-Z", "694", "-s", "format", "jpeg", "-s", "formatOptions", "60",
                    str(local), "--out", str(small), timeout=3)
                if 100 < small.stat().st_size < local.stat().st_size:
                    return small.read_bytes()
            except (OSError, subprocess.SubprocessError):
                pass
        return local.read_bytes()
    finally:
        local.unlink(missing_ok=True)
        small.unlink(missing_ok=True)


def serve():
    source = sys.stdin.buffer
    pin, target = source.readline(230).decode().strip().split(" ")
    hdc = os.path.expanduser("~/.local/bin/hdc")
    if not os.path.isfile(hdc):
        print("TOOL", flush=True)
        return
    device, transport = check_target(hdc, target, pin)
    model = run(*device, "shell", "param", "get", "const.product.model").decode().strip()
    if not re.fullmatch(r"[a-zA-Z0-9 ._-]{1,45}", model):
        model = "HarmonyOS"
    with tempfile.TemporaryDirectory(prefix="device-lab-preview-") as folder:
        print("READY", transport, flush=True)
        while select.select([source], [], [], 12)[0]:
            request = source.readline(3)
            if request not in (b"F\n", b"S\n"):
                break
            started = time.time()
            image = capture(device, folder, compact=request == b"S\n")
            print("JPEG", len(image), int(started * 1000), model, flush=True)
            sys.stdout.buffer.write(image)
            sys.stdout.buffer.flush()


if __name__ == "__main__" and not globals().get("LIVE_MODE"):
    try:
        serve()
    except LookupError:
        print("MISSING", flush=True)
    except (OSError, subprocess.SubprocessError, ValueError):
        print("CAPTURE", flush=True)
