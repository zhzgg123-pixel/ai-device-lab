from __future__ import annotations
import hashlib
import json
import os
import secrets
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAR = Path(os.environ.get("LAB_DATA", ROOT / "var")).resolve()
PORT = int(os.environ.get("LAB_PORT", "17640"))
DEVICES = {"android": ("Android", 393, 852), "harmony": ("HarmonyOS", 375, 812), "ios": ("iOS", 390, 844)}
OFFSETS = {"platform": 0, "ci": 1, "node": 2, **{k: 3 + i for i, k in enumerate(DEVICES)}, "fixture": 6}
NODE_ID = os.getenv("LAB_NODE_ID", "mini-local")
PROFILE = os.getenv("LAB_PROFILE", "integrated")
ROLES = {
    "server": ("fixture", "platform"),
    "archive": ("ci",),
    "runner": (*DEVICES, "node"),
    "integrated": tuple(OFFSETS),
}
if PROFILE not in ROLES:
    raise RuntimeError("没有该部署角色")
DB = VAR / "platform/lab.sqlite3"
SOURCE = ROOT / "var/source"
IS_TEST = os.getenv("LAB_EXPERIMENTS") == "1"
BROWSERS = ROOT / ".cache/browsers"
if BROWSERS.exists():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS)


def url(name):
    return os.environ.get(f"LAB_{name.upper()}_URL", f"http://127.0.0.1:{PORT + OFFSETS[name]}").rstrip("/")


def now():
    return round(time.time(), 3)


def uid(prefix=""):
    return prefix + uuid.uuid4().hex


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def load(value, default=None):
    return json.loads(value) if value else default


def sha(data):
    return hashlib.sha256(data).hexdigest()


def filehash(path):
    with Path(path).open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + "." + uid() + ".tmp")
    try:
        tmp.write_bytes(data if isinstance(data, bytes) else str(data).encode("utf-8"))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def init_dirs():
    folders = {
        "server": ["platform", "fixture", "evidence", "isolated"],
        "archive": ["ci"],
        "runner": ["node", "devices"],
    }
    for name in [
        "secrets",
        "logs",
        *(sum(folders.values(), []) if PROFILE == "integrated" else folders[PROFILE]),
    ]:
        (VAR / name).mkdir(parents=True, exist_ok=True)
    if PROFILE != "integrated":
        peers = {
            "server": ["ci", "fixture", "node-" + NODE_ID, "ci.pub"],
            "runner": ["ci", "fixture", "node-" + NODE_ID, "ci.pub"],
            "archive": ["ci"],
        }
        if not all((VAR / "secrets" / key).is_file() for key in peers[PROFILE]):
            raise RuntimeError("当前角色尚未完成节点配对，请先配置本机所需的独立服务身份")
    keys = {
        "integrated": ["control", "node-" + NODE_ID, "ci", "fixture", *DEVICES],
        "server": ["control"],
        "archive": ["control"],
        "runner": ["control", *DEVICES],
    }
    for key in keys[PROFILE]:
        path = VAR / "secrets" / key
        if not path.exists():
            with path.open("x", encoding="ascii") as f:
                f.write(secrets.token_urlsafe(32))
            path.chmod(0o600)


def secret(key):
    return (VAR / "secrets" / key).read_text(encoding="ascii").strip()


def auth(name):
    return {"Authorization": "Bearer " + secret(name)}


def require(request, key):
    from fastapi import HTTPException

    if not secrets.compare_digest(request.headers.get("authorization", ""), auth(key)["Authorization"]):
        raise HTTPException(401, "该节点没有访问权限")


def fault(name, path=None):
    if not IS_TEST:
        return False
    flag = VAR / "faults" / name
    if not flag.exists():
        return False
    val = flag.read_text("utf-8-sig").strip()
    return not val or val == "*" or val == path
