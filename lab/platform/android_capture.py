"""Mac side target discovery & identity check for Android preview (sent over SSH pipe)."""

import hashlib
import os
import re
import subprocess


def run(*args, timeout=8):
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        check=True,
    ).stdout


def find_tool(name, fallback=""):
    for cand in (
        os.path.expanduser(f"~/.local/bin/{name}"),
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        fallback,
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def connected_adb(adb):
    routes = {}
    for row in run(adb, "devices", "-l", timeout=6).decode(errors="replace").splitlines():
        fields = row.strip().split()
        if len(fields) < 2 or fields[1].lower() != "device":
            continue
        key = fields[0]
        if not re.fullmatch(r"[A-Za-z0-9.:_-]{3,160}", key):
            continue
        is_tcp = ":" in key or key.endswith("._adb-tls-connect._tcp") or key.endswith("._adb-tls-connect._tcp.")
        routes[key] = "TCP" if is_tcp else "USB"
    return routes


def matches_adb(adb, key, expected_sha):
    try:
        raw = run(adb, "-s", key, "shell", "getprop", "ro.serialno", timeout=4).decode(errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(raw) and hashlib.sha256(raw.encode("utf-8")).hexdigest() == expected_sha


def paired_usb_adb(adb, routes, expected_sha):
    return next((k for k, kind in routes.items() if kind == "USB" and matches_adb(adb, k, expected_sha)), None)


def check_adb_target(adb, target, expected_sha):
    if not re.fullmatch(r"[A-Za-z0-9.:_-]{3,160}", target):
        raise LookupError
    routes = connected_adb(adb)
    usb = paired_usb_adb(adb, routes, expected_sha)
    if usb:
        return (adb, "-s", usb), usb, "USB"
    # Prefer already-connected matching TCP target (including mDNS alias) if present.
    if target in routes and routes[target] == "TCP" and matches_adb(adb, target, expected_sha):
        return (adb, "-s", target), target, "TCP"
    for key, kind in routes.items():
        if kind == "TCP" and matches_adb(adb, key, expected_sha):
            return (adb, "-s", key), key, "TCP"
    if re.fullmatch(r"(?:\d+\.){3}\d+:\d+", target):
        try:
            run(adb, "connect", target, timeout=6)
        except (OSError, subprocess.SubprocessError):
            pass
        routes = connected_adb(adb)
        usb = paired_usb_adb(adb, routes, expected_sha)
        if usb:
            return (adb, "-s", usb), usb, "USB"
        if routes.get(target) == "TCP" and matches_adb(adb, target, expected_sha):
            return (adb, "-s", target), target, "TCP"
    raise LookupError


def screen_size(device):
    raw = run(*device, "shell", "wm", "size", timeout=5).decode(errors="replace")
    m = re.search(r"Override size:\s*(\d+)x(\d+)", raw) or re.search(r"Physical size:\s*(\d+)x(\d+)", raw)
    if not m:
        raise OSError("Unable to read Android screen size")
    return int(m[1]), int(m[2])
