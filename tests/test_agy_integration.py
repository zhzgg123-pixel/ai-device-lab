"""Tests for agy CLI planner, independent blind reviewer, and multi-round scheduler."""

from __future__ import annotations

import json

import pytest

from lab import settings, storage
from lab.ai import engine
from lab.ai.codex_io import ModelError
from lab.platform import scheduler


def _setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "VAR", tmp_path)
    monkeypatch.setattr(storage, "DB", tmp_path / "platform" / "lab.sqlite3")
    monkeypatch.setattr(engine, "VAR", tmp_path)
    storage.bootstrap()


def _fake_infer_factory(responses: dict[str, tuple[dict, str]]):
    def fake_infer(*, model, prompt, schema, cwd, timeout):
        if "BLIND audit" in prompt:
            payload, actual = responses["review"]
        else:
            payload, actual = responses["plan"]
        return json.dumps(payload), {
            "via": "agy-cli",
            "client": "1.5.31",
            "requested": model,
            "actual": actual,
            "modelEvidence": "provider",
            "elapsed_ms": 1200,
        }

    return fake_infer


def test_blind_review_prompt_strips_runner_verdict():
    prompt = engine.build_blind_review_prompt(
        "Check free item pricing",
        "demo-v1-bug",
        [{"ref": "RULE-1", "title": "Free stays zero", "body": "0.00 must stay 0.00"}],
        engine.sanitize_readings_for_blind_review([
            {
                "round": 1,
                "scenario": "cart.free_item",
                "device": "android",
                "status": "done",
                "verdict": "FAIL",
                "summary": "partnerFen: expected 0, got 9800",
                "observed": json.dumps({"ownerFen": 0, "partnerFen": 9800}),
            }
        ]),
        ["cart.free_item"],
        allow_followup=True,
    )
    assert "partnerFen" in prompt
    assert "9800" in prompt
    assert "expected 0, got 9800" not in prompt
    assert '"verdict"' not in prompt


