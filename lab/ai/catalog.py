"""Read client metadata without printing account identifiers, credentials or config content."""

import subprocess, json, threading
from pathlib import Path
from lab.ai.runtime import codex_path, child_env, version, FLAGS
from lab.ai.codex_io import runtime_args
from lab.settings import VAR


def inspect(path):
    p = subprocess.Popen(
        runtime_args(path),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=child_env(),
        creationflags=FLAGS,
        cwd=VAR / "isolated",
    )
    # Bound startup metadata reads even when a desktop update stalls stdio.
    timer = threading.Timer(24, lambda: p.kill() if p.poll() is None else None)
    timer.daemon = True
    timer.start()

    def send(**data):
        p.stdin.write(json.dumps(data).encode() + b"\n")
        p.stdin.flush()

    def req(idx, method, **params):
        send(id=idx, method=method, params=params)
        for line in p.stdout:
            d = json.loads(line)
            if d.get("id") == idx:
                if "error" in d:
                    raise RuntimeError(method + " " + str(d["error"].get("code")))
                return d.get("result", {})
        raise RuntimeError("客户端已退出")

    try:
        startup = req(1, "initialize", clientInfo={"name": "lab-acceptance", "version": "0.1.0"})
        send(method="initialized", params={})
        a = req(2, "account/read", refreshToken=False).get("account") or {}
        result = {
            "version": version(path),
            "accountType": a.get("type"),
            "plan": a.get("planType"),
            "source": "desktop" if Path(path) == Path(codex_path()) else "PATH",
            "sameHome": Path(startup.get("codexHome", "")).resolve() == (Path.home() / ".codex").resolve(),
        }
        layers = req(3, "config/read", includeLayers=True)
        result["configuration"] = {
            k: v
            for k, v in layers.get("config", {}).items()
            if k in ["profile", "model", "model_reasoning_effort", "model_provider"]
        }
        result["layerTypes"] = [layer.get("name", {}).get("type") for layer in (layers.get("layers") or [])]
        result["models"] = [
            {k: v for k, v in m.items() if k in ["id", "isDefault", "inputModalities"]}
            for m in req(4, "model/list", limit=100, includeHidden=False).get("data", [])
            if m["id"].startswith("gpt-")
        ]
        return result, a.get("email")
    finally:
        timer.cancel()
        try:
            p.stdin.close()
            p.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait(timeout=3)
        p.stdout.close()
