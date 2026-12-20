"""Mutual-exclusion state machine for automated job leases vs. manual screen control.

Hard invariants:
1. While an automated job holds a device lease, viewer_mode is strictly "read-only"
   and any manual takeover or input attempt fails with ConflictError (HTTP 409).
2. While a human holds manual control (armed when idle or paused), acquiring an
   automated job lease fails with ConflictError (HTTP 409).
3. Actions require explicit identity match (never silently fall back to another device).
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field


class ConflictError(Exception):
    pass


class UnauthorizedError(Exception):
    pass


class DeviceNotFoundError(Exception):
    pass


class NotCommissionedError(Exception):
    pass


@dataclass
class DeviceControlState:
    device_id: str
    family: str
    identity_sha256: str = ""
    lease_id: str | None = None
    lease_token: str | None = None
    lease_owner: str | None = None
    lease_expires: float = 0.0
    manual_owner: str | None = None
    manual_expires: float = 0.0
    extra: dict = field(default_factory=dict)

    def refresh(self, now_ts: float):
        if self.lease_id and self.lease_expires < now_ts:
            self.lease_id = None
            self.lease_token = None
            self.lease_owner = None
            self.lease_expires = 0.0
        if self.manual_owner and self.manual_expires < now_ts:
            self.manual_owner = None
            self.manual_expires = 0.0

    @property
    def viewer_mode(self) -> str:
        return "read-only" if self.lease_id else ("manual" if self.manual_owner else "idle")

    def snapshot(self, now_ts: float | None = None) -> dict:
        self.refresh(time.time() if now_ts is None else now_ts)
        return {
            "id": self.device_id,
            "family": self.family,
            "kind": "physical",
            "simulated": False,
            "viewerMode": self.viewer_mode,
            "controlMode": "manual" if self.manual_owner else ("leased" if self.lease_id else "idle"),
            "leased": bool(self.lease_id),
            "leaseId": self.lease_id,
            "manualOwner": self.manual_owner,
            "identitySha256": self.identity_sha256,
            **self.extra,
        }


class ControlRegistry:
    """Thread-safe coordinator guarding every physical device on a host."""

    def __init__(self, lease_ttl: float = 30.0, manual_ttl: float = 120.0):
        self._lock = threading.RLock()
        self._devices: dict[str, DeviceControlState] = {}
        self.lease_ttl = lease_ttl
        self.manual_ttl = manual_ttl

    def sync_inventory(self, items: list[dict]):
        with self._lock:
            now_ts = time.time()
            present_ids = set()
            for item in items:
                did = str(item["id"])
                present_ids.add(did)
                state = self._devices.get(did)
                if state is None:
                    state = DeviceControlState(
                        device_id=did,
                        family=str(item["family"]),
                        identity_sha256=str(item.get("identitySha256", "")),
                    )
                    self._devices[did] = state
                elif item.get("identitySha256"):
                    state.identity_sha256 = str(item["identitySha256"])
                state.extra = {
                    k: v
                    for k, v in item.items()
                    if k not in ("id", "family", "identitySha256", "viewerMode", "controlMode", "leased", "leaseId", "manualOwner")
                }
                state.refresh(now_ts)
            for did in list(self._devices):
                if did not in present_ids:
                    state = self._devices[did]
                    state.refresh(now_ts)
                    # Keep state entry while leased/manual so expiry & conflict remain explicit.
                    if not state.lease_id and not state.manual_owner:
                        del self._devices[did]

    def _get(self, device_id: str) -> DeviceControlState:
        state = self._devices.get(device_id)
        if state is None:
            raise DeviceNotFoundError(f"Unknown device: {device_id}")
        state.refresh(time.time())
        return state

    def list_devices(self) -> list[dict]:
        with self._lock:
            now_ts = time.time()
            return [st.snapshot(now_ts) for st in sorted(self._devices.values(), key=lambda s: s.device_id)]

    def get_viewer(self, device_id: str) -> dict:
        with self._lock:
            st = self._get(device_id)
            return {
                "deviceId": st.device_id,
                "viewerMode": st.viewer_mode,
                "interactiveAllowed": not bool(st.lease_id),
                "reason": (
                    "Automated job is active; pause the job before taking manual control"
                    if st.lease_id
                    else ("Manual control active" if st.manual_owner else "Idle — read-only until armed")
                ),
            }

    def acquire_lease(self, device_id: str, owner: str, ttl: float | None = None,
                      expected_identity: str = "") -> dict:
        with self._lock:
            st = self._get(device_id)
            if expected_identity and st.identity_sha256 != expected_identity:
                raise ConflictError("Device identity mismatch; refusing to lease")
            if st.manual_owner:
                raise ConflictError(f"Device is currently under manual control by {st.manual_owner}")
            if st.lease_id:
                raise ConflictError("Device is already leased by another job")
            now_ts = time.time()
            st.lease_id = "lease-" + secrets.token_hex(8)
            st.lease_token = secrets.token_urlsafe(24)
            st.lease_owner = owner[:80]
            st.lease_expires = now_ts + float(ttl or self.lease_ttl)
            return {
                "deviceId": st.device_id,
                "leaseId": st.lease_id,
                "leaseToken": st.lease_token,
                "expires": st.lease_expires,
                "viewerMode": st.viewer_mode,
            }

    def release_lease(self, device_id: str, lease_token: str) -> dict:
        with self._lock:
            st = self._get(device_id)
            if not st.lease_id:
                return {"released": False, "viewerMode": st.viewer_mode}
            if not lease_token or not secrets.compare_digest(st.lease_token or "", lease_token):
                raise UnauthorizedError("Lease token mismatch")
            st.lease_id = None
            st.lease_token = None
            st.lease_owner = None
            st.lease_expires = 0.0
            return {"released": True, "viewerMode": st.viewer_mode}

    def set_manual(self, device_id: str, action: str, owner: str, ttl: float | None = None) -> dict:
        with self._lock:
            st = self._get(device_id)
            if action == "arm":
                if st.lease_id:
                    raise ConflictError(
                        "Device is executing an automated job; pause the job before taking manual control"
                    )
                if st.manual_owner and st.manual_owner != owner:
                    raise ConflictError(f"Manual control already held by {st.manual_owner}")
                st.manual_owner = owner[:80]
                st.manual_expires = time.time() + float(ttl or self.manual_ttl)
                return {"armed": True, "manualOwner": st.manual_owner, "viewerMode": st.viewer_mode}
            if action == "disarm":
                if st.manual_owner and st.manual_owner != owner:
                    raise UnauthorizedError("Only the current manual owner can disarm control")
                st.manual_owner = None
                st.manual_expires = 0.0
                return {"armed": False, "viewerMode": st.viewer_mode}
            raise ValueError("action must be 'arm' or 'disarm'")

    def authorize_input(self, device_id: str, *, owner: str = "", lease_token: str = "") -> DeviceControlState:
        with self._lock:
            st = self._get(device_id)
            if st.lease_id:
                if not lease_token or not secrets.compare_digest(st.lease_token or "", lease_token):
                    raise ConflictError("Device is executing an automated job (viewer is read-only)")
                return st
            if not st.manual_owner:
                raise ConflictError("Manual control is not armed")
            if st.manual_owner != owner:
                raise UnauthorizedError("Manual control is held by another operator")
            return st
