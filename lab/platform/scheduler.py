"""Task scheduler: dispatches queued jobs to pull nodes and finalizes versioned reports."""

from __future__ import annotations

import threading
import time

from ..cases import CASES, supports
from ..rules import snapshot
from ..settings import DEVICES, dump, load, now, uid
from ..storage import change, db, event, insert, one, rows
from . import fleet
from .coverage import build_report

stop_event = threading.Event()


def enqueue_task(c, project_id: str, target_id: str, owner: str, title: str, request_text: str,
                 scenarios: list[str], devices: list[str], anchor: dict, mode: str = "quick"):
    target = one(c, "SELECT * FROM targets WHERE id=? AND project=? AND active=1", (target_id, project_id))
    if not target:
        raise ValueError("Target not found")
    chosen_cases = [k for k in scenarios if k in CASES and supports(k, target["release"])]
    if not chosen_cases:
        chosen_cases = [k for k in CASES if supports(k, target["release"])]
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
    if not chosen_devices:
        chosen_devices = ["android"]

    tid = uid("t")
    pid = uid("p")
    t = now()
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
        options=dump({"scenarios": chosen_cases, "devices": chosen_devices}),
        models=dump({}),
        status="running",
        phase="executing",
        reason="",
        verdict="NOT_RUN",
        revision=1,
        round=1,
        created=t,
        updated=t,
        started=t,
        deadline=t + 1800,
        anchor=dump(anchor),
    )
    steps = [{"case": sc, "device": dev, "origin": "planner"} for sc in chosen_cases for dev in chosen_devices]
    insert(
        c, "plans", id=pid, task=tid, revision=1, round=1, created=t, origin="planner",
        reason="Initial execution plan", steps=dump(steps),
    )
    for idx, step in enumerate(steps):
        insert(
            c,
            "jobs",
            id=uid("j"),
            plan=pid,
            task=tid,
            revision=1,
            round=1,
            scenario=step["case"],
            device=step["device"],
            reason="Initial plan",
            created=t,
            status="queued",
            ordinal=idx,
            safe=1,
            rule=dump(snapshot(step["case"])),
        )
    event(c, tid, "created", "Task queued", f"{len(steps)} job(s) across {', '.join(chosen_devices)}")
    return tid


def tick():
    with db(True) as c:
        fleet.reap(c)
        running = rows(c, "SELECT * FROM tasks WHERE status='running'")
        for task in running:
            pending = c.execute(
                "SELECT count(*) FROM jobs WHERE task=? AND revision=? AND status!='done'",
                (task["id"], task["revision"]),
            ).fetchone()[0]
            if pending > 0:
                continue
            report = build_report(c, task["id"])
            verdict = report["verdict"]
            t = now()
            ver = (c.execute("SELECT COALESCE(MAX(version),0) FROM reports WHERE task=?", (task["id"],)).fetchone()[0]) + 1
            insert(c, "reports", id=uid("r"), task=task["id"], version=ver, created=t, verdict=verdict, body=dump(report))
            change(c, "tasks", task["id"], status="done", phase="complete", verdict=verdict, updated=t)
            event(c, task["id"], "complete", f"Report v{ver} ready", f"Overall verdict: {verdict}", verdict=verdict)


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
