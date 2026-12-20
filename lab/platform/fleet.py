"""Node protocol: dynamic device pool, archive pin, exclusive lease, verified upload, durable ack."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from starlette.requests import ClientDisconnect

from ..cases import CASES
from ..rules import current, describe
from ..settings import DEVICES, NODE_ID, atomic, dump, load, now, require, sha, uid
from ..storage import change, db, event, insert, one, rows
from .proof import FILES, MIMES, evidence_path, get_readback, verify_evidence

router = APIRouter(prefix="/node/v1")
TTL = 16
PHYSICAL_ID_RE = re.compile(r"^(android|harmony|ios)-[a-f0-9]{4,32}$")


def classify_device(device_id: str, item: dict) -> tuple[str, str, bool] | None:
    """Return (family, label, simulated) or None if invalid / trying to spoof simulated vs physical."""
    if device_id in DEVICES:
        if item.get("simulated") is False or item.get("kind") == "physical":
            return None
        return device_id, DEVICES[device_id][0], True
    m = PHYSICAL_ID_RE.fullmatch(device_id)
    if not m:
        return None
    family = m[1]
    if item.get("family") not in (None, family):
        return None
    if item.get("simulated") is True or item.get("kind") != "physical":
        return None
    label = str(item.get("label") or f"{DEVICES[family][0]} ({device_id})")[:80]
    return family, label, False


def identify(request: Request):
    node = request.headers.get("x-node-id", "")
    if node != NODE_ID:
        raise HTTPException(401, "Node is not registered")
    require(request, "node-" + node)
    return node


def get_job(c, jobid, did, node, *, allow_done=False):
    job = one(c, "SELECT * FROM jobs WHERE id=? AND lease=? AND node=?", (jobid, did, node))
    if not job or (job["status"] != "leased" and not (allow_done and job["status"] == "done")):
        raise HTTPException(409, "Lease is no longer valid")
    if job["status"] == "leased" and job["expires"] < now():
        raise HTTPException(409, "Lease expired")
    return job


@router.post("/heartbeat")
def heartbeat(request: Request, body: dict):
    node = identify(request)
    boot = body["boot"]
    t = now()
    accepted = []
    with db(True) as c:
        prev = one(c, "SELECT * FROM nodes WHERE id=?", (node,))
        if prev and prev["boot"] != boot and prev["last_seen"] > t - 5:
            raise HTTPException(409, "Waiting for previous node process to exit")
        state = "ready" if body["accepting"] else "disk"
        c.execute(
            """INSERT INTO nodes(id,name,last_seen,state,stats,boot) VALUES(?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen,state=excluded.state,stats=excluded.stats,boot=excluded.boot""",
            (node, body["name"], t, state, dump(body["stats"]), boot),
        )
        c.execute("UPDATE devices SET state='removed' WHERE node=?", (node,))
        for device, item in body.get("devices", {}).items():
            if not isinstance(item, dict):
                continue
            classified = classify_device(str(device), item)
            if not classified:
                continue
            family, label, simulated = classified
            control_mode = str(item.get("controlMode", "idle"))
            dstate = (
                "offline"
                if not item.get("online")
                else "busy"
                if item.get("busy") or control_mode == "manual"
                else "diagnostic"
                if item.get("diagnostic", "off") != "off"
                else "ready"
            )
            normalized = {
                **item,
                "family": family,
                "kind": "simulated" if simulated else "physical",
                "simulated": simulated,
                "controlMode": control_mode,
                "viewerMode": "read-only" if item.get("busy") else ("manual" if control_mode == "manual" else "idle"),
            }
            c.execute(
                """INSERT INTO devices(id,node,family,label,state,last_seen,stats) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET family=excluded.family,label=excluded.label,
                state=excluded.state,last_seen=excluded.last_seen,stats=excluded.stats""",
                (device, node, family, label, dstate, t, dump(normalized)),
            )
            accepted.append(device)
        keep = []
        for did in list(body.get("held", []))[:16]:
            job = one(
                c,
                "SELECT j.*,t.status AS parent_status FROM jobs j JOIN tasks t ON t.id=j.task WHERE j.lease=? AND j.node=? AND j.status='leased'",
                (did, node),
            )
            if job and job["expires"] >= t and job["parent_status"] in ("running", "paused"):
                change(c, "jobs", job["id"], expires=t + TTL)
                keep.append(did)
    return {"keep": keep, "next": 2, "time": t, "accepted": accepted}


@router.post("/claim")
def claim(request: Request, body: dict):
    node = identify(request)
    device = str(body["device"])
    t = now()
    with db(True) as c:
        provider = one(c, "SELECT * FROM nodes WHERE id=?", (node,))
        if not provider or provider["last_seen"] < t - 9 or provider["boot"] != body["boot"]:
            raise HTTPException(409, "Node must re-register")
        if provider["state"] != "ready":
            return {}
        dev_row = None
        if device != "inspector":
            dev_row = one(
                c,
                "SELECT * FROM devices WHERE id=? AND state='ready' AND node=? AND last_seen>?",
                (device, node, t - 9),
            )
            if not dev_row:
                return {}
            dev_stats = load(dev_row["stats"], {})
            if dev_stats.get("controlMode") == "manual":
                return {}
        if one(c, "SELECT id FROM jobs WHERE device=? AND status='leased'", (device,)):
            return {}
        job = one(
            c,
            """SELECT j.*,t.anchor FROM jobs j JOIN tasks t ON t.id=j.task
            WHERE t.status='running' AND j.status='queued' AND j.device=? AND t.revision=j.revision
              AND t.round=j.round AND t.deadline>? ORDER BY j.created,j.ordinal LIMIT 1""",
            (device, t),
        )
        if not job:
            return {}
        if dev_row is not None:
            dev_stats = load(dev_row["stats"], {})
            # Never dispatch a simulated Chromium viewport scenario onto a physical device slot.
            if dev_stats.get("kind") == "physical" and CASES.get(job["scenario"], {}).get("scope") == "browser":
                msg = "Refused to run a simulated browser scenario on a physical device"
                change(c, "jobs", job["id"], status="done", finished=t, verdict="BLOCKED", summary=msg)
                event(c, job["task"], "result", "Incompatible target", msg, job=job["id"], device=device, verdict="BLOCKED")
                return {}
        spec = load(job.get("rule"))
        if not current(job["scenario"], spec):
            msg = "Rule snapshot changed before execution; job skipped."
            change(c, "jobs", job["id"], status="done", finished=t, verdict="BLOCKED", summary=msg)
            event(c, job["task"], "result", "Rule changed", msg, job=job["id"], device=device, verdict="BLOCKED")
            return {}
        did = uid("d")
        attempt = job["attempt"] + 1
        change(
            c, "jobs", job["id"], status="leased", lease=did, node=node, attempt=attempt, expires=t + TTL, started=t
        )
        insert(c, "deliveries", id=did, job=job["id"], node=node, started=t, attempt=attempt)
        title = CASES[job["scenario"]]["title"]
        label = dev_row["label"] if dev_row else "Archive inspector"
        event(c, job["task"], "claimed", f"{label} claimed", title, job=job["id"], delivery=did, device=device)
        return {
            "id": job["id"],
            "delivery": did,
            "task": job["task"],
            "scenario": job["scenario"],
            "artifact": load(job["anchor"]),
            "device": device,
            "ruleHash": spec["fingerprint"],
            "safe": bool(job["safe"]),
            "expires": t + TTL,
        }


@router.post("/jobs/{jobid}/{did}/progress")
def progress(request: Request, jobid: str, did: str, body: dict):
    node = identify(request)
    with db(True) as c:
        job = get_job(c, jobid, did, node)
        event(
            c, job["task"], "execution", str(body["title"])[:90], str(body.get("detail", ""))[:230],
            job=jobid, delivery=did, device=job["device"],
        )
    return {"ok": True}


@router.put("/jobs/{jobid}/{did}/files/{name}")
async def upload(request: Request, jobid: str, did: str, name: str):
    node = identify(request)
    if name not in FILES:
        raise HTTPException(422, "Evidence filename not allowlisted")
    if not 0 < int(request.headers.get("content-length", "0")) <= 32 * 1024 * 1024:
        raise HTTPException(413)
    try:
        data = await request.body()
    except ClientDisconnect:
        raise HTTPException(400, "Connection dropped before upload completed") from None
    if len(data) != int(request.headers["content-length"]):
        raise HTTPException(422, "Content length mismatch")
    digest = sha(data)
    if digest != request.headers.get("x-digest"):
        raise HTTPException(422, "Digest mismatch")
    with db(True) as c:
        get_job(c, jobid, did, node)
        prior = one(c, "SELECT * FROM evidence WHERE delivery=? AND name=?", (did, name))
        if prior and prior["digest"] != digest:
            raise HTTPException(409, "Refusing to overwrite existing evidence")
        path = evidence_path(did, name)
        if not prior:
            atomic(path, data)
            insert(
                c, "evidence", id=uid("f"), job=jobid, delivery=did, name=name,
                digest=digest, size=len(data), mime=MIMES[path.suffix], created=now(),
            )
        if not path.exists() or (prior and sha(path.read_bytes()) != digest):
            raise HTTPException(409, "Stored evidence corrupted")
    return {"digest": digest, "bytes": len(data), "duplicate": bool(prior)}


@router.get("/jobs/{jobid}/{did}/receipt")
def receipt(request: Request, jobid: str, did: str):
    node = identify(request)
    with db() as c:
        get_job(c, jobid, did, node, allow_done=True)
        old = one(c, "SELECT receipt FROM deliveries WHERE id=? AND job=?", (did, jobid))
        if not old or not old["receipt"]:
            return {}
        rec = load(old["receipt"])
        for name, digest in rec["files"].items():
            path = evidence_path(did, name)
            if not path.is_file() or sha(path.read_bytes()) != digest:
                raise HTTPException(409, "Central evidence mutated; keep node copy")
        return rec


@router.post("/jobs/{jobid}/{did}/complete")
def finish(request: Request, jobid: str, did: str, body: dict):
    node = identify(request)
    with db() as c:
        job = get_job(c, jobid, did, node, allow_done=True)
        old = one(c, "SELECT * FROM deliveries WHERE id=?", (did,))
        if old["receipt"]:
            return load(old["receipt"])
        task = one(c, "SELECT * FROM tasks WHERE id=?", (job["task"],))
        files = {r["name"]: r for r in rows(c, "SELECT * FROM evidence WHERE delivery=?", (did,))}
        ack = {k: v["digest"] for k, v in files.items()}
        if ack != body.get("files"):
            raise HTTPException(409, "Evidence manifest mismatch")
    if not current(job["scenario"], load(job.get("rule"))):
        state, detail, observed, validation = "INCONCLUSIVE", "Rule changed mid-run", {}, {"errors": ["rule"]}
    elif body.get("problem"):
        state = "BLOCKED" if body.get("category") != "uncertain" else "INCONCLUSIVE"
        detail, observed, validation = str(body["problem"])[:180], {}, {"errors": [str(body["problem"])[:180]]}
    else:
        rb = get_readback(did) if CASES[job["scenario"]]["scope"] == "browser" else None
        state, detail, observed, validation = verify_evidence(job, did, files, load(task["anchor"]), rb)
    rec = {
        "delivery": did,
        "files": ack,
        "checksum": sha(dump({"delivery": did, "files": ack}).encode()),
        "state": state,
    }
    with db(True) as c:
        get_job(c, jobid, did, node, allow_done=True)
        old = one(c, "SELECT * FROM deliveries WHERE id=?", (did,))
        if old["receipt"]:
            return load(old["receipt"])
        change(c, "deliveries", did, finished=now(), result=state, receipt=dump(rec))
        change(
            c, "jobs", jobid, status="done", finished=now(), verdict=state,
            summary=detail, observed=dump(observed), validation=dump(validation),
        )
        event(c, job["task"], "result", f"{state} · {describe(job)['title']}", detail,
              job=jobid, delivery=did, files=len(ack), device=job["device"], verdict=state)
    return rec


def reap(c):
    t = now()
    for j in rows(c, "SELECT * FROM jobs WHERE status='leased' AND expires<?", (t,)):
        change(c, "deliveries", j["lease"], finished=t, result="expired")
        if j["safe"] and j["attempt"] < 3:
            change(c, "jobs", j["id"], status="queued", lease=None, node=None, expires=None, created=t)
            event(c, j["task"], "recovery", "Lease expired; re-queued safe read-only job", job=j["id"])
        else:
            msg = "Unknown outcome; refusing automatic replay" if not j["safe"] else "Device disconnected repeatedly"
            change(c, "jobs", j["id"], status="done", finished=t, verdict="INCONCLUSIVE", summary=msg)
            event(c, j["task"], "blocked", "Stopped auto-retry", msg, job=j["id"])
    for j in rows(
        c,
        """SELECT j.* FROM jobs j JOIN tasks t ON j.task=t.id
           WHERE j.status='queued' AND t.status='running' AND j.created<?""",
        (t - 20,),
    ):
        node = one(c, "SELECT * FROM nodes WHERE id=?", (NODE_ID,))
        device = one(c, "SELECT * FROM devices WHERE id=?", (j["device"],))
        reason = ""
        if not node or node["last_seen"] < t - 10:
            reason = "Execution node offline"
        elif node["state"] == "disk":
            reason = "Execution node low on disk"
        elif j["device"] != "inspector":
            if not device or device["state"] == "removed":
                reason = "Device removed"
            elif device["state"] == "offline":
                reason = "Device offline"
            elif device["state"] == "diagnostic":
                reason = "Device diagnostic state not restored"
        if reason:
            change(c, "jobs", j["id"], status="done", finished=t, verdict="BLOCKED", summary=reason)
            event(c, j["task"], "blocked", reason, job=j["id"])
