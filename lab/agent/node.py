"""Portable pull node: heartbeat, exclusive lease, verified download, execution, durable receipt."""

from __future__ import annotations

import base64
import concurrent.futures
import os
import shutil
import threading
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from ..bundles import NotReady, Reject, apk_identity, download, verify
from ..cases import CASES
from ..rules import snapshot
from ..settings import DEVICES, NODE_ID, VAR, atomic, auth, dump, fault, filehash, load, now, sha, uid, url
from .adapters import PHYSICAL, RemoteAgentDriver, physical_capabilities

BOOT = uid("b")
ROOT = VAR / "node"
CACHED = ROOT / "cache"
OUT = ROOT / "pending"
MIN_FREE = int(os.environ.get("LAB_MIN_FREE_MB", "768")) * 1024 * 1024
CAP = int(os.environ.get("LAB_CACHE_MB", "96")) * 1024 * 1024
STOP = threading.Event()
locks = {}
state_lock = threading.RLock()
held = {}
seen = {}
last = 0
status = {
    "service": "node",
    "ok": True,
    "registered": False,
    "boot": BOOT,
    "physical": physical_capabilities(),
}

stats = {
    "downloads": 0,
    "resumes": 0,
    "replays": 0,
    "fileRetries": 0,
    "confirmed": 0,
    "resumedReceipts": 0,
}


class Lost(Exception):
    pass


def configured(device):
    name = os.getenv("LAB_ADAPTER_" + device.upper(), "browser")
    if name not in ("browser", "physical"):
        raise RuntimeError(f"Unknown device adapter mode: {name}")
    return PHYSICAL[device] if name == "physical" else None


def request(method, path, timeout=10, **kwargs):
    headers = {**auth("node-" + NODE_ID), "X-Node-ID": NODE_ID, **kwargs.pop("headers", {})}
    if fault("node-link"):
        raise httpx.ConnectError("offline")
    r = httpx.request(
        method, url("platform") + "/node/v1" + path, headers=headers, timeout=timeout, trust_env=False, **kwargs
    )
    if r.status_code == 409:
        raise Lost()
    r.raise_for_status()
    return r.json()


def probe(device):
    if configured(device):
        return configured(device).probe()
    try:
        r = httpx.get(url(device) + "/v1/device", headers=auth(device), timeout=1.6, trust_env=False)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        return {"online": False, "present": True, "label": DEVICES[device][0], "simulated": True}


def resource():
    free = shutil.disk_usage(VAR).free
    return {
        "free": free,
        "minFree": MIN_FREE,
        "cacheLimit": CAP,
        "cache": sum(f.stat().st_size for f in CACHED.glob("*") if f.is_file()),
        "accepting": free > MIN_FREE and not fault("disk"),
        "active": len(held),
        **stats,
    }


