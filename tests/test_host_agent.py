"""Tests for the lightweight zero-LLM host device agent and lease/manual mutual exclusion."""

from __future__ import annotations

import threading

import httpx
import pytest

from lab.agent.adapters import RemoteAgentDriver
from lab.host_agent.discovery import parse_adb_devices, parse_hdc_targets
from lab.host_agent.server import create_server


def test_parse_hdc_targets_filters_connected():
    sample = "\n".join([
        "SN1234567890\tUSB\tConnected\tlocalhost",
        "192.0.2.20:5555\tTCP\tOffline\tlocalhost",
        "192.0.2.21:5555\tTCP\tConnected\tlocalhost",
    ])
    items = parse_hdc_targets(sample, node_id="mac-01")
    assert len(items) == 3
    by_transport = {(i["transport"], i["online"]) for i in items}
    assert ("usb", True) in by_transport
    assert ("tcp", False) in by_transport
    assert ("tcp", True) in by_transport
    assert all(i["kind"] == "physical" and i["simulated"] is False for i in items)
    assert all(i["id"].startswith("harmony-") for i in items)


def test_parse_adb_devices_distinguishes_states():
    sample = "\n".join([
        "List of devices attached",
        "emulator-5554\tdevice product:sdk model:Pixel_Test usb:1-2 transport_id:1",
        "SERIAL999\tunauthorized usb:1-3 transport_id:2",
        "192.0.2.30:5555\toffline transport_id:3",
    ])
    items = parse_adb_devices(sample, node_id="mac-01")
    assert len(items) == 3
    states = {i["state"] for i in items}
    assert states == {"ready", "diagnostic", "offline"}
    usb_ready = next(i for i in items if i["state"] == "ready")
    assert usb_ready["model"] == "Pixel Test"
    assert usb_ready["portPath"] == "1-2"


def test_parse_adb_devices_deduplicates_mdns_and_prefers_usb():
    sample = "\n".join([
        "List of devices attached",
        "192.0.2.10:5555\tdevice product:demo model:Vivo_Demo transport_id:2",
        "adb-SYNTH1234-token._adb-tls-connect._tcp\tdevice product:demo model:Vivo_Demo transport_id:1",
    ])
    items = parse_adb_devices(sample, node_id="mac-01", serial_lookup=lambda key: "SYNTH1234")
    assert len(items) == 1
    dev = items[0]
    assert dev["transport"] == "tcp"
    assert dev["targetKey"] == "192.0.2.10:5555"
    assert len(dev["aliases"]) == 2

    # When USB is also plugged in for the same canonical serial, prefer USB.
    sample_usb = sample + "\nSYNTH1234\tdevice product:demo model:Vivo_Demo usb:1-2 transport_id:3"
    items_usb = parse_adb_devices(sample_usb, node_id="mac-01", serial_lookup=lambda key: "SYNTH1234")
    assert len(items_usb) == 1
    assert items_usb[0]["transport"] == "usb"
    assert items_usb[0]["targetKey"] == "SYNTH1234"


def test_host_agent_rejects_non_loopback_bind():
    with pytest.raises(ValueError, match="loopback"):
        create_server(host="0.0.0.0", port=0)


def test_host_agent_mutual_exclusion_over_http():
    fake_devices = [
        {
            "id": "harmony-a1b2c3d4",
            "node": "mac-test",
            "family": "harmony",
            "kind": "physical",
            "simulated": False,
            "label": "HarmonyOS (USB)",
            "transport": "usb",
            "online": True,
            "present": True,
            "state": "ready",
            "diagnostic": "off",
            "identitySha256": "b" * 64,
            "adapter": "hdc",
        }
    ]
    input_calls = []
    srv = create_server(
        host="127.0.0.1",
        port=0,
        node_id="mac-test",
        token="secret-tok",
        discover_fn=lambda: ({"hdc": "/bin/hdc", "adb": None}, fake_devices),
        input_fn=lambda did, body: input_calls.append((did, body)) or {"ok": True},
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": "Bearer secret-tok"}
    try:
        # Health requires no auth and confirms zero LLM.
        h = httpx.get(f"{base}/health", trust_env=False).json()
        assert h["ok"] is True and h["llmEnabled"] is False

        # Wrong token rejected.
        assert httpx.get(f"{base}/v1/devices", headers={"Authorization": "Bearer bad"}, trust_env=False).status_code == 401

        # RemoteAgentDriver discovery works.
        driver = RemoteAgentDriver(base, token="secret-tok")
        found = driver.discover()
        assert len(found) == 1 and found[0].id == "harmony-a1b2c3d4" and found[0].viewer_mode == "idle"

        did = "harmony-a1b2c3d4"
        # Acquire automation lease -> viewer becomes strictly read-only.
        lease_r = httpx.post(
            f"{base}/v1/devices/{did}/lease",
            json={"owner": "job-1", "expectedIdentity": "b" * 64},
            headers=auth,
            trust_env=False,
        )
        assert lease_r.status_code == 200
        lease_token = lease_r.json()["leaseToken"]
        assert driver.viewer_mode(did) == "read-only"

        # Manual takeover and manual input MUST be blocked while leased.
        assert httpx.post(f"{base}/v1/devices/{did}/manual", json={"action": "arm", "owner": "op1"}, headers=auth, trust_env=False).status_code == 409
        assert httpx.post(f"{base}/v1/devices/{did}/input", json={"owner": "op1", "type": "tap"}, headers=auth, trust_env=False).status_code == 409

        # Lease holder CAN send input.
        assert httpx.post(f"{base}/v1/devices/{did}/input", json={"leaseToken": lease_token, "type": "tap"}, headers=auth, trust_env=False).status_code == 200
        assert len(input_calls) == 1

        # Wrong lease token cannot release lease.
        assert httpx.delete(f"{base}/v1/devices/{did}/lease", headers={**auth, "X-Lease-Token": "wrong"}, trust_env=False).status_code == 403

        # Release lease -> operator can arm manual control -> blocks new leases until disarmed.
        assert httpx.delete(f"{base}/v1/devices/{did}/lease", headers={**auth, "X-Lease-Token": lease_token}, trust_env=False).status_code == 200
        assert httpx.post(f"{base}/v1/devices/{did}/manual", json={"action": "arm", "owner": "op1"}, headers=auth, trust_env=False).status_code == 200
        assert driver.viewer_mode(did) == "manual"
        assert httpx.post(f"{base}/v1/devices/{did}/lease", json={"owner": "job-2"}, headers=auth, trust_env=False).status_code == 409
        assert httpx.post(f"{base}/v1/devices/{did}/manual", json={"action": "disarm", "owner": "op1"}, headers=auth, trust_env=False).status_code == 200
        assert httpx.post(f"{base}/v1/devices/{did}/lease", json={"owner": "job-2"}, headers=auth, trust_env=False).status_code == 200
    finally:
        srv.shutdown()
        srv.server_close()
