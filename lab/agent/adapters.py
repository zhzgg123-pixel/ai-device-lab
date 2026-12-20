"""Unified DeviceDriver boundary. Physical drivers fail closed until commissioned on real hardware."""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from ..bundles import NotReady


@dataclass(frozen=True)
class DeviceInfo:
    id: str
    node: str
    family: str
    kind: str  # "simulated" | "physical"
    label: str
    transport: str  # "browser" | "usb" | "tcp" | "unknown"
    state: str
    online: bool
    simulated: bool
    identity_sha256: str = ""
    model: str = ""
    port_path: str = ""
    viewer_mode: str = "idle"
    capabilities: dict = field(default_factory=dict)


class DeviceDriver(Protocol):
    def discover(self) -> list[DeviceInfo]: ...
    def probe(self) -> dict: ...
    def install(self, device_id: str, artifact_path, meta: dict) -> dict: ...
    def execute(self, job, dest, path): ...
    def screenshot(self, device_id: str) -> bytes: ...
    def collect_logs(self, device_id: str, since_ts: float = 0.0) -> bytes: ...
    def viewer_mode(self, device_id: str) -> str: ...
    def acknowledge(self, delivery, checksum): ...


@dataclass
class PhysicalAdapter:
    platform: str
    program: str
    display: str

    def discover(self) -> list[DeviceInfo]:
        return []

    def probe(self) -> dict:
        found = bool(shutil.which(self.program))
        if self.platform == "ios" and sys.platform != "darwin":
            found = False
        return {
            "family": self.platform,
            "kind": "physical",
            "tool": self.display,
            "tool_detected": found,
            "online": False,
            "present": False,
            "simulated": False,
            "state": "not-commissioned",
            "missing": "Needs real device identity verification, authorization, native actions, and log readback.",
        }

    def install(self, device_id: str, artifact_path, meta: dict) -> dict:
        raise NotReady(f"{self.display} physical installer is not commissioned yet")

    def execute(self, job, dest, path):
        raise NotReady(f"{self.display} physical adapter is not commissioned yet; refusing dispatch")

    def screenshot(self, device_id: str) -> bytes:
        raise NotReady(f"{self.display} physical screenshot capture is not commissioned yet")

    def collect_logs(self, device_id: str, since_ts: float = 0.0) -> bytes:
        raise NotReady(f"{self.display} physical log collection is not commissioned yet")

    def viewer_mode(self, device_id: str) -> str:
        return "read-only"

    def acknowledge(self, delivery, checksum):
        raise NotReady("No physical execution occurred; nothing to acknowledge")


class RemoteAgentDriver:
    """Client for the lightweight zero-LLM host agent (reached over loopback or SSH tunnel)."""

    def __init__(self, base_url: str, *, token: str = "", timeout: float = 4.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def discover(self) -> list[DeviceInfo]:
        res = httpx.get(
            f"{self.base_url}/v1/devices", headers=self._headers(), timeout=self.timeout, trust_env=False
        )
        res.raise_for_status()
        payload = res.json()
        node_id = str(payload.get("node", "remote"))
        infos = []
        for item in payload.get("devices", []):
            infos.append(
                DeviceInfo(
                    id=str(item["id"]),
                    node=node_id,
                    family=str(item["family"]),
                    kind="physical",
                    label=str(item.get("label", item["id"])),
                    transport=str(item.get("transport", "unknown")),
                    state=str(item.get("state", "offline")),
                    online=bool(item.get("online")),
                    simulated=False,
                    identity_sha256=str(item.get("identitySha256", "")),
                    model=str(item.get("model", "")),
                    port_path=str(item.get("portPath", "")),
                    viewer_mode=str(item.get("viewerMode", "read-only")),
                    capabilities={"adapter": item.get("adapter", ""), "diagnostic": item.get("diagnostic", "off")},
                )
            )
        return infos

    def probe_map(self) -> dict[str, dict]:
        try:
            res = httpx.get(
                f"{self.base_url}/v1/devices", headers=self._headers(), timeout=self.timeout, trust_env=False
            )
            res.raise_for_status()
            return {str(d["id"]): d for d in res.json().get("devices", [])}
        except (httpx.HTTPError, ValueError):
            return {}

    def viewer_mode(self, device_id: str) -> str:
        res = httpx.get(
            f"{self.base_url}/v1/devices/{device_id}/viewer",
            headers=self._headers(),
            timeout=self.timeout,
            trust_env=False,
        )
        res.raise_for_status()
        return str(res.json().get("viewerMode", "read-only"))

    def install(self, device_id: str, artifact_path, meta: dict) -> dict:
        raise NotReady("Remote physical package installation is not commissioned yet")

    def execute(self, job, dest, path):
        raise NotReady("Remote physical action runner is not commissioned yet")

    def screenshot(self, device_id: str) -> bytes:
        raise NotReady("Remote physical screenshot capture is not commissioned yet")

    def collect_logs(self, device_id: str, since_ts: float = 0.0) -> bytes:
        raise NotReady("Remote physical log capture is not commissioned yet")

    def acknowledge(self, delivery, checksum):
        raise NotReady("No remote physical execution occurred")


PHYSICAL = {
    "android": PhysicalAdapter("android", "adb", "Android ADB"),
    "harmony": PhysicalAdapter("harmony", "hdc", "HarmonyOS HDC"),
    "ios": PhysicalAdapter("ios", "xcodebuild", "Xcode / XCUITest"),
}


def physical_capabilities():
    return {name: d.probe() for name, d in PHYSICAL.items()}
