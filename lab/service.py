"""Single process entry. All services bind to loopback unless explicitly provisioned."""

import os, sys, uvicorn, importlib
from fastapi import Request
from .settings import require
from .settings import OFFSETS, PORT, DEVICES, PROFILE, ROLES


def main():
    key = sys.argv[1]
    if key not in ROLES[PROFILE]:
        raise SystemExit("Unknown service")
    if key in DEVICES:
        os.environ["LAB_DEVICE"] = key
    module = {"node": "agent.node", "platform": "platform.api"}.get(
        key, "agent.device" if key in DEVICES else key
    )
    app = importlib.import_module("lab." + module).app
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=os.environ.get("LAB_BIND", "127.0.0.1"),
            port=PORT + OFFSETS[key],
            log_level="warning",
            access_log=False,
            proxy_headers=False,
            server_header=False,
        )
    )

    @app.post("/_local/stop")
    def stop(request: Request):
        require(request, "control")
        server.should_exit = True
        return {"stopping": key}

    @app.get("/_local/identity")
    def identify(request: Request):
        require(request, "control")
        return {"service": key, "process": os.getpid(), "parent": os.getppid()}

    server.run()


if __name__ == "__main__":
    main()
