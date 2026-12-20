"""Coverage rollup and standalone HTML/JSON report payload."""

from __future__ import annotations

from ..settings import load
from ..storage import one, rows


def summarize_verdict(verdicts: list[str]) -> str:
    if not verdicts:
        return "NOT_RUN"
    if "FAIL" in verdicts:
        return "FAIL"
    if "INCONCLUSIVE" in verdicts:
        return "INCONCLUSIVE"
    if "BLOCKED" in verdicts:
        return "BLOCKED"
    if all(v == "PASS" for v in verdicts):
        return "PASS"
    return "PARTIAL"


def build_report(conn, task_id: str) -> dict:
    task = one(conn, "SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task:
        return {}
    jobs = rows(
        conn, "SELECT * FROM jobs WHERE task=? AND revision=? ORDER BY round, ordinal", (task_id, task["revision"])
    )
    calls = rows(conn, "SELECT * FROM calls WHERE task=? ORDER BY started", (task_id,))
    verdicts = [j["verdict"] for j in jobs if j["status"] == "done"]
    overall = summarize_verdict(verdicts)
    items = []
    for j in jobs:
        ev = rows(conn, "SELECT name,digest,size,mime FROM evidence WHERE delivery=?", (j["lease"],)) if j["lease"] else []
        items.append(
            {
                "id": j["id"],
                "round": j["round"],
                "scenario": j["scenario"],
                "device": j["device"],
                "status": j["status"],
                "verdict": j["verdict"],
                "summary": j["summary"],
                "observed": load(j["observed"], {}),
                "validation": load(j["validation"], {}),
                "simulated": True,
                "evidence": ev,
            }
        )
    gaps = [j["scenario"] for j in jobs if j["verdict"] in ("BLOCKED", "INCONCLUSIVE", "NOT_RUN")]
    return {
        "task": {"id": task["id"], "title": task["title"], "request": task["request"], "status": task["status"]},
        "verdict": overall,
        "scopeNote": "Built-in demo runs in isolated Chromium mobile viewports (simulated, not physical hardware).",
        "counts": {
            "total": len(jobs),
            "pass": verdicts.count("PASS"),
            "fail": verdicts.count("FAIL"),
            "blocked": verdicts.count("BLOCKED"),
            "inconclusive": verdicts.count("INCONCLUSIVE"),
        },
        "gaps": sorted(set(gaps)),
        "jobs": items,
        "calls": calls,
    }
