"""Isolated demo backend fixture serving API responses and independent readback."""

from __future__ import annotations

import threading
from fastapi import FastAPI, HTTPException, Request
from .cases import CASES
from .settings import now, require

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_lock = threading.Lock()
_readbacks: dict[str, dict] = {}


def compute_quote(unit_fen: int, coupon_fen: int, mode: str, release: str) -> dict:
    owner_fen = max(0, unit_fen - min(coupon_fen, unit_fen))
    partner_fen = None
    if mode == "split":
        if release == "demo-v1-bug" and unit_fen == 0:
            # Intentional seeded pricing bug: displays 98.00 fallback for partner on free items.
            partner_fen = 9800
        else:
            partner_fen = unit_fen
    return {
        "unitFen": unit_fen,
        "couponFen": min(coupon_fen, unit_fen),
        "mode": mode,
        "ownerFen": owner_fen,
        "partnerFen": partner_fen,
        "release": release,
    }


@app.get("/health")
def health():
    return {"service": "fixture", "ok": True}


@app.get("/sample/quote")
def sample_quote(case: str, release: str = "demo-v1", run: str = ""):
    if case not in CASES:
        raise HTTPException(404, "Unknown demo case")
    params = CASES[case]["params"]
    quote = compute_quote(params["unitFen"], params["couponFen"], params["mode"], release)
    if run:
        with _lock:
            _readbacks[run] = {"case": case, "release": release, "quote": quote, "at": now()}
    return quote


@app.get("/v1/readback/{run}")
def readback(request: Request, run: str):
    require(request, "fixture")
    with _lock:
        item = _readbacks.get(run)
    if not item:
        raise HTTPException(404, "No readback for delivery")
    return item
