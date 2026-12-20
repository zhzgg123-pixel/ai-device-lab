"""Playwright runner for the built-in PromoCart Checkout Demo (Chromium viewports)."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlencode

import httpx
from playwright.sync_api import sync_playwright

from ..cases import CASES
from ..settings import DEVICES, auth, dump, atomic, url


def _render_params(case: str, release: str) -> dict:
    p = CASES[case]["params"]
    return {
        "release": release,
        "mode": p["mode"],
        "unitFen": p["unitFen"],
        "couponFen": p["couponFen"],
    }


def _parse_money(text: str) -> int:
    cleaned = text.strip().replace("-", "")
    if cleaned in ("", "-"):
        return -1
    return round(float(cleaned) * 100)


def execute(html_bytes: bytes, dest: Path, run: str, code: str, device: str, *, artifact: dict):
    spec = CASES[code]
    release = artifact["release"]
    _, width, height = DEVICES[device]
    dest.mkdir(parents=True, exist_ok=True)
    html_path = dest / "subject.html"
    html_path.write_bytes(html_bytes)

    params = _render_params(code, release)
    api_resp = httpx.get(
        url("fixture") + "/sample/quote",
        params={"case": code, "release": release, "run": run},
        timeout=5,
        trust_env=False,
    )
    api_resp.raise_for_status()
    api_quote = api_resp.json()

    steps = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": width, "height": height})
            page = ctx.new_page()
            target_url = html_path.resolve().as_uri() + "?" + urlencode(params)
            page.goto(target_url, wait_until="load", timeout=15000)
            steps.append({"step": "open", "mode": params["mode"], "release": release})
            page.screenshot(path=str(dest / "initial.png"), full_page=True)

            if spec["params"].get("reenter"):
                page.click("#btn-reenter")
                page.wait_for_timeout(200)
                steps.append({"step": "reenter"})

            owner_text = page.locator("#owner").inner_text()
            coupon_text = page.locator("#coupon").inner_text()
            partner_visible = page.locator("#partner-row").is_visible()
            partner_text = page.locator("#partner").inner_text() if partner_visible else "-"
            page.screenshot(path=str(dest / "final.png"), full_page=True)
            ctx.close()
        finally:
            browser.close()

    values = {
        "ownerFen": _parse_money(owner_text),
        "couponFen": _parse_money(coupon_text),
        "partnerFen": _parse_money(partner_text) if partner_visible else None,
        "apiOwnerFen": api_quote["ownerFen"],
        "apiPartnerFen": api_quote["partnerFen"],
        "release": release,
        "simulated": True,
        "viewport": f"{width}x{height}",
    }
    atomic(dest / "observed.json", dump({"run": run, "device": device, "case": code, "values": values}))
    atomic(dest / "steps.json", dump({"run": run, "steps": steps}))
    atomic(dest / "api.json", dump({"run": run, "quote": api_quote}))
    # Save readback note for offline debugging without leaking credentials.
    if os.getenv("LAB_TRACE_READBACK") == "1":
        rb = httpx.get(url("fixture") + f"/v1/readback/{run}", headers=auth("fixture"), timeout=5, trust_env=False)
        if rb.is_success:
            atomic(dest / "readback.json", rb.text)
