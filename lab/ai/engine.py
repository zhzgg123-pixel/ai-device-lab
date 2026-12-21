"""AI Planner & Independent Blind Reviewer powered by Antigravity CLI (`agy`).

Guarantees:
1. Strict JSON schema validation; never accepts free-form text or unallowlisted scenarios.
2. Zero silent model fallback: errors and mismatched model receipts are persisted and surfaced.
3. Blind review: the reviewer sees only the user request, knowledge rules, and anonymous
   observed readings — never the runner's PASS/FAIL verdict string.
4. Deduplicated follow-up: Round 2 runs only genuinely new scenario+device pairs.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Callable

from ..cases import CASES, supports
from ..settings import DEVICES, VAR, dump, now, sha, uid
from ..storage import change, db, insert
from . import agy_io, schema
from .codex_io import ModelError
from .routes import route

DEFAULT_AGY_MODEL = "gemini-4-neon-low"

PLAN_SCHEMA = schema.obj(
    title=schema.TEXT,
    reasoning=schema.TEXT,
    scenarios=schema.seq(schema.TEXT),
    devices=schema.seq(schema.TEXT),
    gaps=schema.seq(schema.TEXT),
)

REVIEW_SCHEMA = schema.obj(
    summary=schema.TEXT,
    verdict_opinion=schema.choices("PASS", "FAIL", "INCONCLUSIVE"),
    gaps=schema.seq(schema.TEXT),
    followup_scenarios=schema.seq(schema.TEXT),
    followup_reason=schema.TEXT,
)


def _record_call_start(task_id: str, revision: int, round_num: int, role: str, model: str, prompt: str) -> str:
    cid = uid("c")
    with db(True) as c:
        insert(
            c,
            "calls",
            id=cid,
            task=task_id,
            revision=revision,
            round=round_num,
            role=role,
            model=model,
            via="agy-cli",
            state="running",
            started=now(),
            finished=None,
            input_hash=sha(prompt.encode("utf-8")),
            payload=prompt[:4000],
            response="",
            receipt=dump({}),
            error="",
            cost=None,
            cost_basis="unknown",
        )
    return cid


def _record_call_finish(cid: str, *, state: str, response: dict | str = "", receipt: dict | None = None, error: str = ""):
    with db(True) as c:
        change(
            c,
            "calls",
            cid,
            state=state,
            finished=now(),
            response=dump(response) if isinstance(response, (dict, list)) else str(response)[:8000],
            receipt=dump(receipt or {}),
            error=str(error)[:500],
        )


def invoke_agy_json(
    *,
    task_id: str,
    revision: int,
    round_num: int,
    role: str,
    model: str,
    prompt: str,
    response_schema: dict,
    timeout: int = 120,
    infer_fn: Callable | None = None,
) -> tuple[dict, str]:
    route_family = route(model)
    if route_family != "Gemini":
        raise ModelError(f"Only Gemini models via agy CLI are supported here (got {model})", kind="policy")

    cid = _record_call_start(task_id, revision, round_num, role, model, prompt)
    runner = infer_fn or agy_io.infer
    try:
        raw, receipt = runner(
            model=model,
            prompt=prompt,
            schema=response_schema,
            cwd=VAR / "isolated",
            timeout=timeout,
        )
        if receipt.get("actual") != model or receipt.get("requested") != model:
            raise ModelError("Returned model receipt did not match requested model", kind="mismatch", receipt=receipt)
        parsed = schema.check(json.loads(raw), response_schema)
        _record_call_finish(cid, state="done", response=parsed, receipt=receipt)
        return parsed, cid
    except ModelError as exc:
        _record_call_finish(cid, state="failed", receipt=getattr(exc, "receipt", None), error=str(exc))
        raise
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        _record_call_finish(cid, state="failed", error=f"Invalid structured output: {exc}")
        raise ModelError(f"agy output failed schema validation: {exc}", kind="invalid") from exc
    except Exception as exc:
        _record_call_finish(cid, state="failed", error=f"{type(exc).__name__}: {exc}")
        raise ModelError(f"agy invocation failed: {exc}", kind="error") from exc


def build_plan_prompt(request_text: str, release: str, allowed_devices: list[str], knowledge: list[dict]) -> str:
    catalog = [
        {"id": code, "title": spec["title"], "intent": spec["intent"], "group": spec["group"], "params": spec["params"]}
        for code, spec in CASES.items()
        if supports(code, release)
    ]
    kb = [{"ref": k["ref"], "title": k["title"], "rule": k["body"]} for k in knowledge]
    return (
        "You are a test planner for AI Device Lab. Select the minimal high-value Round 1 plan "
        "using ONLY scenario IDs from the provided catalog and device IDs from allowed_devices.\n"
        "Respond strictly with JSON matching the schema. Keep reasoning concise.\n"
        "Write human-readable fields (title, reasoning, gaps) in the same language as USER_REQUEST "
        "(use plain Simplified Chinese when USER_REQUEST is Chinese). Keep JSON keys and scenario/device IDs exact.\n"
        "If the request asks for something not supported by the catalog, list it clearly in gaps.\n\n"
        f"USER_REQUEST:\n{request_text}\n\n"
        f"TARGET_RELEASE: {release}\n"
        f"ALLOWED_DEVICES: {json.dumps(allowed_devices)}\n"
        f"SCENARIO_CATALOG:\n{json.dumps(catalog, ensure_ascii=False)}\n"
        f"CONFIRMED_RULES:\n{json.dumps(kb, ensure_ascii=False)}\n"
    )


def build_blind_review_prompt(
    request_text: str,
    release: str,
    knowledge: list[dict],
    anonymous_readings: list[dict],
    already_run: list[str],
    allow_followup: bool,
) -> str:
    remaining = [
        {"id": code, "title": spec["title"], "intent": spec["intent"], "group": spec["group"]}
        for code, spec in CASES.items()
        if supports(code, release) and code not in already_run
    ]
    kb = [{"ref": k["ref"], "title": k["title"], "rule": k["body"]} for k in knowledge]
    return (
        "You are an independent QA reviewer performing a BLIND audit. "
        "You are given the user request, confirmed rules, and raw observed readings ONLY (no runner verdict).\n"
        "1. Judge verdict_opinion ('PASS', 'FAIL', or 'INCONCLUSIVE') strictly from the observed readings vs rules.\n"
        "2. List any missing coverage or ambiguous expectations in gaps.\n"
        "Write human-readable fields (summary, followup_reason, gaps) in the same language as USER_REQUEST "
        "(use plain Simplified Chinese when USER_REQUEST is Chinese). Keep JSON keys, verdict_opinion, and scenario IDs exact.\n"
        + (
            "3. Optionally pick 1-2 genuinely useful unrun scenario IDs from remaining_scenarios for Round 2 "
            "in followup_scenarios (or [] if coverage is sufficient). Do NOT invent new IDs.\n\n"
            if allow_followup
            else "3. Set followup_scenarios to [] because follow-up rounds are disabled.\n\n"
        )
        + f"USER_REQUEST:\n{request_text}\n\n"
        f"CONFIRMED_RULES:\n{json.dumps(kb, ensure_ascii=False)}\n"
        f"ALREADY_RUN_SCENARIOS: {json.dumps(already_run)}\n"
        f"ANONYMOUS_READINGS:\n{json.dumps(anonymous_readings, ensure_ascii=False)}\n"
        f"REMAINING_SCENARIOS:\n{json.dumps(remaining, ensure_ascii=False)}\n"
    )


def sanitize_readings_for_blind_review(jobs: list[dict]) -> list[dict]:
    """Strip runner PASS/FAIL verdicts and summary text so review stays truly independent."""
    readings = []
    for j in jobs:
        readings.append(
            {
                "round": j["round"],
                "scenario": j["scenario"],
                "device": j["device"],
                "expected": CASES.get(j["scenario"], {}).get("expected", {}),
                "observed": json.loads(j["observed"]) if isinstance(j["observed"], str) and j["observed"] else (j["observed"] or {}),
                "executionState": "completed" if j["status"] == "done" else j["status"],
            }
        )
    return readings


def plan_round_one(
    *,
    task_id: str,
    revision: int,
    request_text: str,
    release: str,
    requested_devices: list[str],
    knowledge: list[dict],
    model: str,
    infer_fn: Callable | None = None,
) -> tuple[dict, str, list[str], list[str]]:
    allowed_devices = [d for d in requested_devices if d in DEVICES] or ["android"]
    prompt = build_plan_prompt(request_text, release, allowed_devices, knowledge)
    plan, cid = invoke_agy_json(
        task_id=task_id,
        revision=revision,
        round_num=1,
        role="plan",
        model=model,
        prompt=prompt,
        response_schema=PLAN_SCHEMA,
        infer_fn=infer_fn,
    )
    chosen_cases = []
    for sc in plan["scenarios"]:
        if sc in CASES and supports(sc, release) and sc not in chosen_cases:
            chosen_cases.append(sc)
    if not chosen_cases:
        raise ModelError("Planner returned no valid scenarios supported by this target release", kind="invalid")
    chosen_devices = []
    for dv in plan["devices"]:
        if dv in allowed_devices and dv not in chosen_devices:
            chosen_devices.append(dv)
    if not chosen_devices:
        chosen_devices = allowed_devices
    return plan, cid, chosen_cases, chosen_devices


def review_round(
    *,
    task_id: str,
    revision: int,
    round_num: int,
    request_text: str,
    release: str,
    knowledge: list[dict],
    jobs: list[dict],
    model: str,
    allow_followup: bool,
    infer_fn: Callable | None = None,
) -> tuple[dict, str, list[str]]:
    already_run = sorted({j["scenario"] for j in jobs})
    readings = sanitize_readings_for_blind_review(jobs)
    prompt = build_blind_review_prompt(request_text, release, knowledge, readings, already_run, allow_followup)
    review, cid = invoke_agy_json(
        task_id=task_id,
        revision=revision,
        round_num=round_num,
        role="review",
        model=model,
        prompt=prompt,
        response_schema=REVIEW_SCHEMA,
        infer_fn=infer_fn,
    )
    followups = []
    if allow_followup:
        for sc in review["followup_scenarios"]:
            if sc in CASES and supports(sc, release) and sc not in already_run and sc not in followups:
                followups.append(sc)
    return review, cid, followups[:2]
