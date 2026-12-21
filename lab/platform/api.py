"""Browser API and static UI host for AI Device Lab."""

from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..ai.routes import ModelError, discover, discover_agy, route
from ..agent.adapters import physical_capabilities
from ..cases import CASES, group, supports
from ..settings import DEVICES, NODE_ID, PORT, ROOT, VAR, load, now, sha
from ..storage import bootstrap, db, one, rows
from . import billing, fleet, scheduler
from .access import COOKIE, access, account, bad, project, role, sign_in
from .coverage import build_report
from .export import render_html
from .android_preview import PIN as android_preview_pin, router as android_preview_router
from .harmony_preview import PIN as preview_pin, router as preview_router


@asynccontextmanager
async def life(app):
    bootstrap()
    th = None if os.getenv("LAB_SCHEDULER") == "external" else scheduler.start()
    yield
    scheduler.stop_event.set()
    if th:
        th.join(3)


app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(fleet.router)
app.include_router(preview_router)
app.include_router(android_preview_router)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    host = request.headers.get("host", "")
    allowed = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", os.getenv("LAB_HOSTNAME", "")}
    if not host or host not in allowed:
        return JSONResponse({"detail": "Host not allowed"}, status_code=403)
    if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD"):
        if request.headers.get("x-lab") != "1":
            return JSONResponse({"detail": "Missing X-Lab header"}, status_code=403)
        origin = request.headers.get("origin", "")
        if origin and origin not in ("http://" + host, "https://" + host):
            return JSONResponse({"detail": "Origin mismatch"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    with db() as c:
        return {
            "ok": True,
            "service": "platform",
            "version": "0.1.0",
            "schema": c.execute("SELECT max(version) FROM migrations").fetchone()[0],
        }


@app.post("/api/login")
def login(body: dict, res: Response):
    with db(True) as c:
        return sign_in(c, body, res)


@app.post("/api/logout")
def logout(req: Request, res: Response):
    with db(True) as c:
        c.execute("DELETE FROM sessions WHERE id=?", (sha(req.cookies.get(COOKIE, "").encode()),))
    res.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/home")
def home(u=Depends(account)):
    with db() as c:
        projects = rows(c, "SELECT * FROM projects ORDER BY created")
        selected = projects[0] if projects else None
        targets = rows(c, "SELECT * FROM targets WHERE project=? AND active=1 ORDER BY created", (selected["id"],)) if selected else []
        devices = rows(c, "SELECT * FROM devices ORDER BY id")
        leased_ids = {
            r["device"] for r in rows(c, "SELECT device FROM jobs WHERE status='leased'")
        }
        tasks = rows(
            c,
            """SELECT t.id,t.title,t.status,t.verdict,t.created,t.updated,t.target,a.name AS targetName
               FROM tasks t JOIN targets a ON a.id=t.target ORDER BY t.updated DESC LIMIT 50""",
        )
        kb = rows(c, "SELECT ref,title,category,confirmed,body FROM knowledge ORDER BY ref")
    enriched = []
    for d in devices:
        st = load(d["stats"], {})
        is_leased = d["id"] in leased_ids
        kind = st.get("kind", "simulated" if d["id"] in DEVICES else "physical")
        viewer = "read-only" if is_leased or st.get("busy") else ("manual" if st.get("controlMode") == "manual" else "idle")
        enriched.append(
            {
                **d,
                "kind": kind,
                "simulated": kind == "simulated",
                "online": now() - (d["last_seen"] or 0) < 10 and d["state"] not in ("offline", "removed"),
                "leased": is_leased,
                "viewerMode": viewer,
                "stats": st,
            }
        )
    simulated_devices = [d for d in enriched if d["simulated"]]
    physical_devices = [d for d in enriched if not d["simulated"]]
    return {
        "user": u,
        "project": selected,
        "targets": targets,
        "cases": CASES,
        "groups": {k: group(k) for k in CASES},
        "devices": simulated_devices,
        "simulatedDevices": simulated_devices,
        "physicalDevices": physical_devices,
        "hostAgentConfigured": bool(os.getenv("LAB_HOST_AGENT_URL", "").strip()),
        "physical": physical_capabilities(),
        "previewConfigured": preview_pin.is_file(),
        "androidPreviewConfigured": android_preview_pin.is_file(),
        "tasks": tasks,
        "knowledge": kb,
    }


@app.get("/api/models")
def models(refresh: bool = False, provider: str = "all", u=Depends(account)):
    if refresh:
        role(u)
    if provider == "agy":
        return discover_agy(refresh)
    return discover(refresh)


@app.post("/api/tasks")
def create_task(body: dict, u=Depends(account)):
    role(u)
    catalog_path = VAR / "ci" / "catalog.json"
    if not catalog_path.is_file():
        bad("Artifact catalog missing; run python -m tools.archive first", 503)
    catalog = load(catalog_path.read_text("utf-8"), {})
    target_id = str(body.get("target", "target-demo-v1"))
    ai_mode = str(body.get("aiMode", "direct"))
    model = str(body.get("model", "")).strip()
    max_rounds = int(body.get("maxRounds", 2))
    if ai_mode not in ("direct", "agy"):
        bad("aiMode must be 'direct' or 'agy'")
    if ai_mode == "agy":
        if not model:
            bad("Select an agy Gemini model")
        try:
            if route(model) != "Gemini":
                bad("Only Gemini models via agy CLI are supported in agy mode")
        except ModelError as exc:
            bad(str(exc))
    with db(True) as c:
        target = one(c, "SELECT * FROM targets WHERE id=?", (target_id,))
        if not target:
            bad("Target not found", 404)
        envelope = catalog.get(target["release"])
        if not envelope:
            bad("No signed demo archive found for this target", 503)
        scenarios = body.get("scenarios") or [k for k in CASES if supports(k, target["release"])]
        devices = body.get("devices") or ["android"]
        title = str(body.get("title") or f"Verify {target['name']}").strip()
        req_text = str(body.get("request") or title).strip()
        try:
            tid = scheduler.enqueue_task(
                c, target["project"], target_id, u["id"], title, req_text, scenarios, devices, envelope,
                ai_mode=ai_mode, model=model, max_rounds=max_rounds,
            )
        except ValueError as exc:
            bad(str(exc))
    return {"id": tid}


@app.get("/api/tasks/{tid}")
def task_detail(tid: str, u=Depends(account)):
    with db() as c:
        access(c, u, tid)
        report = build_report(c, tid)
        billing.annotate(c, tid, report)
        evts = rows(c, "SELECT created,type,title,detail,data FROM events WHERE task=? ORDER BY id DESC LIMIT 60", (tid,))
    return {**report, "events": evts}


@app.get("/api/tasks/{tid}/report.html")
def task_report_html(tid: str, u=Depends(account)):
    with db() as c:
        access(c, u, tid)
        report = build_report(c, tid)
    return HTMLResponse(render_html(report))


@app.get("/api/evidence/{did}/{name}")
def get_evidence(did: str, name: str, u=Depends(account)):
    with db() as c:
        row = one(
            c,
            "SELECT e.*, j.task FROM evidence e JOIN jobs j ON j.id=e.job WHERE e.delivery=? AND e.name=?",
            (did, name),
        )
        if not row:
            bad("Evidence not found", 404)
        access(c, u, row["task"])
    path = VAR / "evidence" / did / name
    if not path.is_file():
        bad("Evidence file missing", 404)
    return FileResponse(path, media_type=row["mime"])


DIST = ROOT / "web" / "dist"
if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/")
def index():
    idx = DIST / "index.html"
    if not idx.is_file():
        return HTMLResponse("<h1>AI Device Lab</h1><p>Run <code>npm run build</code> to build the web UI.</p>")
    return FileResponse(idx)
