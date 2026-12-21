"""Read-only tool and connected-device discovery parsers (stdlib only)."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

MDNS_ADB_RE = re.compile(r"^adb-([A-Za-z0-9]+)-[A-Za-z0-9_-]+\._adb-tls-connect\._tcp\.?$")


def _short_id(family: str, raw_key: str) -> str:
    digest = hashlib.sha256(f"{family}:{raw_key}".encode("utf-8")).hexdigest()[:12]
    return f"{family}-{digest}"


def _adb_transport(serial: str) -> str:
    if ":" in serial or serial.endswith("._adb-tls-connect._tcp") or serial.endswith("._adb-tls-connect._tcp."):
        return "tcp"
    return "usb"


def _adb_canonical_hint(serial: str) -> str:
    m = MDNS_ADB_RE.fullmatch(serial)
    if m:
        return m[1]
    if ":" in serial or serial.endswith("._adb-tls-connect._tcp") or serial.endswith("._adb-tls-connect._tcp."):
        return ""
    return serial


def find_tools() -> dict[str, str | None]:
    extra = [str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    search_path = os.pathsep.join(extra + [os.environ.get("PATH", "")])
    names = ("hdc", "adb", "scrcpy", "xcodebuild", "idevice_id", "iproxy", "ffmpeg")
    return {name: shutil.which(name, path=search_path) for name in names}


def parse_hdc_targets(output: str, node_id: str = "host-local") -> list[dict]:
    """Parse `hdc list targets -v` output, keeping only verified Connected entries."""
    items = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        key, kind, status = fields[0], fields[1].upper(), fields[2].lower()
        if kind not in ("USB", "TCP") or not re.fullmatch(r"[A-Za-z0-9.:_-]{3,160}", key):
            continue
        online = status == "connected"
        items.append(
            {
                "id": _short_id("harmony", key),
                "node": node_id,
                "family": "harmony",
                "kind": "physical",
                "simulated": False,
                "label": f"HarmonyOS ({kind})",
                "transport": kind.lower(),
                "online": online,
                "present": True,
                "state": "ready" if online else "offline",
                "diagnostic": "off",
                "portPath": "",
                "identitySha256": hashlib.sha256(key.encode("utf-8")).hexdigest(),
                "adapter": "hdc",
            }
        )
    return items


def _prefer_adb_entry(candidate: dict, current: dict) -> bool:
    """Prefer USB over TCP, and explicit IP:port over mDNS alias when both represent the same phone."""
    rank = lambda e: (
        2 if e["transport"] == "usb" else 1,
        1 if ":" in e.get("targetKey", "") else 0,
        1 if e["online"] else 0,
    )
    return rank(candidate) > rank(current)


def parse_adb_devices(
    output: str,
    node_id: str = "host-local",
    *,
    serial_lookup: Callable[[str], str] | None = None,
) -> list[dict]:
    """Parse `adb devices -l`, classify mDNS TLS transports as tcp, and deduplicate by canonical serial."""
    deduped: dict[str, dict] = {}
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith("List of devices"):
            continue
        fields = text.split()
        if len(fields) < 2:
            continue
        target_key, state = fields[0], fields[1].lower()
        if not re.fullmatch(r"[A-Za-z0-9.:_-]{3,160}", target_key):
            continue
        meta = {}
        for token in fields[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                meta[k] = v
        transport = _adb_transport(target_key)
        online = state == "device"
        canonical = _adb_canonical_hint(target_key)
        if not canonical and online and serial_lookup is not None:
            canonical = serial_lookup(target_key).strip()
        identity_key = canonical or target_key
        model = meta.get("model", "").replace("_", " ")
        label = f"Android {model}".strip() if model else f"Android ({transport.upper()})"
        entry = {
            "id": _short_id("android", identity_key),
            "node": node_id,
            "family": "android",
            "kind": "physical",
            "simulated": False,
            "label": label,
            "model": model,
            "transport": transport,
            "targetKey": target_key,
            "aliases": [target_key],
            "online": online,
            "present": True,
            "state": "ready" if online else ("diagnostic" if state == "unauthorized" else "offline"),
            "diagnostic": "unauthorized" if state == "unauthorized" else "off",
            "portPath": meta.get("usb", ""),
            "identitySha256": hashlib.sha256(identity_key.encode("utf-8")).hexdigest(),
            "adapter": "adb",
        }
        existing = deduped.get(entry["id"])
        if existing is None:
            deduped[entry["id"]] = entry
        else:
            aliases = list(dict.fromkeys(existing["aliases"] + [target_key]))
            if _prefer_adb_entry(entry, existing):
                entry["aliases"] = aliases
                deduped[entry["id"]] = entry
            else:
                existing["aliases"] = aliases
    return list(deduped.values())


def _run_readonly(cmd: list[str], timeout: int = 5) -> str:
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return res.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def probe_host_devices(node_id: str = "host-local") -> tuple[dict[str, str | None], list[dict]]:
    """Read-only scan of connected HarmonyOS / Android devices via installed CLI tools."""
    tools = find_tools()
    devices: list[dict] = []
    if tools.get("hdc"):
        devices.extend(parse_hdc_targets(_run_readonly([tools["hdc"], "list", "targets", "-v"]), node_id=node_id))
    if tools.get("adb"):
        adb_bin = tools["adb"]
        lookup = lambda key: _run_readonly([adb_bin, "-s", key, "shell", "getprop", "ro.serialno"], timeout=3).strip()
        devices.extend(
            parse_adb_devices(
                _run_readonly([adb_bin, "devices", "-l"]),
                node_id=node_id,
                serial_lookup=lookup,
            )
        )
    return tools, devices