def test_planner_rejects_hallucinated_scenarios_and_receipt_mismatch(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    with storage.db(True) as c:
        tid = scheduler.enqueue_task(
            c, "demo", "target-demo-v1-bug", "local", "AI test", "Check free item",
            [], ["android"], {"artifact": {}, "signature": ""},
            ai_mode="agy", model="gemini-4-neon-low", max_rounds=2,
        )

    # Receipt mismatch must fail closed and persist failed call.
    bad_infer = _fake_infer_factory({
        "plan": (
            {"title": "T", "reasoning": "r", "scenarios": ["cart.free_item"], "devices": ["android"], "gaps": []},
            "gemini-4-carbon-high",
        ),
    })
    with pytest.raises(ModelError):
        engine.plan_round_one(
            task_id=tid, revision=1, request_text="Check free item", release="demo-v1-bug",
            requested_devices=["android"], knowledge=[], model="gemini-4-neon-low", infer_fn=bad_infer,
        )
    with storage.db() as c:
        failed_calls = storage.rows(c, "SELECT state, error FROM calls WHERE task=?", (tid,))
        assert len(failed_calls) == 1 and failed_calls[0]["state"] == "failed"

    # Hallucinated scenario IDs only -> rejected.
    ghost_infer = _fake_infer_factory({
        "plan": (
            {"title": "T", "reasoning": "r", "scenarios": ["cart.does_not_exist"], "devices": ["android"], "gaps": []},
            "gemini-4-neon-low",
        ),
    })
    with pytest.raises(ModelError, match="no valid scenarios"):
        engine.plan_round_one(
            task_id=tid, revision=1, request_text="Check free item", release="demo-v1-bug",
            requested_devices=["android"], knowledge=[], model="gemini-4-neon-low", infer_fn=ghost_infer,
        )


def test_scheduler_multi_round_plan_execute_review_followup(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch)
    fake_infer = _fake_infer_factory({
        "plan": (
            {
                "title": "Free item & coupon audit",
                "reasoning": "Start with free item split-pay",
                "scenarios": ["cart.free_item", "invented.case"],
                "devices": ["android", "ios"],  # ios not requested -> must be filtered out
                "gaps": ["live payment gateway not available"],
            },
            "gemini-4-neon-low",
        ),
        "review": (
            {
                "summary": "Free item showed 9800 for partner; check personal coupon next.",
                "verdict_opinion": "FAIL",
                "gaps": ["coupon rounding boundary"],
                "followup_scenarios": ["cart.free_item", "cart.coupon_personal"],  # free_item must be deduped
                "followup_reason": "Verify coupon isolation",
            },
            "gemini-4-neon-low",
        ),
    })

    with storage.db(True) as c:
        tid = scheduler.enqueue_task(
            c, "demo", "target-demo-v1-bug", "local", "Initial", "Check free item & coupon",
            [], ["android"], {"artifact": {}, "signature": ""},
            ai_mode="agy", model="gemini-4-neon-low", max_rounds=2,
        )

    # Tick 1 -> runs agy planner, queues Round 1 (only cart.free_item on android).
    scheduler.tick(infer_fn=fake_infer)
    with storage.db(True) as c:
        task = storage.one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
        assert task["phase"] == "executing" and task["round"] == 1
        jobs = storage.rows(c, "SELECT * FROM jobs WHERE task=?", (tid,))
        assert [(j["scenario"], j["device"]) for j in jobs] == [("cart.free_item", "android")]
        # Simulate worker completing Round 1 with seeded bug reading.
        storage.change(
            c, "jobs", jobs[0]["id"], status="done", verdict="FAIL",
            observed=json.dumps({"ownerFen": 0, "partnerFen": 9800}),
            summary="partnerFen: expected 0, got 9800",
        )

    # Tick 2 -> runs blind review, deduplicates cart.free_item, queues Round 2 (cart.coupon_personal).
    scheduler.tick(infer_fn=fake_infer)
    with storage.db(True) as c:
        task = storage.one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
        assert task["phase"] == "executing" and task["round"] == 2
        r2_jobs = storage.rows(c, "SELECT * FROM jobs WHERE task=? AND round=2", (tid,))
        assert [(j["scenario"], j["device"]) for j in r2_jobs] == [("cart.coupon_personal", "android")]
        storage.change(
            c, "jobs", r2_jobs[0]["id"], status="done", verdict="PASS",
            observed=json.dumps({"ownerFen": 1750, "partnerFen": 2600}),
            summary="ok",
        )

    # Tick 3 -> runs Round 2 review (max_rounds reached -> no R3), finalizes report.
    scheduler.tick(infer_fn=fake_infer)
    with storage.db() as c:
        task = storage.one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
        assert task["status"] == "done" and task["phase"] == "complete" and task["verdict"] == "FAIL"
        calls = storage.rows(c, "SELECT role, round, state FROM calls WHERE task=? ORDER BY started", (tid,))
        assert [(x["role"], x["round"], x["state"]) for x in calls] == [
            ("plan", 1, "done"),
            ("review", 1, "done"),
            ("review", 2, "done"),
        ]
        reviews = storage.rows(c, "SELECT round FROM reviews WHERE task=? ORDER BY round", (tid,))
        assert [r["round"] for r in reviews] == [1, 2]


def test_agy_catalogue_and_route_include_gemini_helium(monkeypatch):
    from types import SimpleNamespace
    from lab.ai import agy_io, routes

    sample = "\n".join([
        "gemini-4-neon-low\tGemini Neon (Low)",
        "gemini-helium-low\tGemini Helium (Low)",
        "gemini-helium-high\tGemini Helium (High)",
        "gemini-helium-flash\tBlocked",
        "gemini-pro-orchestrator\tOrchestrator",
    ])
    monkeypatch.setattr(agy_io, "agy_path", lambda: "agy")
    monkeypatch.setattr(agy_io, "version", lambda _p: "1.6.1")
    monkeypatch.setattr(agy_io, "run_read", lambda *_a, **_k: SimpleNamespace(stdout=sample, stderr="", returncode=0))

    info = routes.discover_agy(refresh=True)["Gemini"]
    assert info["ready"] is True
    assert info["models"] == ["gemini-4-neon-low", "gemini-helium-high", "gemini-helium-low"]
    assert routes.route("gemini-helium-xhigh") == "Gemini"
    with pytest.raises(ModelError):
        routes.route("gemini-helium-flash")
    with pytest.raises(ModelError):
        routes.route("gemini-pro-orchestrator")
