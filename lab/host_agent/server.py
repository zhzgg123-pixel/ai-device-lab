"""Loopback-only HTTP host device agent (Python stdlib, zero LLM dependencies).

Run on the machine connected to the USB Hub (e.g., Mac mini) and reach it from the
control plane over an SSH local port forward (`ssh -L 17700:127.0.0.1:17700 ...`).
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .discovery import probe_host_devices
from .protocol import (
    ConflictError,
    ControlRegistry,
    DeviceNotFoundError,
    NotCommissionedError,
    UnauthorizedError,
)


def make_handler(
    registry: ControlRegistry,
    *,
    node_id: str,
    token: str = "",
    discover_fn: Callable[[], tuple[dict[str, str | None], list[dict]]] | None = None,
    input_fn: Callable[[str, dict], dict] | None = None,
):
    discover = discover_fn or (lambda: probe_host_devices(node_id=node_id))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send(self, code: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not token:
                return True
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got, f"Bearer {token}")

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            if length > 65536:
                raise ValueError("Payload too large")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON object expected")
            return data

        def _sync(self):
            tools, devices = discover()
            registry.sync_inventory(devices)
            return tools

        def _handle_error(self, exc: Exception):
            if isinstance(exc, ConflictError):
                self._send(409, {"error": str(exc)})
            elif isinstance(exc, UnauthorizedError):
                self._send(403, {"error": str(exc)})
            elif isinstance(exc, DeviceNotFoundError):
                self._send(404, {"error": str(exc)})
            elif isinstance(exc, NotCommissionedError):
                self._send(501, {"error": str(exc)})
            elif isinstance(exc, (ValueError, KeyError)):
                self._send(422, {"error": str(exc)})
            else:
                self._send(500, {"error": "Internal agent error"})

        def do_GET(self):
            if self.path == "/health":
                tools = self._sync()
                self._send(200, {
                    "ok": True,
                    "service": "host-agent",
                    "node": node_id,
                    "llmEnabled": False,
                    "tools": {k: bool(v) for k, v in tools.items()},
                })
                return
            if not self._check_auth():
                self._send(401, {"error": "Unauthorized"})
                return
            try:
                if self.path == "/v1/devices":
                    tools = self._sync()
                    self._send(200, {
                        "node": node_id,
                        "tools": {k: bool(v) for k, v in tools.items()},
                        "devices": registry.list_devices(),
                    })
                    return
                m = re.fullmatch(r"/v1/devices/([a-z]+-[a-f0-9]{4,32})/viewer", self.path)
                if m:
                    self._sync()
                    self._send(200, registry.get_viewer(m[1]))
                    return
                self._send(404, {"error": "Not found"})
            except Exception as exc:
                self._handle_error(exc)

        def do_POST(self):
            if not self._check_auth():
                self._send(401, {"error": "Unauthorized"})
                return
            try:
                body = self._read_json()
                m = re.fullmatch(r"/v1/devices/([a-z]+-[a-f0-9]{4,32})/(lease|manual|input)", self.path)
                if not m:
                    self._send(404, {"error": "Not found"})
                    return
                did, op = m[1], m[2]
                self._sync()
                if op == "lease":
                    res = registry.acquire_lease(
                        did,
                        owner=str(body.get("owner", "job")),
                        ttl=body.get("ttl"),
                        expected_identity=str(body.get("expectedIdentity", "")),
                    )
                    self._send(200, res)
                    return
                if op == "manual":
                    res = registry.set_manual(
                        did,
                        action=str(body.get("action", "")),
                        owner=str(body.get("owner", "")),
                        ttl=body.get("ttl"),
                    )
                    self._send(200, res)
                    return
                # op == "input"
                registry.authorize_input(
                    did,
                    owner=str(body.get("owner", "")),
                    lease_token=str(body.get("leaseToken", "")),
                )
                if input_fn is None:
                    raise NotCommissionedError(
                        "Device input driver is not commissioned on this host yet"
                    )
                self._send(200, input_fn(did, body))
            except Exception as exc:
                self._handle_error(exc)

        def do_DELETE(self):
            if not self._check_auth():
                self._send(401, {"error": "Unauthorized"})
                return
            try:
                m = re.fullmatch(r"/v1/devices/([a-z]+-[a-f0-9]{4,32})/lease", self.path)
                if not m:
                    self._send(404, {"error": "Not found"})
                    return
                lease_token = self.headers.get("X-Lease-Token", "")
                res = registry.release_lease(m[1], lease_token)
                self._send(200, res)
            except Exception as exc:
                self._handle_error(exc)

    return Handler


def create_server(
    host: str = "127.0.0.1",
    port: int = 17700,
    *,
    node_id: str = "mac-mini-01",
    token: str = "",
    registry: ControlRegistry | None = None,
    discover_fn=None,
    input_fn=None,
) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Host agent must bind strictly to loopback (use SSH port forwarding for remote access)")
    reg = registry or ControlRegistry()
    handler = make_handler(reg, node_id=node_id, token=token, discover_fn=discover_fn, input_fn=input_fn)
    return ThreadingHTTPServer((host, port), handler)


def main():
    parser = argparse.ArgumentParser(description="AI Device Lab lightweight host device agent (loopback only)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("LAB_HOST_AGENT_PORT", "17700")))
    parser.add_argument("--node-id", default=os.getenv("LAB_NODE_ID", "mac-mini-01"))
    args = parser.parse_args()
    token = os.getenv("LAB_HOST_AGENT_TOKEN", "")
    server = create_server(host=args.host, port=args.port, node_id=args.node_id, token=token)
    print(f"Host agent listening on http://{args.host}:{args.port} (node={args.node_id}, llm=disabled)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
