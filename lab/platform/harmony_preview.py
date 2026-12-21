"""Config-driven, on-demand local-only HarmonyOS preview & touch control.

All host aliases, SSH config path, target wireless address, and device identity digest
are loaded from var/platform/harmony-preview.json (never hardcoded).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import re
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from PIL import Image

from ..settings import PORT, VAR
from .access import account, bad, role

router = APIRouter()
PIN = VAR / "platform" / "harmony-preview.json"
ERRORS = {
    "TOOL": "HarmonyOS debug tool (hdc) was not found on the remote host",
    "MISSING": "Pinned device is not connected via USB or wireless debugging",
    "CAPTURE": "Could not capture screen; check wake state and debug authorization",
    "LINK": "Unable to reach the remote Mac host",
    "LATE": "Frame transfer timed out",
    "PIN": "HarmonyOS preview is not configured (var/platform/harmony-preview.json)",
}


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class PreviewConfig:
    ssh_config: str
    ssh_alias: str
    jump_alias: str
    lan: str
    target: str
    udid_sha256: str
    screen_width: int
    screen_height: int
    allowed_scales: tuple[tuple[int, int], ...]


def binding() -> PreviewConfig:
    cfg = json.loads(PIN.read_text("utf-8-sig")) if PIN.is_file() else {}
    if not isinstance(cfg, dict):
        raise Unavailable("PIN")
    ssh_config = str(cfg.get("ssh_config", "")).strip()
    if ssh_config.startswith("~"):
        ssh_config = str(Path(ssh_config).expanduser())
    ssh_alias = str(cfg.get("ssh_alias", "")).strip()
    jump_alias = str(cfg.get("jump_alias", "")).strip()
    lan = str(cfg.get("lan", "")).strip()
    target = str(cfg.get("target", "")).strip()
    digest = str(cfg.get("udid_sha256", "")).strip().lower()
    size = cfg.get("screen_size", [1224, 2776])
    scales = cfg.get("allowed_scales", [])

    if (
        not ssh_config
        or not Path(ssh_config).is_file()
        or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", ssh_alias)
        or (jump_alias and not re.fullmatch(r"[a-zA-Z0-9._@-]{1,96}", jump_alias))
        or (lan and not re.fullmatch(r"[a-zA-Z0-9.-]{1,128}", lan))
        or not re.fullmatch(r"[a-zA-Z0-9.:_-]{3,160}", target)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        or not (isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and 100 <= v <= 6000 for v in size))
    ):
        raise Unavailable("PIN")

    parsed_scales = tuple(
        tuple(sorted((int(pair[0]), int(pair[1]))))
        for pair in scales
        if isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, int) and 50 <= v <= 6000 for v in pair)
    )
    return PreviewConfig(
        ssh_config=ssh_config,
        ssh_alias=ssh_alias,
        jump_alias=jump_alias,
        lan=lan,
        target=target,
        udid_sha256=digest,
        screen_width=size[0],
        screen_height=size[1],
        allowed_scales=parsed_scales,
    )


def ssh_command(cfg: PreviewConfig, host: str):
    if host:
        route = ["-o", "ProxyCommand=none", "-o", f"HostName={host}"]
    elif cfg.jump_alias:
        route = ["-J", cfg.jump_alias]
    else:
        route = []
    return [
        "ssh", "-T", "-F", cfg.ssh_config, *route,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=" + ("6" if host else "30"),
        "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
        cfg.ssh_alias,
    ]


def read_line(pipe):
    line = pipe.readline(160).decode("ascii", "replace").strip()
    if line in ERRORS:
        raise Unavailable(line)
    if not line:
        raise Unavailable("LINK")
    return line


def read_frame(pipe):
    header = read_line(pipe).split(" ", 3)
    if (
        len(header) != 4
        or header[0] != "JPEG"
        or not header[1].isdigit()
        or not header[2].isdigit()
        or not re.fullmatch(r"[A-Za-z0-9 ._-]{1,45}", header[3])
    ):
        raise Unavailable("CAPTURE")
    size = int(header[1])
    if not 100 <= size <= 3_000_000:
        raise Unavailable("CAPTURE")
    data = pipe.read(size)
    if len(data) != size or not data.endswith(b"\xff\xd9"):
        raise Unavailable("CAPTURE")
    with Image.open(io.BytesIO(data), formats=("JPEG",)) as img:
        if max(img.size) > 5000 or img.width * img.height > 12_000_000:
            raise Unavailable("CAPTURE")
        img.load()
    return data, header[3], header[2]


class MacBridge:
    """Select an authenticated route before starting any device operation."""

    def __init__(self):
        self.proc = None
        self.route = None
        self.stage = None
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()
        proc = self.proc
        if proc and proc.poll() is None:
            proc.kill()

    def _start(self, cfg: PreviewConfig, host: str, length: int):
        cmd = (
            f"/usr/bin/python3 -u -c 'import sys;REMOTE_RELAY={not host};"
            f"print(\"MAC_READY\");exec(sys.stdin.buffer.read({length}))'"
        )
        p = self.proc = subprocess.Popen(
            [*ssh_command(cfg, host), cmd],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        watchdog = threading.Timer(6 if host else 32, p.kill)
        watchdog.start()
        try:
            if self.cancelled.is_set() or read_line(p.stdout) != "MAC_READY":
                raise Unavailable("LINK")
        finally:
            watchdog.cancel()

    def _discard(self):
        p, self.proc = self.proc, None
        if p is not None:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=3)
            with contextlib.suppress(OSError):
                p.stdin.close()
            p.stdout.close()

    def open(self, cfg: PreviewConfig, source: bytes):
        candidates = []
        if cfg.lan:
            candidates.append(cfg.lan)
        if cfg.jump_alias or not candidates:
            candidates.append("")
        for idx, address in enumerate(candidates):
            if self.cancelled.is_set():
                raise Unavailable("LINK")
            self.stage = "lan" if address else "jump"
            try:
                self._start(cfg, address, len(source))
                self.route = self.stage
                break
            except (OSError, subprocess.SubprocessError, Unavailable):
                self._discard()
                if idx == len(candidates) - 1:
                    raise Unavailable("LINK") from None

        self.stage = "phone"
        p = self.proc
        watchdog = threading.Timer(16, p.kill)
        watchdog.start()
        try:
            if self.cancelled.is_set():
                raise Unavailable("LINK")
            p.stdin.write(source + f"{cfg.udid_sha256} {cfg.target}\n".encode())
            p.stdin.flush()
            return read_line(p.stdout)
        except Exception:
            self._discard()
            raise
        finally:
            watchdog.cancel()


class Preview:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.bound = None
        self.transport = None
        self.route = None

    def close(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=3)
            with contextlib.suppress(OSError):
                proc.stdin.close()
            proc.stdout.close()

    def connect(self, cfg: PreviewConfig):
        source = Path(__file__).with_name("harmony_capture.py").read_bytes()
        bridge = MacBridge()
        ready = bridge.open(cfg, source)
        self.proc, self.route = bridge.proc, bridge.route
        if ready not in ("READY USB", "READY TCP"):
            raise Unavailable("LINK")
        self.transport = ready.split()[1]
        self.bound = cfg

    def frame(self):
        if not self.lock.acquire(blocking=False):
            raise Unavailable("BUSY")
        try:
            cfg = binding()
            if not self.proc or self.proc.poll() is not None or self.bound != cfg:
                self.close()
                self.connect(cfg)
            proc = self.proc
            started = time.monotonic()
            remote = self.route == "jump"
            watchdog = threading.Timer(14 if remote else 8, proc.kill)
            watchdog.start()
            try:
                proc.stdin.write(b"S\n" if remote else b"F\n")
                proc.stdin.flush()
                result = read_frame(proc.stdout)
                if time.monotonic() - started > (12 if remote else 6):
                    raise Unavailable("LATE")
                return (*result, self.transport, self.route)
            finally:
                watchdog.cancel()
        except Unavailable:
            self.close()
            raise
        except (OSError, ValueError, subprocess.SubprocessError):
            self.close()
            raise Unavailable("LINK") from None
        finally:
            self.lock.release()


preview = Preview()


@router.post("/api/harmony/preview")
def preview_frame(req: Request, u=Depends(account)):
    role(u, admin=True)
    if u["id"] != "local" or not req.client or req.client.host not in ("127.0.0.1", "::1"):
        bad("Live device preview is restricted to the local admin", 403)
    try:
        image, model, captured, transport, route = preview.frame()
    except Unavailable as exc:
        if str(exc) == "BUSY":
            return Response(status_code=204)
        return {"reason": ERRORS.get(str(exc), ERRORS["LINK"]), "code": str(exc)}
    return Response(
        image,
        media_type="image/jpeg",
        headers={
            "X-Device-Model": model,
            "X-Device-Transport": transport,
            "X-Mac-Route": route,
            "X-Captured-Ms": captured,
            "Cache-Control": "no-store",
        },
    )


_viewer = threading.Lock()


def live_source(clear: bool = False) -> bytes:
    folder = Path(__file__).parent
    source = b"LIVE_MODE = True\nLIVE_SCALE = " + (b"0.5\n" if clear else b"0.25\n")
    source += (folder / "harmony_capture.py").read_bytes()
    source += b"\n" + (folder / "harmony_stream.py").read_bytes()
    return source


async def connect_live(ws: WebSocket, bridge: MacBridge, cfg: PreviewConfig):
    source = live_source(ws.query_params.get("quality") == "clear")
    opening = asyncio.create_task(asyncio.to_thread(bridge.open, cfg, source))
    disconnected = asyncio.create_task(ws.receive())
    previous = None
    try:
        while not opening.done():
            await asyncio.wait((opening, disconnected), timeout=0.2, return_when=asyncio.FIRST_COMPLETED)
            if disconnected.done():
                msg = disconnected.result()
                if msg.get("type") == "websocket.disconnect":
                    raise WebSocketDisconnect()
                # Ignore early heartbeats/control frames sent while SSH/hdc is still connecting.
                disconnected = asyncio.create_task(ws.receive())
            stage = bridge.stage
            if stage and stage != previous and ws.query_params.get("progress") == "1":
                await ws.send_json({"connecting": stage})
                previous = stage
        return opening.result()
    finally:
        disconnected.cancel()
        if not opening.done():
            bridge.cancel()
        await asyncio.gather(disconnected, opening, return_exceptions=True)


def read_packet(pipe):
    data = pipe.read(4)
    if len(data) != 4:
        raise Unavailable("LINK")
    (size,) = struct.unpack(">I", data)
    if size > 3_000_000:
        raise Unavailable("CAPTURE")
    body = pipe.read(size)
    if len(body) != size or (size > 1 and not body.endswith(b"\xff\xd9")):
        raise Unavailable("CAPTURE")
    return body


def authorized(ws: WebSocket) -> bool:
    host = ws.headers.get("host")
    if (
        host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}")
        or ws.headers.get("origin") != f"http://{host}"
        or not ws.client
        or ws.client.host not in ("127.0.0.1", "::1")
    ):
        return False
    try:
        user = account(ws)
        return user["id"] == "local" and user["role"] == "admin"
    except HTTPException:
        return False


def touch_size(width: int, height: int, cfg: PreviewConfig):
    if cfg.allowed_scales and tuple(sorted((width, height))) not in cfg.allowed_scales:
        return None
    w, h = cfg.screen_width, cfg.screen_height
    return (min(w, h), max(w, h)) if width < height else (max(w, h), min(w, h))


def finish_bridge(proc):
    with contextlib.suppress(OSError):
        proc.stdin.close()
    try:
        proc.wait(timeout=9)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    proc.stdout.close()


@router.websocket("/api/harmony/live")
async def live_screen(ws: WebSocket):
    if not authorized(ws):
        await ws.close(1008)
        return
    await ws.accept()
    if not _viewer.acquire(blocking=False):
        await ws.close(1013, "busy")
        return
    bridge = MacBridge()
    tasks = []
    size = None
    try:
        cfg = binding()
        line = await connect_live(ws, bridge, cfg)
        proc = bridge.proc
        info = re.fullmatch(r"LIVE (USB|TCP) ([A-Za-z0-9 ._-]{1,45})", line)
        if not info:
            raise Unavailable("CAPTURE")
        await ws.send_json({"model": info[2], "transport": info[1], "macRoute": bridge.route})

        async def frames():
            nonlocal size
            remote = bridge.route == "jump"
            while True:
                body = await asyncio.wait_for(asyncio.to_thread(read_packet, proc.stdout), 16 if remote else 8)
                if len(body) > 1:
                    with Image.open(io.BytesIO(body), formats=("JPEG",)) as img:
                        w, h = img.size
                    size = touch_size(w, h, cfg)
                await ws.send_bytes(body)
                if remote and len(body) > 1:
                    proc.stdin.write(struct.pack(">BHH", 4, 0, 0))
                    proc.stdin.flush()

        async def inputs():
            armed = pressed = False
            last = (0, 0)
            while True:
                msg = await asyncio.wait_for(ws.receive_text(), 6)
                if msg in ("ping", "arm", "disarm"):
                    if not await asyncio.to_thread(authorized, ws):
                        return
                    if msg != "ping":
                        armed = msg == "arm" and size is not None
                    if pressed and not armed:
                        data = struct.pack(">BHH", 3, *last)
                        pressed = False
                    else:
                        data = bytes(5)
                else:
                    if not armed or not size or not re.fullmatch(r"[123]:\d{1,4}:\d{1,4}", msg):
                        return
                    stage, x, y = map(int, msg.split(":"))
                    if x >= size[0] or y >= size[1] or (stage == 1) == pressed:
                        return
                    last = (x, y)
                    pressed = stage != 3
                    data = struct.pack(">BHH", stage, x, y)
                proc.stdin.write(data)
                proc.stdin.flush()

        tasks = [asyncio.create_task(frames()), asyncio.create_task(inputs())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except Unavailable as exc:
        if str(exc) in ERRORS:
            with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
                await ws.close(1011, str(exc))
    except (WebSocketDisconnect, OSError, ValueError, asyncio.TimeoutError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
            await ws.close()
        try:
            if bridge.proc:
                await asyncio.to_thread(finish_bridge, bridge.proc)
        finally:
            _viewer.release()
