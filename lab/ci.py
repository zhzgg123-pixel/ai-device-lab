"""Read-only CI archive API with byte ranges for resumable downloads."""

import re
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from .settings import VAR, require, load, fault

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def catalogue():
    path = VAR / "ci/catalog.json"
    result = load(path.read_text("utf-8")) if path.exists() else {}
    for src in (VAR / "ci/intake").glob("build-*.json"):
        if re.fullmatch("build-[0-9a-f]{64}", src.stem):
            try:
                result[src.stem] = load(src.read_text("utf8"))
            except (OSError, ValueError):
                continue
    return result


@app.get("/health")
def health():
    return {"service": "ci", "ok": bool(catalogue())}


@app.get("/v1/catalog")
def catalog(request: Request):
    require(request, "ci")
    return catalogue()


@app.get("/v1/files/{digest}")
def send_file(request: Request, digest: str):
    require(request, "ci")
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise HTTPException(404)
    src = VAR / "ci/files" / digest
    if not (src.is_file() and (VAR / "ci/manifests" / (digest + ".json")).is_file()):
        raise HTTPException(404)
    size = src.stat().st_size
    headers = {"Accept-Ranges": "bytes", "ETag": '"' + digest + '"', "Cache-Control": "no-store"}
    pos = 0
    if "range" in request.headers:
        match = re.fullmatch(r"bytes=(\d+)-", request.headers["range"])
        if not match or int(match[1]) >= size:
            raise HTTPException(416)
        pos = int(match[1])
        headers["Content-Range"] = f"bytes {pos}-{size - 1}/{size}"
    headers["Content-Length"] = str(size - pos)

    def chunks():
        with src.open("rb") as f:
            f.seek(pos)
            while data := f.read(65536):
                if fault("ci-corrupt", digest):
                    data = bytes([data[0] ^ 1]) + data[1:]
                yield data
                if not pos and fault("ci-drop", digest):
                    return  # closes before the declared Content-Length, a real interrupted stream

    return StreamingResponse(
        chunks(), headers=headers, status_code=206 if pos else 200, media_type="application/octet-stream"
    )
