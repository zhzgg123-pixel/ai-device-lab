"""Standalone HTML report exporter."""

from __future__ import annotations

import html
import json


def render_html(report: dict) -> str:
    title = html.escape(report.get("task", {}).get("title", "AI Device Lab Report"))
    verdict = html.escape(report.get("verdict", "NOT_RUN"))
    note = html.escape(report.get("scopeNote", ""))
    ai_mode = html.escape(report.get("aiMode", "direct"))
    model = html.escape(report.get("model", "") or "none")
    counts = report.get("counts", {})
    rows_html = []
    for item in report.get("jobs", []):
        rows_html.append(
            "<tr>"
            f"<td>R{item.get('round', 1)}</td>"
            f"<td>{html.escape(item['scenario'])}</td>"
            f"<td>{html.escape(item['device'])}</td>"
            f"<td><b>{html.escape(item['verdict'])}</b></td>"
            f"<td>{html.escape(item.get('summary', ''))}</td>"
            "</tr>"
        )
    calls_html = []
    for cl in report.get("calls", []):
        rec = cl.get("receipt") or {}
        calls_html.append(
            "<tr>"
            f"<td>R{cl.get('round', 1)}</td>"
            f"<td>{html.escape(str(cl.get('role', '')))}</td>"
            f"<td>{html.escape(str(cl.get('model', '')))}</td>"
            f"<td>{html.escape(str(rec.get('actual', '-')))}</td>"
            f"<td>{html.escape(str(cl.get('state', '')))}</td>"
            f"<td>{html.escape(str(rec.get('elapsed_ms', '-')))} ms</td>"
            "</tr>"
        )
    reviews_html = "".join(
        f"<li><b>R{rv.get('round', 1)} ({html.escape(str((rv.get('observations') or {}).get('verdictOpinion', '-')))}):</b> "
        f"{html.escape(str((rv.get('observations') or {}).get('summary', '')))}</li>"
        for rv in report.get("reviews", [])
    )
    gaps_html = "".join(f"<li>{html.escape(str(g))}</li>" for g in report.get("gaps", []))
    data_json = html.escape(json.dumps(report, ensure_ascii=False, indent=2))
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        f"<title>{title}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:960px;margin:28px auto;padding:0 16px;color:#111}"
        "table{width:100%;border-collapse:collapse;margin:16px 0}th,td{border:1px solid #ddd;padding:8px;text-align:left}"
        ".note{background:#f8fafc;border:1px solid #e2e8f0;padding:10px 12px;border-radius:8px;font-size:14px}</style>"
        f"</head><body><h1>{title} — {verdict}</h1>"
        f"<p class='note'>{note}<br/>Engine: <b>{ai_mode}</b> · Model: <b>{model}</b></p>"
        f"<p>Total: {counts.get('total',0)} · PASS: {counts.get('pass',0)} · FAIL: {counts.get('fail',0)} · "
        f"BLOCKED: {counts.get('blocked',0)} · INCONCLUSIVE: {counts.get('inconclusive',0)}</p>"
        "<h2>Execution Jobs</h2>"
        "<table><thead><tr><th>Round</th><th>Scenario</th><th>Device Slot</th><th>Verdict</th><th>Summary</th></tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody></table>"
        + (f"<h2>Independent Blind Reviews</h2><ul>{reviews_html}</ul>" if reviews_html else "")
        + (
            "<h2>Model Calls &amp; Receipts</h2>"
            "<table><thead><tr><th>Round</th><th>Role</th><th>Requested</th><th>Actual</th><th>State</th><th>Elapsed</th></tr></thead>"
            f"<tbody>{''.join(calls_html)}</tbody></table>"
            if calls_html
            else ""
        )
        + (f"<h2>Remaining Gaps</h2><ul>{gaps_html}</ul>" if gaps_html else "")
        + f"<details><summary>Raw JSON</summary><pre>{data_json}</pre></details></body></html>"
    )
