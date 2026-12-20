"""Gemini multimodal via Antigravity CLI's built-in stdio server. No IDE, files or tools."""

import json, queue, subprocess, threading, time
from pathlib import Path
from .runtime import FLAGS, agy_path, child_env
from .codex_io import ModelError


class Client:
    def __init__(self, cwd, timeout=140, cancel=None):
        self.start = time.monotonic()
        self.timeout = timeout
        self.cancel = cancel
        self.work = Path(cwd).resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.p = subprocess.Popen(
            [agy_path(), "acp", "--disable-telemetry"],
            cwd=self.work,
            env=child_env(),
            creationflags=FLAGS,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.inbox = queue.Queue()
        self.seq = 0
        self.body = []
        self.updates = set()
        self.usage = {}
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.p.stdout:
                try:
                    self.inbox.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self.inbox.put(None)

    def send(self, **data):
        self.p.stdin.write((json.dumps({"jsonrpc": "2.0", **data}, ensure_ascii=False) + "\n").encode())
        self.p.stdin.flush()

    def req(self, method, **params):
        self.seq += 1
        self.send(id=self.seq, method=method, params=params)
        while True:
            if self.cancel and self.cancel():
                raise ModelError("调用已取消", kind="cancelled")
            if time.monotonic() - self.start > self.timeout:
                raise ModelError("agy 图片复核超时", kind="timeout")
            try:
                ev = self.inbox.get(timeout=0.25)
            except queue.Empty:
                continue
            if ev is None:
                raise ModelError("agy 接口中断", kind="interrupted")
            if "id" in ev and "method" in ev:
                if ev["method"] == "session/request_permission":
                    self.send(id=ev["id"], result={"outcome": {"outcome": "cancelled"}})
                else:
                    self.send(id=ev["id"], error={"code": -32601, "message": "disabled"})
                raise ModelError("图片复核请求额外操作，已停止", kind="policy")
            if ev.get("id") == self.seq:
                if ev.get("error"):
                    raise ModelError(
                        "agy 无法处理 " + method + "（" + str(ev["error"].get("code")) + "）",
                        kind="protocol",
                    )
                return ev.get("result") or {}
            if ev.get("method") == "session/update":
                up = ev["params"]["update"]
                typ = up.get("sessionUpdate", "")
                self.updates.add(typ)
                if typ in ("tool_call", "tool_call_update"):
                    raise ModelError("拒绝图片复核中的工具调用", kind="policy")
                if typ == "agent_message_chunk":
                    self.body.append(up.get("content", {}).get("text", ""))
                if typ in ("token_usage", "usage_update"):
                    self.usage = up.get("usage", up)

    def start_session(self):
        init = self.req(
            "initialize",
            protocolVersion=1,
            clientCapabilities={"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            clientInfo={"name": "lab-acceptance", "version": "0.1.0"},
        )
        caps = init.get("agentCapabilities", {})
        self.can_image = caps.get("promptCapabilities", {}).get("image", False)
        self.session = self.req("session/new", cwd=str(self.work), mcpServers=[])
        return caps, self.session

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()
            self.p.wait(timeout=3)
        self.reader.join(2)
        self.p.stdout.close()
