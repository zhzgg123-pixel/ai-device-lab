"""Read-only tool and connected-device discovery parsers (stdlib only)."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path


def _short_id(family: str, raw_key: str) -> str:
    digest = hashlib.sha256(f"{family}:{raw_key}".encode("utf-8")).hexdigest()[:12]
    return f"{family}-{digest}"


def find_tools() -> dict[str, str | None]:
    extra = [str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    search_path = os.pathsep.join(extra + [os.environ.get("PATH", "")])
    names = ("hdc", "adb", "scrcpy", "xcodebuild", "idevice_id", "iproxy")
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


def parse_adb_devices(output: str, node_id: str = "host-local") -> list[dict]:
    """Parse `adb devices -l` output, distinguishing device / unauthorized / offline."""
    items = []
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith("List of devices"):
            continue
        fields = text.split()
        if len(fields) < 2:
            continue
        serial, state = fields[0], fields[1].lower()
        if not re.fullmatch(r"[A-Za-z0-9.:_-]{3,160}", serial):
            continue
        meta = {}
        for token in fields[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                meta[k] = v
        transport = "tcp" if ":" in serial else "usb"
        online = state == "device"
        model = meta.get("model", "").replace("_", " ")
        label = f"Android {model}".strip() if model else f"Android ({transport.upper()})"
        items.append(
            {
                "id": _short_id("android", serial),
                "node": node_id,
                "family": "android",
                "kind": "physical",
                "simulated": False,
                "label": label,
                "model": model,
                "transport": transport,
                "online": online,
                "present": True,
                "state": "ready" if online else ("diagnostic" if state == "unauthorized" else "offline"),
                "diagnostic": "unauthorized" if state == "unauthorized" else "off",
                "portPath": meta.get("usb", ""),
                "identitySha256": hashlib.sha256(serial.encode("utf-8")).hexdigest(),
                "adapter": "adb",
            }
        )
    return items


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
        devices.extend(parse_adb_devices(_run_readonly([tools["adb"], "devices", "-l"]), node_id=node_id))
    return tools, devices
