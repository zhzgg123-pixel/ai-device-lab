"""Tests for config-driven Android live preview and scrcpy header parsing."""

from __future__ import annotations

import json
import struct

import pytest

from lab.platform import android_capture, android_preview, android_stream


def _write_pin(tmp_path, **overrides):
    ssh_cfg = tmp_path / "ssh.conf"
    ssh_cfg.write_text("Host mac-host.example\n", encoding="utf-8")
    pin = {
        "ssh_config": str(ssh_cfg),
        "ssh_alias": "mac-host.example",
        "jump_alias": "jump-host.example",
        "lan": "mac-mini.local",
        "target": "192.0.2.10:5555",
        "serial_sha256": "c" * 64,
        **overrides,
    }
    path = tmp_path / "android-preview.json"
    path.write_text(json.dumps(pin), encoding="utf-8")
    return path


def test_android_binding_loads_and_validates(tmp_path, monkeypatch):
    pin_path = _write_pin(tmp_path)
    monkeypatch.setattr(android_preview, "PIN", pin_path)
    cfg = android_preview.binding()
    assert cfg.ssh_alias == "mac-host.example"
    assert cfg.target == "192.0.2.10:5555"
    assert cfg.udid_sha256 == "c" * 64

    monkeypatch.setattr(android_preview, "PIN", tmp_path / "missing.json")
    with pytest.raises(android_preview.Unavailable) as exc:
        android_preview.binding()
    assert str(exc.value) == "PIN"

    bad = _write_pin(tmp_path, serial_sha256="bad")
    monkeypatch.setattr(android_preview, "PIN", bad)
    with pytest.raises(android_preview.Unavailable):
        android_preview.binding()


def test_parse_video_header_supports_scrcpy_v5_and_legacy():
    class FakeSock:
        def __init__(self, payload: bytes):
            self.buf = bytearray(payload)

        def recv(self, n: int) -> bytes:
            out = bytes(self.buf[:n])
            del self.buf[:n]
            return out

    # scrcpy 5.x 16-byte header (codec + flags with high bit + width + height)
    hdr_v5 = struct.pack(">4sIII", b"h264", 0x80000000, 324, 720)
    assert android_stream.parse_video_header(FakeSock(hdr_v5)) == (324, 720)

    # Legacy 12-byte header (codec + width + height)
    hdr_legacy = struct.pack(">4sII", b"h264", 720, 1600)
    assert android_stream.parse_video_header(FakeSock(hdr_legacy)) == (720, 1600)


def test_connected_adb_marks_mdns_tls_as_tcp(monkeypatch):
    sample = "\n".join([
        "List of devices attached",
        "192.0.2.10:5555 device product:demo model:PhoneA transport_id:2",
        "adb-SYNTH1234-abc._adb-tls-connect._tcp device product:demo model:PhoneA transport_id:1",
        "SYNTHUSB5678 device product:usb model:PhoneB transport_id:3",
        "192.0.2.99:5555 offline transport_id:4",
    ]).encode("utf-8")
    monkeypatch.setattr(android_capture, "run", lambda *a, **k: sample)
    routes = android_capture.connected_adb("adb")
    assert routes == {
        "192.0.2.10:5555": "TCP",
        "adb-SYNTH1234-abc._adb-tls-connect._tcp": "TCP",
        "SYNTHUSB5678": "USB",
    }


def test_connect_live_ignores_early_ping_message(tmp_path):
    import asyncio
    import time

    class FakeBridge:
        stage = "lan"

        def open(self, cfg, source):
            time.sleep(0.15)
            return "LIVE TCP 1080 2400 DemoPhone"

        def cancel(self):
            pass

    class FakeWS:
        query_params = {"progress": "1"}

        def __init__(self):
            self.sent = []
            self._events = [{"type": "websocket.receive", "text": "ping"}]

        async def receive(self):
            if self._events:
                await asyncio.sleep(0.02)
                return self._events.pop(0)
            await asyncio.sleep(5)
            return {"type": "websocket.disconnect"}

        async def send_json(self, data):
            self.sent.append(data)

    cfg = android_preview.PreviewConfig(
        ssh_config="unused",
        ssh_alias="mac-host.example",
        jump_alias="",
        lan="mac-mini.local",
        target="192.0.2.10:5555",
        udid_sha256="c" * 64,
        screen_width=0,
        screen_height=0,
        allowed_scales=(),
    )
    ws = FakeWS()
    result = asyncio.run(android_preview.connect_live(ws, FakeBridge(), cfg))
    assert result == "LIVE TCP 1080 2400 DemoPhone"
    assert {"connecting": "lan"} in ws.sent
