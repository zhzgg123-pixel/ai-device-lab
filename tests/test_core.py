"""Offline unit tests for core framework guarantees."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from lab import bundles, fixture, rules, storage
from lab.agent.adapters import physical_capabilities
from lab.ai.routes import ModelError, route
from lab.platform.coverage import summarize_verdict
from lab.platform.export import render_html
from lab.settings import VAR, sha


def test_bootstrap_and_migrations(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB", tmp_path / "lab.sqlite3")
    storage.bootstrap()
    with storage.db() as c:
        ver = c.execute("SELECT max(version) FROM migrations").fetchone()[0]
        assert ver == 7
        targets = storage.rows(c, "SELECT id, release FROM targets ORDER BY id")
        assert [t["release"] for t in targets] == ["demo-v1", "demo-v1-bug"]


def test_signed_manifest_verification(tmp_path, monkeypatch):
    priv = tmp_path / "secrets" / "ci.key"
    pub = tmp_path / "secrets" / "ci.pub"
    storage.ensure_keypair(priv, pub)
    monkeypatch.setattr(bundles, "VAR", tmp_path)

    payload = b"hello-demo"
    manifest = {
        "kind": "web",
        "platform": "web",
        "environment": "isolated",
        "release": "demo-v1",
        "digest": sha(payload),
        "size": len(payload),
    }
    env = storage.sign_manifest(manifest, priv)
    assert bundles.verify(env, pin=sha(payload), platform="web", env="isolated")["release"] == "demo-v1"

    tampered = {"artifact": {**manifest, "release": "demo-v1-bug"}, "signature": env["signature"]}
    with pytest.raises(bundles.Reject):
        bundles.verify(tampered)


def test_model_routing_policy_rejects_fallback():
    assert route("gpt-6.3-astra") == "GPT"
    assert route("gemini-4-neon-high") == "Gemini"
    for blocked in ("gpt-5-mini", "gemini-2-flash", "qwen-local", "random-model"):
        with pytest.raises(ModelError):
            route(blocked)


def test_physical_adapters_fail_closed():
    caps = physical_capabilities()
    assert set(caps) == {"android", "harmony", "ios"}
    for info in caps.values():
        assert info["state"] == "not-commissioned"
        assert info["simulated"] is False


def test_demo_fixture_clean_vs_seeded_bug():
    clean = fixture.compute_quote(0, 0, "split", "demo-v1")
    buggy = fixture.compute_quote(0, 0, "split", "demo-v1-bug")
    assert clean["ownerFen"] == 0 and clean["partnerFen"] == 0
    assert buggy["ownerFen"] == 0 and buggy["partnerFen"] == 9800


def test_verdict_rollup_and_html_export():
    assert summarize_verdict(["PASS", "FAIL", "PASS"]) == "FAIL"
    assert summarize_verdict(["PASS", "BLOCKED"]) == "BLOCKED"
    assert summarize_verdict(["PASS", "PASS"]) == "PASS"
    assert summarize_verdict([]) == "NOT_RUN"

    html_out = render_html({
        "task": {"title": "Demo <Check>"},
        "verdict": "FAIL",
        "scopeNote": "Simulated viewports",
        "counts": {"total": 1, "pass": 0, "fail": 1, "blocked": 0, "inconclusive": 0},
        "jobs": [{"scenario": "cart.free_item", "device": "harmony", "verdict": "FAIL", "summary": "partnerFen: 9800"}],
    })
    assert "Demo &lt;Check&gt;" in html_out
    assert "cart.free_item" in html_out


def test_rule_snapshot_detects_change():
    snap = rules.snapshot("cart.free_item")
    assert rules.current("cart.free_item", snap)
    assert not rules.current("cart.free_item", {**snap, "intent": "mutated"})
