"""One simulated device per process. Serialize operations locally as well as at the scheduler."""

import os, shutil, threading, re, time, asyncio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from ..settings import DEVICES, VAR, load, dump, atomic, sha, filehash, fault, require
from ..cases import CASES, supports
from ..bundles import verify, Reject
from .browser import execute

DEVICE = os.environ["LAB_DEVICE"]
DIR = VAR / "devices" / DEVICE
DIR.mkdir(parents=True, exist_ok=True)
lock = threading.Lock()
diag = DIR / "diagnostic"
if not diag.exists():
    atomic(diag, "off")
if (DIR / "restore").is_file():
    atomic(diag, (DIR / "restore").read_text())
    (DIR / "restore").unlink()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def workspace(run):
    if not re.fullmatch(r"d[a-f0-9]{32}", run):
        raise HTTPException(422, "执行编号无效")
    return DIR / run


def status():
    return {
        "service": DEVICE,
        "ok": True,
        "family": DEVICE,
        "label": DEVICES[DEVICE][0] + " 浏览器档位",
        "online": not fault("offline", DEVICE),
        "present": not fault("removed", DEVICE),
        "simulated": True,
        "busy": lock.locked(),
        "diagnostic": diag.read_text(),
        "adapter": "chromium",
        "viewport": DEVICES[DEVICE][1:],
    }


@app.get("/health")
def health():
    return status()


@app.get("/v1/device")
def info(request: Request):
    require(request, DEVICE)
    return status()


def perform(run, code, artifact, content):
    dest = workspace(run)
    receipt = dest / "receipt"
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "设备正在执行另一项任务")
    try:
        if receipt.is_file():
            found = load(receipt.read_text("utf8"))
            if found["code"] != code or found["digest"] != artifact["digest"]:
                raise HTTPException(409, "禁止用同一执行编号换包")
            return found
        if fault("offline", DEVICE) or fault("removed", DEVICE):
            raise HTTPException(503, "设备离线")
        if diag.read_text() != "off":
            if not fault("diagnostic", DEVICE):
                atomic(diag, "off")
            else:
                raise HTTPException(409, "需要先恢复诊断状态")
        dest.mkdir(parents=True, exist_ok=True)
        before = diag.read_text()
        atomic(DIR / "restore", before)
        atomic(diag, "on")
        failure = None
        try:
            if fault("delay", DEVICE):
                time.sleep(4)
            execute(content, dest, run, code, DEVICE, artifact=artifact)
        except Exception as e:
            failure = "未完成页面操作 · " + type(e).__name__
            atomic(
                dest / "interruption.json",
                dump(
                    {"run": run, "error": failure, "detail": str(e).splitlines()[0][:180] if str(e) else ""}
                ),
            )
        finally:
            if not fault("diagnostic", DEVICE):
                atomic(diag, before)
            if diag.read_text() == before:
                (DIR / "restore").unlink(missing_ok=True)
            atomic(
                dest / "cleanup.json",
                dump(
                    {
                        "run": run,
                        "before": before,
                        "after": diag.read_text(),
                        "restored": diag.read_text() == before,
                        "isolated": True,
                        "device": DEVICE,
                    }
                ),
            )
        names = {
            p.name: {"size": p.stat().st_size, "digest": filehash(p)}
            for p in dest.iterdir()
            if p.is_file() and p.suffix in (".json", ".png", ".webm", ".txt")
        }
        result = {
            "run": run,
            "device": DEVICE,
            "code": code,
            "digest": artifact["digest"],
            "files": names,
            "error": failure,
        }
        atomic(receipt, dump(result))
        return result
    finally:
        lock.release()


@app.post("/v1/run/{run}")
async def run_device(request: Request, run: str, case: str):
    require(request, DEVICE)
    if case not in CASES or CASES[case]["scope"] != "browser":
        raise HTTPException(422, "没有允许执行的操作")
    if int(request.headers.get("content-length", 0)) > 8_000_000:
        raise HTTPException(413)
    content = await request.body()
    try:
        import base64

        meta = load(base64.b64decode(request.headers["x-lab-manifest"]).decode())
        artifact = verify(meta, pin=sha(content), platform="web", env="isolated")
    except (KeyError, ValueError, Reject) as e:
        raise HTTPException(422, "构建签名无法确认") from e
    if CASES[case]["scope"] != "browser" or not supports(case, artifact["release"]):
        raise HTTPException(422, "该构建未登记此检查")
    return await asyncio.to_thread(perform, run, case, artifact, content)


@app.get("/v1/run/{run}/{file}")
def proof(request: Request, run: str, file: str):
    require(request, DEVICE)
    dest = workspace(run)
    if not (dest / "receipt").exists() or file not in load((dest / "receipt").read_text("utf8"))["files"]:
        raise HTTPException(404)
    return FileResponse(dest / file)


@app.post("/v1/run/{run}/ack")
def ack(request: Request, run: str, receipt: str):
    require(request, DEVICE)
    if not re.fullmatch(r"[a-f0-9]{64}", receipt):
        raise HTTPException(422)
    dest = workspace(run)
    if dest.exists() and (dest / "receipt").exists() and dest.resolve().parent == DIR.resolve():
        shutil.rmtree(dest)
    return {"ack": receipt, "removed": not dest.exists()}
