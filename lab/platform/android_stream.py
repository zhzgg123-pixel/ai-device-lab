"""Run over the Mac SSH pipe alongside android_capture.py.

Uses scrcpy-server (H.264) -> ffmpeg (MJPEG) for low-latency live streaming, and a
persistent `adb shell` pipe running `input motionevent` for responsive touch control.
"""

from collections import deque
import contextlib
import os
import re
import secrets
import select
import socket
import struct
import subprocess
import sys
import threading
import time

if __name__ != "__main__":
    from .android_capture import check_adb_target, connected_adb, find_tool, paired_usb_adb, run, screen_size


def packet(data):
    sys.stdout.buffer.write(struct.pack(">I", len(data)) + data)
    sys.stdout.buffer.flush()


def enqueue(queue, event):
    if event[0] == 2 and queue and queue[-1][0] == 2:
        queue[-1] = event
    elif len(queue) < 16:
        queue.append(event)
    else:
        raise ValueError


class FrameWindow:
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


def recvn(sock, n):
    buf = bytearray()
    while len(buf) < n:
        ch = sock.recv(n - len(buf))
        if not ch:
            raise EOFError
        buf.extend(ch)
    return bytes(buf)


def find_scrcpy_server(scrcpy_bin):
    real = os.path.realpath(scrcpy_bin)
    cand = os.path.join(os.path.dirname(real), "scrcpy-server")
    return cand if os.path.isfile(cand) else ""


def scrcpy_version(scrcpy_bin):
    try:
        out = run(scrcpy_bin, "--version", timeout=4).decode(errors="replace")
        m = re.search(r"\bscrcpy\s+([0-9][0-9.]+)", out)
        return m[1] if m else "5.1"
    except (OSError, subprocess.SubprocessError):
        return "5.1"


def parse_video_header(video):
    first12 = recvn(video, 12)
    codec = first12[:4]
    if codec == b"h264":
        # scrcpy 5.x sends a 16-byte video header: codec(4) + flags(4) + width(4) + height(4).
        # Older 3.x/4.x sends 12 bytes: codec(4) + width(4) + height(4).
        maybe_flags = struct.unpack(">I", first12[4:8])[0]
        if maybe_flags & 0x80000000:
            tail4 = recvn(video, 4)
            w, h = struct.unpack(">II", first12[8:12] + tail4)
        else:
            w, h = struct.unpack(">II", first12[4:12])
        return w, h
    raise OSError(f"Unsupported codec header: {codec!r}")


def watch_route(adb, key, transport, pin, done, reconnect):
    while not done.wait(3):
        try:
            routes = connected_adb(adb)
            if routes.get(key) != transport:
                reconnect.set()
                return
            if transport == "TCP" and paired_usb_adb(adb, routes, pin):
                reconnect.set()
                return
        except (OSError, subprocess.SubprocessError):
            continue


