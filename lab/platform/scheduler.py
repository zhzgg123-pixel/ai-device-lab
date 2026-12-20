"""Task scheduler supporting both direct deterministic runs and multi-round agy CLI runs."""

from __future__ import annotations

import threading

from ..ai.engine import DEFAULT_AGY_MODEL, plan_round_one, review_round
from ..cases import CASES, supports
from ..rules import snapshot
from ..settings import DEVICES, dump, load, now, uid
from ..storage import change, db, event, insert, one, rows
from . import fleet
from .coverage import build_report

stop_event = threading.Event()


def _validate_devices(c, devices: list[str], chosen_cases: list[str]) -> list[str]:
    registered = {
        r["id"]: load(r["stats"], {})
        for r in rows(c, "SELECT id, stats FROM devices WHERE state != 'removed'")
    }
    chosen_devices = []
    for d in devices:
        if d in DEVICES:
            chosen_devices.append(d)
        elif d in registered:
            if registered[d].get("kind") == "physical" and all(
                CASES[sc].get("scope") == "browser" for sc in chosen_cases
            ):
                raise ValueError(f"Cannot dispatch simulated browser scenarios onto physical device {d}")
            chosen_devices.append(d)
    return chosen_devices or ["android"]


def _insert_round_jobs(c, task_id: str, revision: int, round_num: int, origin: str, reason: str,
                       chosen_cases: list[str], chosen_devices: list[str], model_call: str | None = None):
    t = now()
    pid = uid("p")
    steps = [{"case": sc, "device": dev, "origin": origin} for sc in chosen_cases for dev in chosen_devices]
    insert(
        c, "plans", id=pid, task=task_id, revision=revision, round=round_num, created=t,
        origin=origin, reason=reason[:500], steps=dump(steps), model_call=model_call,
    )
    for idx, step in enumerate(steps):
        insert(
            c,
            "jobs",
            id=uid("j"),
            plan=pid,
            task=task_id,
            revision=revision,
            round=round_num,
            scenario=step["case"],
            device=step["device"],
            reason=reason[:200],
            created=t,
            status="queued",
            ordinal=idx,
            safe=1,
            rule=dump(snapshot(step["case"])),
        )
    return steps


def enqueue_task(
    c,
    project_id: str,
    target_id: str,
    owner: str,
    title: str,
    request_text: str,
    scenarios: list[str],
    devices: list[str],
    anchor: dict,
    mode: str = "quick",
    *,
    ai_mode: str = "direct",
    model: str = "",
    max_rounds: int = 2,
):
    target = one(c, "SELECT * FROM targets WHERE id=? AND project=? AND active=1", (target_id, project_id))
    if not target:
        raise ValueError("Target not found")
    if ai_mode not in ("direct", "agy"):
        raise ValueError("ai_mode must be 'direct' or 'agy'")
    chosen_cases = [k for k in scenarios if k in CASES and supports(k, target["release"])]
    if not chosen_cases:
        chosen_cases = [k for k in CASES if supports(k, target["release"])]
    chosen_devices = _validate_devices(c, devices, chosen_cases)

    tid = uid("t")
    t = now()
    chosen_model = (model or DEFAULT_AGY_MODEL) if ai_mode == "agy" else ""
    rounds_cap = 2 if int(max_rounds) >= 2 else 1
    options = {
        "scenarios": chosen_cases,
        "devices": chosen_devices,
        "aiMode": ai_mode,
        "model": chosen_model,
        "maxRounds": rounds_cap,
        "gaps": [],
    }
    models_cfg = {"plan": chosen_model, "review": chosen_model} if ai_mode == "agy" else {}
    initial_phase = "planning" if ai_mode == "agy" else "executing"
    insert(
        c,
        "tasks",
        id=tid,
        project=project_id,
        target=target_id,
        owner=owner,
        title=title[:120],
        request=request_text[:4000],
        mode=mode,
        options=dump(options),
        models=dump(models_cfg),
        status="running",
        phase=initial_phase,
        reason="",
        verdict="NOT_RUN",
        revision=1,
        round=0 if ai_mode == "agy" else 1,
        created=t,
        updated=t,
        started=t,
        deadline=t + 1800,
        anchor=dump(anchor),
    )
    if ai_mode == "direct":
        steps = _insert_round_jobs(c, tid, 1, 1, "planner", "Initial execution plan", chosen_cases, chosen_devices)
        event(c, tid, "created", "Task queued", f"{len(steps)} job(s) across {', '.join(chosen_devices)}")
    else:
        event(c, tid, "created", "AI task queued", f"Planning via agy CLI ({chosen_model})")
    return tid


def _run_planning(task: dict, infer_fn=None):
    tid = task["id"]
    opts = load(task["options"], {})
    model = opts.get("model") or DEFAULT_AGY_MODEL
    with db() as c:
        target = one(c, "SELECT * FROM targets WHERE id=?", (task["target"],))
        knowledge = rows(c, "SELECT ref,title,category,confirmed,body FROM knowledge WHERE project=?", (task["project"],))
    try:
        plan, cid, chosen_cases, chosen_devices = plan_round_one(
            task_id=tid,
            revision=task["revision"],
            request_text=task["request"],
            release=target["release"],
            requested_devices=opts.get("devices") or ["android"],
            knowledge=knowledge,
            model=model,
            infer_fn=infer_fn,
        )
    except Exception as exc:
        with db(True) as c:
            change(c, "tasks", tid, status="done", phase="failed", verdict="BLOCKED", reason=str(exc)[:300], updated=now())
            event(c, tid, "blocked", "agy planning failed", str(exc)[:220], verdict="BLOCKED")
        return

    with db(True) as c:
        cur = one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
        if not cur or cur["status"] != "running" or cur["phase"] != "planning-active":
            return
        updated_opts = {**opts, "devices": chosen_devices, "gaps": list(plan.get("gaps", []))}
        _insert_round_jobs(c, tid, task["revision"], 1, "planner", plan.get("reasoning", "agy plan"),
                           chosen_cases, chosen_devices, model_call=cid)
        change(
            c, "tasks", tid, phase="executing", round=1, options=dump(updated_opts),
            title=(plan.get("title") or task["title"])[:120], updated=now(),
        )
        event(c, tid, "planned", f"Planned {len(chosen_cases)} scenario(s)", f"via agy ({model}): {', '.join(chosen_cases)}")


