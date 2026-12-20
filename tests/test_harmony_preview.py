"""Tests for config-driven HarmonyOS preview bridge (no real hardware required)."""

from __future__ import annotations

import json
import subprocess

import pytest

from lab.platform import harmony_capture, harmony_preview


def _write_pin(tmp_path, **overrides):
    ssh_cfg = tmp_path / "ssh.conf"
    ssh_cfg.write_text("Host mac-host.example\n", encoding="utf-8")
    pin = {
        "ssh_config": str(ssh_cfg),
        "ssh_alias": "mac-host.example",
        "jump_alias": "jump-host.example",
        "lan": "mac-mini.local",
        "target": "192.0.2.10:5555",
        "udid_sha256": "a" * 64,
        "screen_size": [1224, 2776],
        "allowed_scales": [[306, 694], [612, 1388]],
        **overrides,
    }
    path = tmp_path / "harmony-preview.json"
    path.write_text(json.dumps(pin), encoding="utf-8")
    return path


def test_binding_loads_config_without_hardcoded_hosts(tmp_path, monkeypatch):
    pin_path = _write_pin(tmp_path)
    monkeypatch.setattr(harmony_preview, "PIN", pin_path)
    cfg = harmony_preview.binding()
    assert cfg.ssh_alias == "mac-host.example"
    assert cfg.jump_alias == "jump-host.example"
    assert cfg.target == "192.0.2.10:5555"

    lan_cmd = harmony_preview.ssh_command(cfg, cfg.lan)
    assert "ProxyCommand=none" in lan_cmd
    assert f"HostName={cfg.lan}" in lan_cmd
    assert lan_cmd[-1] == "mac-host.example"

    jump_cmd = harmony_preview.ssh_command(cfg, "")
    assert "-J" in jump_cmd and "jump-host.example" in jump_cmd


def test_binding_rejects_missing_or_invalid_pin(tmp_path, monkeypatch):
    monkeypatch.setattr(harmony_preview, "PIN", tmp_path / "missing.json")
    with pytest.raises(harmony_preview.Unavailable) as exc:
        harmony_preview.binding()
    assert str(exc.value) == "PIN"

    bad_pin = _write_pin(tmp_path, udid_sha256="not-a-sha")
    monkeypatch.setattr(harmony_preview, "PIN", bad_pin)
    with pytest.raises(harmony_preview.Unavailable):
        harmony_preview.binding()


def test_bridge_falls_back_from_lan_to_jump(tmp_path, monkeypatch):
    pin_path = _write_pin(tmp_path)
    monkeypatch.setattr(harmony_preview, "PIN", pin_path)
    cfg = harmony_preview.binding()

    attempts = []

    class FakeStdin:
        def write(self, data):
            pass

        def flush(self):
            pass

        def close(self):
            pass

    class FakeStdout:
        def __init__(self, lines):
            self._lines = list(lines)

        def readline(self, _n=-1):
            return self._lines.pop(0) if self._lines else b""

        def close(self):
            pass

    class FakeProc:
        def __init__(self, lines):
            self.stdin = FakeStdin()
            self.stdout = FakeStdout(lines)

        def poll(self):
            return None

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **_kwargs):
        attempts.append(cmd)
        if any("HostName=" in part for part in cmd):
            raise subprocess.SubprocessError("LAN unreachable")
        return FakeProc([b"MAC_READY\n", b"READY TCP\n"])

    monkeypatch.setattr(harmony_preview.subprocess, "Popen", fake_popen)
    bridge = harmony_preview.MacBridge()
    assert bridge.open(cfg, b"pass\n") == "READY TCP"
    assert bridge.route == "jump"
    assert len(attempts) == 2


def test_touch_size_respects_allowed_scales(tmp_path, monkeypatch):
    pin_path = _write_pin(tmp_path)
    monkeypatch.setattr(harmony_preview, "PIN", pin_path)
    cfg = harmony_preview.binding()
    assert harmony_preview.touch_size(306, 694, cfg) == (1224, 2776)
    assert harmony_preview.touch_size(694, 306, cfg) == (2776, 1224)
    assert harmony_preview.touch_size(999, 999, cfg) is None


def test_capture_uses_generic_temp_prefix():
    src = open(harmony_capture.__file__, encoding="utf-8").read()
    assert "device-lab-preview-" in src
    assert 'tempfile.TemporaryDirectory(prefix="device-lab-preview-")' in src
