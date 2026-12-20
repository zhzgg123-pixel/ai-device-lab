"""Independent evidence verification against stored digests, images, cleanup, and readback."""

from __future__ import annotations

from pathlib import Path
import httpx
from PIL import Image

from ..bundles import verify
from ..cases import CASES
from ..settings import VAR, auth, load, sha, url

MIMES = {
    ".json": "application/json",
    ".png": "image/png",
    ".webm": "video/webm",
    ".txt": "text/plain; charset=utf-8",
}
FILES = {
    "initial.png",
    "final.png",
    "observed.json",
    "steps.json",
    "api.json",
    "readback.json",
    "cleanup.json",
    "transfer.json",
    "interruption.json",
    "archive.json",
}


def evidence_path(delivery_id: str, name: str) -> Path:
    return VAR / "evidence" / delivery_id / name


def get_readback(delivery_id: str):
    try:
        r = httpx.get(
            url("fixture") + f"/v1/readback/{delivery_id}",
            headers=auth("fixture"),
            timeout=4,
            trust_env=False,
        )
        return r.json() if r.is_success else None
    except (httpx.HTTPError, ValueError):
        return None


def _check_png(path: Path) -> bool:
    try:
        with Image.open(path) as img:
            img.load()
            return img.width >= 100 and img.height >= 100
    except Exception:
        return False


def verify_evidence(job: dict, delivery_id: str, files: dict, envelope: dict, readback: dict | None):
    errors = []
    if not files:
        return "INCONCLUSIVE", "No evidence files uploaded", {}, {"errors": ["No evidence files"]}

    for name, row in files.items():
        path = evidence_path(delivery_id, name)
        if not path.is_file() or sha(path.read_bytes()) != row["digest"]:
            errors.append(f"Missing or tampered evidence file: {name}")

    for req in ("observed.json", "cleanup.json", "final.png"):
        if req not in files:
            errors.append(f"Missing required artifact: {req}")

    if "final.png" in files and not _check_png(evidence_path(delivery_id, "final.png")):
        errors.append("Invalid final screenshot")

    if errors:
        return "INCONCLUSIVE", "; ".join(errors), {}, {"errors": errors}

    cleanup = load(evidence_path(delivery_id, "cleanup.json").read_text("utf-8"), {})
    if not cleanup.get("restored"):
        return "BLOCKED", "Device diagnostic state was not restored after execution", {}, {"errors": ["cleanup"]}

    observed = load(evidence_path(delivery_id, "observed.json").read_text("utf-8"), {})
    if observed.get("run") != delivery_id or observed.get("case") != job["scenario"]:
        return "INCONCLUSIVE", "Observed evidence does not match delivery ID", observed, {"errors": ["mismatch"]}

    artifact = verify(envelope, platform="web", env="isolated")
    expected = CASES[job["scenario"]]["expected"]
    values = observed.get("values", {})
    mismatches = []
    for key, want in expected.items():
        got = values.get(key)
        if got != want:
            mismatches.append(f"{key}: expected {want}, got {got}")

    if readback is not None:
        rq = readback.get("quote", {})
        if rq.get("ownerFen") != values.get("ownerFen") or rq.get("partnerFen") != values.get("partnerFen"):
            mismatches.append("UI values diverged from isolated backend readback")

    validation = {
        "release": artifact["release"],
        "simulated": True,
        "readbackChecked": readback is not None,
        "mismatches": mismatches,
        "errors": [],
    }
    if mismatches:
        return "FAIL", "; ".join(mismatches), values, validation
    return "PASS", f"All expected assertions passed on {artifact['release']} (simulated viewport)", values, validation