def _finalize_task(c, task: dict):
    report = build_report(c, task["id"])
    verdict = report["verdict"]
    t = now()
    ver = (c.execute("SELECT COALESCE(MAX(version),0) FROM reports WHERE task=?", (task["id"],)).fetchone()[0]) + 1
    insert(c, "reports", id=uid("r"), task=task["id"], version=ver, created=t, verdict=verdict, body=dump(report))
    change(c, "tasks", task["id"], status="done", phase="complete", verdict=verdict, updated=t)
    event(c, task["id"], "complete", f"Report v{ver} ready", f"Overall verdict: {verdict}", verdict=verdict)


def _run_review(task: dict, infer_fn=None):
    tid = task["id"]
    opts = load(task["options"], {})
    model = opts.get("model") or DEFAULT_AGY_MODEL
    max_rounds = int(opts.get("maxRounds", 2))
    with db() as c:
        target = one(c, "SELECT * FROM targets WHERE id=?", (task["target"],))
        knowledge = rows(c, "SELECT ref,title,category,confirmed,body FROM knowledge WHERE project=?", (task["project"],))
        jobs = rows(c, "SELECT * FROM jobs WHERE task=? AND revision=? ORDER BY round, ordinal", (tid, task["revision"]))
    allow_followup = task["round"] < max_rounds
    try:
        review, cid, followups = review_round(
            task_id=tid,
            revision=task["revision"],
            round_num=task["round"],
            request_text=task["request"],
            release=target["release"],
            knowledge=knowledge,
            jobs=jobs,
            model=model,
            allow_followup=allow_followup,
            infer_fn=infer_fn,
        )
    except Exception as exc:
        with db(True) as c:
            cur = one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
            if not cur or cur["status"] != "running":
                return
            event(c, tid, "blocked", "agy blind review failed", str(exc)[:220], verdict="INCONCLUSIVE")
            change(c, tid, phase="completing", reason=f"Review failed: {str(exc)[:200]}", updated=now())
            _finalize_task(c, cur)
        return

    with db(True) as c:
        cur = one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
        if not cur or cur["status"] != "running" or cur["phase"] != "reviewing":
            return
        insert(
            c,
            "reviews",
            id=uid("v"),
            task=tid,
            revision=task["revision"],
            round=task["round"],
            created=now(),
            model_call=cid,
            observations=dump({"verdictOpinion": review["verdict_opinion"], "summary": review["summary"]}),
            additions=dump([{"case": sc, "device": d, "origin": "model"} for sc in followups for d in (opts.get("devices") or ["android"])]),
            reason=review["followup_reason"][:500],
        )
        merged_gaps = list(dict.fromkeys(list(opts.get("gaps", [])) + list(review.get("gaps", []))))
        updated_opts = {**opts, "gaps": merged_gaps}
        if followups and task["round"] < max_rounds:
            next_round = task["round"] + 1
            chosen_devices = opts.get("devices") or ["android"]
            _insert_round_jobs(c, tid, task["revision"], next_round, "review",
                               review["followup_reason"] or "Independent review follow-up",
                               followups, chosen_devices, model_call=cid)
            change(c, "tasks", tid, phase="executing", round=next_round, options=dump(updated_opts), updated=now())
            event(c, tid, "review", f"Blind review queued Round {next_round}", ", ".join(followups))
        else:
            change(c, "tasks", tid, options=dump(updated_opts), updated=now())
            event(c, tid, "review", "Blind review completed", review["summary"][:220])
            _finalize_task(c, cur)


def tick(infer_fn=None):
    plan_queue = []
    review_queue = []
    with db(True) as c:
        fleet.reap(c)
        running = rows(c, "SELECT * FROM tasks WHERE status='running'")
        for task in running:
            opts = load(task["options"], {})
            ai_mode = opts.get("aiMode", "direct")
            if task["phase"] == "planning" and ai_mode == "agy":
                change(c, "tasks", task["id"], phase="planning-active", updated=now())
                plan_queue.append(task)
                continue
            if task["phase"] != "executing":
                continue
            pending = c.execute(
                "SELECT count(*) FROM jobs WHERE task=? AND revision=? AND status!='done'",
                (task["id"], task["revision"]),
            ).fetchone()[0]
            if pending > 0:
                continue
            if ai_mode == "agy":
                reviewed = c.execute(
                    "SELECT count(*) FROM reviews WHERE task=? AND revision=? AND round=?",
                    (task["id"], task["revision"], task["round"]),
                ).fetchone()[0]
                if reviewed == 0:
                    change(c, "tasks", task["id"], phase="reviewing", updated=now())
                    review_queue.append(task)
                    continue
            _finalize_task(c, task)

    for task in plan_queue:
        _run_planning(task, infer_fn=infer_fn)
    for task in review_queue:
        _run_review(task, infer_fn=infer_fn)


def recover():
    with db(True) as c:
        fleet.reap(c)


def loop():
    while not stop_event.is_set():
        try:
            tick()
        except Exception:
            pass
        stop_event.wait(1.2)


def start():
    stop_event.clear()
    th = threading.Thread(target=loop, daemon=True)
    th.start()
    return th
