"""Run one scheduler independently of the API (LAB_SCHEDULER=external)."""

import signal
from ..storage import bootstrap
from .scheduler import loop, recover, stop_event

if __name__ == "__main__":
    bootstrap()
    recover()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop_event.set())
    loop()
