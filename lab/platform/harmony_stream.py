"""Run over the Mac SSH pipe, sharing check_target and run from harmony_capture.

Uses the existing hmdriver2 1.1.0 UI test agent, not an installed Mac service.
Only a per-viewer HDC forwarding rule is created. Video is never written to disk.
"""
from collections import deque
from datetime import datetime
import contextlib
import json
import os
import re
import select
import socket
import struct
import subprocess
import sys
import threading
import time

if __name__ != "__main__":
    from .harmony_capture import check_target, connected, paired_usb, run

AGENT_HASH = "950df1c67e0e611808c05a6f85589e93488278a5e4e20b6573665b247fe2da27"


def rpc(sock, method, api, args):
    envelope = dict(module="com.ohos.devicetest.hypiumApiHelper", method=method,
                    params=dict(api=api, args=args), request_id=datetime.now().strftime("%Y%m%d%H%M%S%f"))
    sock.sendall(json.dumps(envelope, separators=(",", ":")).encode() + b"\n")


@contextlib.contextmanager
def forward(device):
    with socket.socket() as tmp:
        tmp.bind(("127.0.0.1", 0))
        addr = tmp.getsockname()
    links = (f"tcp:{addr[1]}", "tcp:8012")
    result = run(*device, "fport", *links)
    if result.strip().lower() != b"forwardport result:ok":
        raise OSError
    try:
        yield addr
    finally:
        run(*device, "fport", "rm", *links)


def packet(data):
    sys.stdout.buffer.write(struct.pack(">I", len(data)) + data)
    sys.stdout.buffer.flush()


def touch(sock, stage, x, y):
    rpc(sock, "Gestures", ("", "touchDown", "touchMove", "touchUp")[stage], {"x": x, "y": y})


def enqueue(queue, event):
    # A slow wireless link should skip obsolete drag coordinates, never taps or releases.
    if event[0] == 2 and queue and queue[-1][0] == 2:
        queue[-1] = event
    elif len(queue) < 8:
        queue.append(event)
    else:
        raise ValueError


def needs_reconnect(device, transport, pin):
    hdc, _, current = device
    routes = connected(hdc)
    if routes.get(current) != transport:
        return True
    return transport == "TCP" and bool(paired_usb(hdc, routes, pin))


def watch_route(device, transport, pin, done, reconnect):
    # Keep HDC discovery off the frame and touch loop. The next connection
    # checks the phone identity again and always starts in view-only mode.
    while not done.wait(3):
        try:
            if needs_reconnect(device, transport, pin):
                reconnect.set()
                return
        except (OSError, subprocess.SubprocessError):
            continue


class FrameWindow:
    """On the slower Mac route, keep one frame in transit and just the newest waiting frame."""
    def __init__(self, remote):
        self.remote = remote
        self.busy = False
        self.latest = None

    def receive(self, frame):
        if self.remote:
            self.latest = frame
        else:
            packet(frame)

    def flush(self):
        if self.latest is not None and not self.busy:
            packet(self.latest)
            self.latest = None
            self.busy = True


def pump(video, control, model, transport, reconnect):
    rpc(video, "Captures", "startCaptureScreen", {"options": {"scale": globals().get("LIVE_SCALE", .25)}})
    buf = bytearray()
    while len(buf) < 4096 and b"}" not in buf:
        piece = video.recv(4096)
        if not piece:
            raise EOFError
        buf.extend(piece)
    end = buf.index(b"}") + 1
    if json.loads(buf[:end]).get("result") is not True:
        raise OSError
    del buf[:end]
    down = requested = False
    queued = deque()
    pending = 0
    sent = 0
    reply = bytearray()
    window = FrameWindow(globals().get("REMOTE_RELAY", False))
    x = y = 0
    try:
        print("LIVE", transport, model, flush=True)
        event = bytearray()
        last = time.monotonic()
        while time.monotonic() - last < 7:
            if reconnect.is_set() and not (requested or pending or queued):
                return
            ready = select.select([video, control, 0], [], [], 1)[0]
            if pending and time.monotonic() - sent > 2:
                raise OSError
            if control in ready:
                part = control.recv(2048)
                if not part or not pending:
                    raise OSError
                reply.extend(part)
                if len(reply) > 2048:
                    raise ValueError
                if reply.rstrip().endswith(b"}"):
                    response = json.loads(reply)
                    if "result" not in response or response.get("exception"):
                        raise OSError
                    packet(bytes([pending]))
                    pending = 0
                    reply.clear()
            if 0 in ready:
                part = os.read(0, 4096)
                if not part:
                    return
                event.extend(part)
                last = time.monotonic()
                while len(event) >= 5:
                    stage, px, py = struct.unpack(">BHH", event[:5])
                    del event[:5]
                    if stage == 0:
                        packet(b"")
                        continue
                    if stage == 4 and window.remote and not px and not py:
                        window.busy = False
                        continue
                    if stage > 3 or (stage == 1) == requested or max(px, py) > 4095:
                        raise ValueError
                    requested = stage != 3
                    enqueue(queued, (stage, px, py))
            if not pending and queued:
                pending, x, y = queued.popleft()
                sent = time.monotonic()
                touch(control, pending, x, y)
                down = pending != 3
            if video in ready:
                part = video.recv(262144)
                if not part:
                    return
                buf.extend(part)
            while (end := buf.find(b"\xff\xd9")) >= 0:
                start = buf.find(b"\xff\xd8")
                if 0 <= start < end:
                    window.receive(buf[start:end+2])
                del buf[:end+2]
            window.flush()
            if len(buf) > 3000000:
                raise ValueError
    finally:
        if down:
            with contextlib.suppress(OSError):
                touch(control, 3, x, y)
        with contextlib.suppress(OSError):
            rpc(video, "Captures", "stopCaptureScreen", [])
            time.sleep(.08)


def relay():
    pin, target = sys.stdin.buffer.readline(230).decode().strip().split(" ")
    device, transport = check_target(os.path.expanduser("~/.local/bin/hdc"), target, pin)
    model = run(*device, "shell", "param", "get", "const.product.model").decode().strip()
    if not re.fullmatch(r"[A-Za-z0-9 ._-]{1,45}", model):
        model = "HarmonyOS"
    if not run(*device, "shell", "sha256sum", "/data/local/tmp/agent.so").startswith(AGENT_HASH.encode()):
        raise OSError
    # Only start the already-provisioned test helper if it is not running.
    state = run(*device, "shell", "ps -A -o ARGS | grep '^uitest start-daemon singleness$'")
    if b"singleness" not in state:
        run(*device, "shell", "uitest", "start-daemon", "singleness")
        time.sleep(.6)
    with forward(device) as addr:
        with socket.create_connection(addr, 3) as video, socket.create_connection(addr, 2) as control:
            control.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            done, reconnect = threading.Event(), threading.Event()
            threading.Thread(target=watch_route, args=(device, transport, pin, done, reconnect),
                             daemon=True).start()
            try:
                pump(video, control, model, transport, reconnect)
            finally:
                done.set()


if __name__ == "__main__":
    try:
        relay()
    except LookupError:
        print("MISSING", flush=True)
    except (OSError, EOFError, ValueError, subprocess.SubprocessError):
        print("CAPTURE", flush=True)