def gc():
    with state_lock:
        pins = {job["artifact"]["artifact"]["digest"] for job in held.values()}
        files = sorted(
            (p for p in CACHED.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True
        )
        size = 0
        for p in files:
            size += p.stat().st_size
            if p.stem in pins:
                continue
            if size > CAP or p.stat().st_mtime < time.time() - 3600 * 6:
                size -= p.stat().st_size
                p.unlink(missing_ok=True)


def probe_physical_pool() -> dict[str, dict]:
    agent_url = os.getenv("LAB_HOST_AGENT_URL", "").strip()
    if not agent_url:
        return {}
    driver = RemoteAgentDriver(agent_url, token=os.getenv("LAB_HOST_AGENT_TOKEN", ""))
    return driver.probe_map()


def heartbeat():
    global last
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        while not STOP.is_set():
            try:
                gc()
                devices = {
                    k: v for k, v in zip(DEVICES, pool.map(probe, DEVICES)) if v.get("present", True)
                }
                devices.update(probe_physical_pool())
                data = resource()
                with state_lock:
                    current = list(held)
                msg = {
                    "boot": BOOT,
                    "name": os.getenv("LAB_NODE_LABEL", "Local Simulated Node"),
                    "devices": devices,
                    "held": current,
                    "accepting": data["accepting"],
                    "stats": data,
                }
                result = request("POST", "/heartbeat", json=msg, timeout=4)
                with state_lock:
                    for did in current:
                        if did in held:
                            if did in result["keep"]:
                                held[did]["expires"] = now() + 14
                            else:
                                held[did]["revoked"] = True
                    seen.clear()
                    seen.update(devices)
                    last = now()
                    status.update(registered=True, devices=devices, resources=data, lastSeen=last)
            except Exception as exc:
                status.update(registered=False, reason=type(exc).__name__)
            STOP.wait(1.6)


def check(job):
    if STOP.is_set() or job.get("revoked") or now() > job["expires"]:
        raise Lost()


def api(job):
    return "/jobs/" + job["id"] + "/" + job["delivery"]


def tell(job, title, detail=""):
    try:
        request("POST", api(job) + "/progress", json={"title": title, "detail": detail}, timeout=3)
    except httpx.HTTPError:
        pass


def cache(job, log):
    device = job["device"]
    m = verify(
        job["artifact"],
        platform="android" if device == "inspector" else "web",
        env="staging" if device == "inspector" else "isolated",
    )
    with state_lock:
        lock = locks.setdefault(m["digest"], threading.Lock())

    def event(kind, data):
        log.append({"event": kind, **data, "at": now()})
        if kind == "download":
            stats["downloads"] += 1
            if data["offset"]:
                stats["resumes"] += 1

    with lock:
        if shutil.disk_usage(VAR).free < MIN_FREE + m["size"]:
            raise NotReady("Insufficient disk space to download artifact")
        return download(
            job["artifact"],
            CACHED,
            pin=m["digest"],
            platform=m["platform"],
            env=m["environment"],
            on_event=event,
            check=lambda: check(job),
        )


def adapter(job, dest, path):
    device = job["device"]
    did = job["delivery"]
    case = job["scenario"]
    meta = job["artifact"]["artifact"]
    check(job)
    if device == "inspector":
        data = apk_identity(path)
        atomic(dest / "observed.json", dump({"run": did, "device": device, "case": case, "values": data}))
        atomic(dest / "archive.json", dump({"run": did, "digest": filehash(path), "identity": data}))
        return
    if configured(device):
        return configured(device).execute(job, dest, path)
    headers = auth(device)
    packed = base64.b64encode(dump(job["artifact"]).encode()).decode()
    with httpx.Client(base_url=url(device), headers=headers, timeout=65, trust_env=False) as c:
        resp = c.post(
            "/v1/run/" + did,
            params={"case": case},
            headers={"X-Lab-Manifest": packed},
            content=path.read_bytes(),
        )
        if resp.status_code == 503:
            raise NotReady("Device is offline")
        if resp.status_code == 409:
            raise NotReady("Device is busy or diagnostic state needs recovery")
        if resp.status_code != 200:
            raise Reject("Device rejected artifact or scenario")
        reply = resp.json()
        if (reply["run"], reply["device"], reply["code"], reply["digest"]) != (
            did, device, case, meta["digest"]
        ):
            raise Reject("Device returned receipt for another delivery")
        for name, spec in reply["files"].items():
            check(job)
            if (
                not name.isascii()
                or not name.replace(".", "").isalnum()
                or name.count(".") != 1
                or spec["size"] > 32 * 1024 * 1024
            ):
                raise Reject("Invalid evidence filename in device manifest")
            res = c.get("/v1/run/" + did + "/" + name)
            res.raise_for_status()
            if sha(res.content) != spec["digest"] or len(res.content) != spec["size"]:
                raise Reject("Evidence digest mismatch while pulling from device")
            atomic(dest / name, res.content)
        if reply.get("error"):
            raise NotReady(reply["error"])


def send(job, dest, result, *, recovering=False):
    manifest = result["files"]
    if recovering:
        receipt = request("GET", api(job) + "/receipt")
        if receipt:
            stats["resumedReceipts"] += 1
            return confirm(job, dest, result, receipt)
    for name, digest in manifest.items():
        data = (dest / name).read_bytes()
        if sha(data) != digest:
            raise Reject(f"Local evidence file mutated before upload: {name}")
        for attempt in range(7):
            check(job)
            try:
                reply = request(
                    "PUT",
                    api(job) + "/files/" + name,
                    headers={"X-Digest": digest, "Content-Length": str(len(data))},
                    content=data,
                )
                if reply["digest"] != digest or reply["bytes"] != len(data):
                    raise Reject("Upload receipt mismatch")
                if reply["duplicate"]:
                    stats["replays"] += 1
                break
            except httpx.HTTPError:
                stats["fileRetries"] += 1
                if attempt == 6:
                    raise
                STOP.wait(min(0.4 * (2**attempt), 2))
    for n in range(4):
        try:
            receipt = request("POST", api(job) + "/complete", json=result, timeout=18)
            break
        except httpx.HTTPError:
            if n == 3:
                raise
            STOP.wait(1)
    confirm(job, dest, result, receipt)


def confirm(job, dest, result, receipt):
    did = job["delivery"]
    manifest = result["files"]
    expected = sha(dump({"delivery": did, "files": manifest}).encode())
    if receipt["checksum"] != expected or receipt["delivery"] != did or receipt["files"] != manifest:
        raise Reject("Server receipt verification failed")
    stats["confirmed"] += 1
    if job["device"] != "inspector":
        d = job["device"]
        ack = httpx.post(
            url(d) + "/v1/run/" + did + "/ack",
            params={"receipt": expected},
            headers=auth(d),
            timeout=4,
            trust_env=False,
        )
        if not ack.is_success or not ack.json().get("removed"):
            return
    if dest.resolve().parent == OUT.resolve():
        shutil.rmtree(dest)


def perform(job):
    did = job["delivery"]
    dest = OUT / did
    dest.mkdir(parents=True, exist_ok=True)
    atomic(dest / "ticket", dump(job))
    problem = None
    cat = ""
    log = []
    try:
        if job["scenario"] not in CASES or job.get("ruleHash") != snapshot(job["scenario"])["fingerprint"]:
            raise Reject("Rule snapshot mismatch between node and platform")
        path = cache(job, log)
        m = job["artifact"]["artifact"]
        atomic(
            dest / "transfer.json",
            dump({"run": did, "verified": True, "digest": filehash(path), "trace": log, "size": m["size"]}),
        )
        tell(job, "Artifact verified", CASES[job["scenario"]]["title"])
        adapter(job, dest, path)
    except Lost:
        raise
    except (Reject, NotReady) as exc:
        problem = str(exc)
        cat = "blocked"
    except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
        problem = "Device transfer incomplete · " + type(exc).__name__
        cat = "uncertain"
    result = {
        "files": {p.name: filehash(p) for p in dest.iterdir() if p.is_file() and p.suffix},
        "problem": problem,
        "category": cat,
    }
    atomic(dest / "ready", dump(result))
    tell(job, "Uploading evidence", f"{len(result['files'])} files")
    send(job, dest, result)


def work(device):
    while not STOP.wait(0.62):
        if (
            now() - last > 5
            or not status.get("registered")
            or not status.get("resources", {}).get("accepting")
        ):
            continue
        if device != "inspector" and not seen.get(device, {}).get("online"):
            continue
        job = None
        try:
            job = request("POST", "/claim", json={"device": device, "boot": BOOT}, timeout=4)
            if not job:
                continue
            with state_lock:
                held[job["delivery"]] = job
            perform(job)
        except Exception as exc:
            status["lastIssue"] = type(exc).__name__
            STOP.wait(0.7)
        finally:
            if job and "delivery" in job:
                with state_lock:
                    held.pop(job["delivery"], None)


def recover():
    for f in OUT.glob("*/ready"):
        try:
            ticket = load((f.parent / "ticket").read_text("utf-8"))
            if ticket["delivery"] != f.parent.name:
                continue
            with state_lock:
                held[ticket["delivery"]] = ticket
            ticket["expires"] = now() + 10
            try:
                send(ticket, f.parent, load(f.read_text("utf-8")), recovering=True)
            finally:
                with state_lock:
                    held.pop(ticket["delivery"], None)
        except Exception:
            continue


@asynccontextmanager
async def life(app):
    for folder in (ROOT, CACHED, OUT):
        folder.mkdir(parents=True, exist_ok=True)
    STOP.clear()
    threads = [
        threading.Thread(target=heartbeat, daemon=True),
        threading.Thread(target=recover, daemon=True),
    ]
    threads.extend(
        threading.Thread(target=work, args=(key,), daemon=True) for key in [*DEVICES, "inspector"]
    )
    for th in threads:
        th.start()
    yield
    STOP.set()
    for th in threads:
        th.join(1)


app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health():
    return status
