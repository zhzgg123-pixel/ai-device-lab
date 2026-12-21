"""Config-driven, on-demand local-only Android live preview & touch control.

All host aliases, SSH config path, target wireless address, and SHA-256 of `ro.serialno`
are loaded from var/platform/android-preview.json (never hardcoded).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import struct
import threading
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..settings import VAR
from .harmony_preview import (
    ERRORS,
    MacBridge,
    PreviewConfig,
    Unavailable,
    authorized,
    connect_live as _connect_live_base,
    finish_bridge,
    read_packet,
)

router = APIRouter()
PIN = VAR / "platform" / "android-preview.json"
_viewer = threading.Lock()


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
    digest = str(cfg.get("serial_sha256", "")).strip().lower()
    if (
        not ssh_config
        or not Path(ssh_config).is_file()
        or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", ssh_alias)
        or (jump_alias and not re.fullmatch(r"[a-zA-Z0-9._@-]{1,96}", jump_alias))
        or (lan and not re.fullmatch(r"[a-zA-Z0-9.-]{1,128}", lan))
        or not re.fullmatch(r"[a-zA-Z0-9.:_-]{3,160}", target)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise Unavailable("PIN")
    return PreviewConfig(
        ssh_config=ssh_config,
        ssh_alias=ssh_alias,
        jump_alias=jump_alias,
        lan=lan,
        target=target,
        udid_sha256=digest,
        screen_width=0,
        screen_height=0,
        allowed_scales=(),
    )


def live_source(clear: bool = False) -> bytes:
    folder = Path(__file__).parent
    opts = b"LIVE_MAX_SIZE = 1080\nLIVE_MAX_FPS = 12\nLIVE_JPEG_Q = 5\n" if clear else b"LIVE_MAX_SIZE = 720\nLIVE_MAX_FPS = 15\nLIVE_JPEG_Q = 6\n"
    return (
        b"LIVE_MODE = True\n"
        + opts
        + (folder / "android_capture.py").read_bytes()
        + b"\n"
        + (folder / "android_stream.py").read_bytes()
    )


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
                # Ignore early heartbeats/control frames sent while SSH/scrcpy is still connecting.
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


@router.websocket("/api/android/live")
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
        info = re.fullmatch(r"LIVE (USB|TCP) (\d{2,5}) (\d{2,5}) ([A-Za-z0-9 ._-]{1,45})", line)
        if not info:
            raise Unavailable("CAPTURE")
        size = (int(info[2]), int(info[3]))
        await ws.send_json({
            "model": info[4],
            "transport": info[1],
            "macRoute": bridge.route,
            "width": size[0],
            "height": size[1],
        })

        async def frames():
            remote = bridge.route == "jump"
            while True:
                body = await asyncio.wait_for(asyncio.to_thread(read_packet, proc.stdout), 16 if remote else 12)
                await ws.send_bytes(body)
                if remote and len(body) > 1:
                    proc.stdin.write(struct.pack(">BHH", 4, 0, 0))
                    proc.stdin.flush()

        async def inputs():
            armed = pressed = False
            last = (0, 0)
            while True:
                msg = await asyncio.wait_for(ws.receive_text(), 8)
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
                    if not armed or not size or not re.fullmatch(r"[123]:\d{1,5}:\d{1,5}", msg):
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
