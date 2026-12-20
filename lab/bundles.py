"""Content-addressed artifacts with Ed25519 signed manifest verification."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .settings import VAR, auth, dump, filehash, url


class Reject(Exception):
    pass


class NotReady(Exception):
    pass


def verify(envelope, *, pin=None, platform=None, env=None):
    try:
        m = envelope["artifact"]
        key = Ed25519PublicKey.from_public_bytes((VAR / "secrets/ci.pub").read_bytes())
        key.verify(base64.b64decode(envelope["signature"], validate=True), dump(m).encode("utf-8"))
        if not re.fullmatch("[0-9a-f]{64}", m["digest"]) or not 0 < m["size"] <= 2_000_000_000:
            raise Reject("Artifact manifest is incomplete")
        if pin and m["digest"] != pin:
            raise Reject("Artifact digest does not match the pinned build")
        if platform and m["platform"] != platform:
            raise Reject("Artifact platform mismatch")
        if env and m["environment"] != env:
            raise Reject("Artifact environment mismatch")
        return m
    except (TypeError, ValueError, KeyError, InvalidSignature, FileNotFoundError) as exc:
        raise Reject("Artifact signature or trust source could not be verified") from exc


def apk_identity(path: Path):
    tools_env = os.getenv("LAB_ANDROID_TOOLS", "")
    tools = Path(tools_env) if tools_env else None
    aapt = (tools / ("aapt.exe" if os.name == "nt" else "aapt")) if tools else Path(shutil.which("aapt") or "aapt")
    apksigner_jar = (tools / "lib/apksigner.jar") if tools else None
    java = os.getenv("LAB_JAVA") or shutil.which("java") or "java"

    if not apksigner_jar or not apksigner_jar.is_file():
        raise NotReady("Set LAB_ANDROID_TOOLS to a directory containing aapt and lib/apksigner.jar")

    def run(args):
        try:
            result = subprocess.run(
                [str(a) for a in args],
                capture_output=True,
                timeout=35,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise NotReady("Android Build Tools and Java are required to verify APK signatures") from exc
        if result.returncode:
            raise Reject("APK parsing or signature verification failed")
        return result.stdout.decode("utf-8", "replace")

    badging = run([aapt, "dump", "badging", path])
    signer = run([java, "-jar", apksigner_jar, "verify", "--verbose", "--print-certs", path])
    pkg = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badging)
    certs = re.findall(r"Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]+)", signer)
    if not pkg or len(certs) != 1:
        raise Reject("APK package identity or signer count is invalid")

    allowed_staging = {
        x.strip() for x in os.getenv("LAB_STAGING_API_ORIGINS", "").split(",") if x.strip()
    }
    api_origin = ""
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.startswith("assets/apps/") and name.endswith("/www/app-service.js"):
                data = zf.read(name)
                found = set(
                    re.findall(rb'API_BASE_URL:\s*["\x27](https://[a-z0-9.-]+(?:/[a-z0-9._-]+)*)["\x27]', data)
                )
                if len(found) == 1:
                    api_origin = next(iter(found)).decode()
                break
    env_label = "staging" if (api_origin and api_origin in allowed_staging) else ("custom" if api_origin else "unknown")
    return {
        "package": pkg[1],
        "build": pkg[2],
        "version": pkg[3],
        "certificate": certs[0].lower(),
        "environment": env_label,
        "apiBuildConstant": api_origin,
        "signatureVerified": True,
        "v2": "Verified using v2 scheme (APK Signature Scheme v2): true" in signer,
    }


def validate_file(path: Path, m: dict):
    if path.stat().st_size != m["size"] or filehash(path) != m["digest"]:
        raise Reject("Downloaded file size or SHA-256 digest mismatch")
    if m["kind"] == "apk":
        identity = apk_identity(path)
        if identity != m["identity"] or identity["environment"] != m["environment"]:
            raise Reject("APK identity, certificate, or environment mismatch")
    elif m["kind"] != "web":
        raise Reject(f"Unsupported artifact kind: {m['kind']}")
    return True


def download(
    envelope, root, *, pin, platform, env, on_event=lambda *_: None, check=lambda: None, attempts=3
):
    m = verify(envelope, pin=pin, platform=platform, env=env)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (m["digest"] + "." + m["kind"])
    temp = path.with_suffix(".part")
    if path.exists():
        try:
            validate_file(path, m)
            on_event("cache", {"bytes": m["size"]})
            return path
        except Reject:
            path.unlink()
    for _ in range(attempts):
        check()
        pos = temp.stat().st_size if temp.exists() else 0
        if pos > m["size"]:
            temp.unlink()
            pos = 0
        headers = {**auth("ci"), **({"Range": f"bytes={pos}-"} if pos else {})}
        try:
            with httpx.stream(
                "GET", url("ci") + "/v1/files/" + m["digest"], headers=headers, timeout=20, trust_env=False
            ) as resp:
                if resp.status_code == 416:
                    temp.unlink(missing_ok=True)
                    continue
                resp.raise_for_status()
                mode = "ab" if resp.status_code == 206 and pos else "wb"
                if mode == "wb":
                    pos = 0
                on_event("download", {"offset": pos, "bytes": m["size"]})
                with temp.open(mode) as out:
                    for chunk in resp.iter_bytes(65536):
                        check()
                        out.write(chunk)
            validate_file(temp, m)
            os.replace(temp, path)
            return path
        except (httpx.HTTPError, Reject):
            continue
    raise Reject("Failed to download and verify artifact after retries")
