"""Tests for dynamic multi-device pooling and strict simulated vs. physical separation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from lab import settings, storage
from lab.platform import api, fleet, scheduler


def _setup_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "VAR", tmp_path)
    monkeypatch.setattr(storage, "DB", tmp_path / "platform" / "lab.sqlite3")
    monkeypatch.setattr(fleet, "NODE_ID", "node-test")
    (tmp_path / "secrets").mkdir(parents=True, exist_ok=True)
    (tmp_path / "secrets" / "node-node-test").write_text("test-token", encoding="utf-8")
    monkeypatch.setattr(settings, "VAR", tmp_path)
    monkeypatch.setattr(fleet, "require", lambda req, key: None)
    storage.bootstrap()
    return TestClient(api.app, base_url=f"http://127.0.0.1:{api.PORT}")


def test_classify_device_rejects_spoofing():
    assert fleet.classify_device("android", {"simulated": True}) == ("android", "Android", True)
    assert fleet.classify_device("android", {"simulated": False, "kind": "physical"}) is None
    assert fleet.classify_device("harmony-a1b2c3d4", {"family": "harmony", "kind": "physical", "simulated": False}) == (
        "harmony", "HarmonyOS (harmony-a1b2c3d4)", False
    )
    assert fleet.classify_device("harmony-a1b2c3d4", {"family": "harmony", "kind": "physical", "simulated": True}) is None
    assert fleet.classify_device("harmony-a1b2c3d4", {"family": "android", "kind": "physical", "simulated": False}) is None
    assert fleet.classify_device("bad id!", {"family": "harmony", "kind": "physical", "simulated": False}) is None


def test_dynamic_pool_heartbeat_and_removal(tmp_path, monkeypatch):
    client = _setup_isolated(tmp_path, monkeypatch)
    headers = {"x-node-id": "node-test"}

    hb1 = {
        "boot": "boot1",
        "name": "Lab Node",
        "accepting": True,
        "stats": {"active": 0},
        "held": [],
        "devices": {
            "android": {"online": True, "simulated": True, "diagnostic": "off", "viewport": [393, 852]},
            "harmony-1111aaaa": {
                "family": "harmony", "kind": "physical", "simulated": False,
                "label": "Harmony USB #1", "transport": "usb", "online": True, "diagnostic": "off",
            },
            "harmony-2222bbbb": {
                "family": "harmony", "kind": "physical", "simulated": False,
                "label": "Harmony TCP #2", "transport": "tcp", "online": True, "diagnostic": "off",
            },
            "android-3333cccc": {
                "family": "android", "kind": "physical", "simulated": False,
                "label": "Android Pixel", "transport": "usb", "online": True, "diagnostic": "off",
            },
            # Spoofed payload must be ignored
            "ios": {"online": True, "simulated": False, "kind": "physical"},
        },
    }
    r = client.post("/node/v1/heartbeat", json=hb1, headers=headers)
    assert r.status_code == 200
    assert set(r.json()["accepted"]) == {"android", "harmony-1111aaaa", "harmony-2222bbbb", "android-3333cccc"}

    with storage.db() as c:
        rows = {row["id"]: row for row in storage.rows(c, "SELECT id, family, state FROM devices")}
        assert rows["harmony-1111aaaa"]["state"] == "ready"
        assert rows["android-3333cccc"]["family"] == "android"
        assert "ios" not in rows

    # Unplug harmony-2222bbbb; it should be marked removed while others stay ready.
    hb2 = {**hb1, "devices": {k: v for k, v in hb1["devices"].items() if k != "harmony-2222bbbb"}}
    r2 = client.post("/node/v1/heartbeat", json=hb2, headers=headers)
    assert r2.status_code == 200
    with storage.db() as c:
        rows = {row["id"]: row for row in storage.rows(c, "SELECT id, state FROM devices")}
        assert rows["harmony-2222bbbb"]["state"] == "removed"
        assert rows["harmony-1111aaaa"]["state"] == "ready"


def test_scheduler_refuses_browser_case_on_physical_device(tmp_path, monkeypatch):
    client = _setup_isolated(tmp_path, monkeypatch)
    headers = {"x-node-id": "node-test"}
    hb = {
        "boot": "boot1",
        "name": "Lab Node",
        "accepting": True,
        "stats": {},
        "held": [],
        "devices": {
            "harmony-1111aaaa": {
                "family": "harmony", "kind": "physical", "simulated": False,
                "label": "Harmony USB #1", "transport": "usb", "online": True, "diagnostic": "off",
            },
        },
    }
    assert client.post("/node/v1/heartbeat", json=hb, headers=headers).status_code == 200
    with storage.db(True) as c:
        with pytest.raises(ValueError, match="Cannot dispatch simulated browser scenarios"):
            scheduler.enqueue_task(
                c, "demo", "target-demo-v1", "local", "Invalid", "Test",
                ["cart.free_item"], ["harmony-1111aaaa"], {"artifact": {}, "signature": ""},
            )


def test_manual_control_blocks_job_claim(tmp_path, monkeypatch):
    client = _setup_isolated(tmp_path, monkeypatch)
    headers = {"x-node-id": "node-test"}
    hb = {
        "boot": "boot1",
        "name": "Lab Node",
        "accepting": True,
        "stats": {},
        "held": [],
        "devices": {
            "android": {
                "online": True, "simulated": True, "diagnostic": "off", "controlMode": "manual",
            },
        },
    }
    assert client.post("/node/v1/heartbeat", json=hb, headers=headers).status_code == 200
    with storage.db(True) as c:
        scheduler.enqueue_task(
            c, "demo", "target-demo-v1", "local", "Queued", "Test",
            ["cart.free_item"], ["android"], {"artifact": {}, "signature": ""},
        )
    claim = client.post("/node/v1/claim", json={"device": "android", "boot": "boot1"}, headers=headers)
    assert claim.status_code == 200
    assert claim.json() == {}
