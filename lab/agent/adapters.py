"""Adapter boundary. Physical drivers intentionally fail closed until device commissioning."""

from dataclasses import dataclass
from typing import Protocol
import shutil, sys
from ..bundles import NotReady


class Adapter(Protocol):
    def probe(self) -> dict: ...
    def execute(self, job, dest, path): ...
    def acknowledge(self, delivery, checksum): ...


@dataclass
class PhysicalAdapter:
    platform: str
    program: str
    display: str

    def probe(self):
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
            "missing": "需确认实体设备、开发者授权、安装流程、原生操作与证据回读。",
        }

    def execute(self, job, dest, path):
        raise NotReady(self.display + " 真机适配器尚未实机验收，拒绝派发")

    def acknowledge(self, delivery, checksum):
        raise NotReady("未执行真机操作，没有可确认的证据")


PHYSICAL = {
    "android": PhysicalAdapter("android", "adb", "Android ADB"),
    "harmony": PhysicalAdapter("harmony", "hdc", "HarmonyOS HDC"),
    "ios": PhysicalAdapter("ios", "xcodebuild", "Xcode / XCUITest"),
}


def physical_capabilities():
    return {name: d.probe() for name, d in PHYSICAL.items()}