def pump(device, adb, key, transport, model, w_phys, h_phys, video, ff, reconnect):
    shell = subprocess.Popen(
        [*device, "shell"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    window = FrameWindow(globals().get("REMOTE_RELAY", False))
    down = False
    last_xy = (0, 0)
    queued = deque()
    jpeg_buf = bytearray()
    cmd_buf = bytearray()
    in_buf = bytearray()
    expected_frame = None
    last_seen = time.monotonic()

    def send_touch(stage, px, py):
        nonlocal down, last_xy
        verb = {1: "DOWN", 2: "MOVE", 3: "UP"}[stage]
        shell.stdin.write(f"input motionevent {verb} {px} {py}\n".encode("ascii"))
        shell.stdin.flush()
        down = stage != 3
        last_xy = (px, py)

    def feed_h264(chunk):
        if not chunk:
            return
        ff.stdin.write(chunk)
        ff.stdin.flush()

    def drain_jpegs():
        while True:
            end = jpeg_buf.find(b"\xff\xd9")
            if end < 0:
                break
            start = jpeg_buf.find(b"\xff\xd8")
            if 0 <= start < end:
                window.receive(bytes(jpeg_buf[start : end + 2]))
            del jpeg_buf[: end + 2]
        window.flush()

    try:
        print(f"LIVE {transport} {w_phys} {h_phys} {model}", flush=True)
        video.setblocking(False)
        while time.monotonic() - last_seen < 12:
            if reconnect.is_set() and not down and not queued:
                return
            ready = select.select([video, ff.stdout, 0], [], [], 0.25)[0]
            if 0 in ready:
                part = os.read(0, 4096)
                if not part:
                    return
                cmd_buf.extend(part)
                last_seen = time.monotonic()
                while len(cmd_buf) >= 5:
                    stage, px, py = struct.unpack(">BHH", cmd_buf[:5])
                    del cmd_buf[:5]
                    if stage == 0:
                        packet(b"")
                        continue
                    if stage == 4 and window.remote and not px and not py:
                        window.busy = False
                        continue
                    if stage > 3 or max(px, py) > 6000:
                        raise ValueError
                    enqueue(queued, (stage, px, py))
            while queued:
                st, px, py = queued.popleft()
                send_touch(st, px, py)
                packet(bytes([st]))
            if ff.stdout in ready:
                chunk = os.read(ff.stdout.fileno(), 131072)
                if not chunk:
                    return
                jpeg_buf.extend(chunk)
                drain_jpegs()
            if video in ready:
                try:
                    data = video.recv(131072)
                    if not data:
                        return
                    in_buf.extend(data)
                except BlockingIOError:
                    pass
                while True:
                    if expected_frame is None:
                        if len(in_buf) < 12:
                            break
                        _, expected_frame = struct.unpack(">QI", in_buf[:12])
                        del in_buf[:12]
                        if expected_frame > 8_000_000:
                            raise ValueError
                    if len(in_buf) < expected_frame:
                        break
                    payload = bytes(in_buf[:expected_frame])
                    del in_buf[:expected_frame]
                    expected_frame = None
                    feed_h264(payload)
            if len(jpeg_buf) > 4_000_000:
                raise ValueError
    finally:
        if down:
            with contextlib.suppress(OSError):
                send_touch(3, *last_xy)
        with contextlib.suppress(OSError):
            shell.stdin.close()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            shell.terminate()
            shell.wait(timeout=2)


def relay():
    pin, target = sys.stdin.buffer.readline(230).decode().strip().split(" ")
    adb = find_tool("adb")
    scrcpy = find_tool("scrcpy")
    ffmpeg = find_tool("ffmpeg")
    if not adb or not scrcpy or not ffmpeg:
        print("TOOL", flush=True)
        return
    sc_srv = find_scrcpy_server(scrcpy)
    if not sc_srv:
        print("TOOL", flush=True)
        return

    device, key, transport = check_adb_target(adb, target, pin)
    w_phys, h_phys = screen_size(device)
    model = run(*device, "shell", "getprop", "ro.product.model", timeout=4).decode(errors="replace").strip()
    if not re.fullmatch(r"[a-zA-Z0-9 ._-]{1,45}", model):
        model = "Android"

    remote_jar = "/data/local/tmp/device-lab-scrcpy.jar"
    run(*device, "push", sc_srv, remote_jar, timeout=15)

    with socket.socket() as tmp:
        tmp.bind(("127.0.0.1", 0))
        lport = tmp.getsockname()[1]

    # scrcpy expects a non-negative signed 31-bit hex scid (00000000..7ffffffe).
    scid = f"{secrets.randbelow(0x7FFFFFFF):08x}"
    fwd_args = (f"tcp:{lport}", f"localabstract:scrcpy_{scid}")
    run(*device, "forward", *fwd_args, timeout=6)
    max_size = str(globals().get("LIVE_MAX_SIZE", 720))
    max_fps = str(globals().get("LIVE_MAX_FPS", 15))
    jpeg_q = str(globals().get("LIVE_JPEG_Q", 6))
    ver = scrcpy_version(scrcpy)

    srv = subprocess.Popen(
        [
            *device, "shell",
            f"CLASSPATH={remote_jar}", "app_process", "/",
            "com.genymobile.scrcpy.Server", ver,
            f"scid={scid}", "log_level=warn", "audio=false",
            f"max_size={max_size}", f"max_fps={max_fps}",
            "video_bit_rate=1800000", "tunnel_forward=true",
            "send_device_meta=true", "send_frame_meta=true",
            "send_dummy_byte=true", "control=true",
        ],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ff = subprocess.Popen(
        [
            ffmpeg, "-loglevel", "error",
            "-probesize", "65536", "-analyzeduration", "100000",
            "-f", "h264", "-i", "pipe:0",
            "-vf", "format=yuvj420p", "-strict", "unofficial",
            "-flush_packets", "1",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", jpeg_q, "pipe:1",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    video = None
    ctrl = None
    done, reconnect = threading.Event(), threading.Event()
    try:
        for _ in range(30):
            time.sleep(0.1)
            try:
                sk = socket.create_connection(("127.0.0.1", lport), timeout=0.5)
                if sk.recv(1) == b"\x00":
                    video = sk
                    break
                sk.close()
            except OSError:
                pass
        if not video:
            raise OSError("scrcpy server did not open video socket")
        # scrcpy 5.x requires an open control socket for continuous frame delivery on some devices.
        ctrl = socket.create_connection(("127.0.0.1", lport), timeout=2)
        video.settimeout(5.0)
        recvn(video, 64)  # device name metadata
        parse_video_header(video)
        threading.Thread(
            target=watch_route, args=(adb, key, transport, pin, done, reconnect), daemon=True
        ).start()
        pump(device, adb, key, transport, model, w_phys, h_phys, video, ff, reconnect)
    finally:
        done.set()
        if ctrl:
            with contextlib.suppress(OSError):
                ctrl.close()
        if video:
            with contextlib.suppress(OSError):
                video.close()
        with contextlib.suppress(OSError):
            ff.stdin.close()
        with contextlib.suppress(OSError):
            ff.terminate()
            try:
                ff.wait(timeout=2)
            except subprocess.TimeoutExpired:
                ff.kill()
                ff.wait(timeout=2)
        with contextlib.suppress(OSError):
            srv.terminate()
            try:
                srv.wait(timeout=2)
            except subprocess.TimeoutExpired:
                srv.kill()
                srv.wait(timeout=2)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(*device, "forward", "--remove", f"tcp:{lport}", timeout=4)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(*device, "shell", "rm", "-f", remote_jar, timeout=4)


if __name__ == "__main__":
    try:
        relay()
    except LookupError:
        print("MISSING", flush=True)
    except (OSError, EOFError, ValueError, subprocess.SubprocessError):
        print("CAPTURE", flush=True)
