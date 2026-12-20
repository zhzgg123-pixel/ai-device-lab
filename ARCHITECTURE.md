# Architecture Overview

## Service Topology

All services bind to `127.0.0.1` by default and authenticate via per-service bearer tokens stored under `var/secrets/` (gitignored):

| Service | Default Port | Responsibility |
| --- | ---: | --- |
| `platform` | `17640` | Vue 3 workbench, FastAPI API, SQLite state, scheduler, report exporter, optional HarmonyOS preview WS |
| `ci` | `17641` | Read-only content-addressed artifact server with HTTP byte-range resume |
| `node` | `17642` | Pull-based execution agent: heartbeat, exclusive lease, verified download, evidence upload, durable ack |
| `android` | `17643` | Simulated Chromium mobile viewport (`393×852`) |
| `harmony` | `17644` | Simulated Chromium mobile viewport (`375×812`) |
| `ios` | `17645` | Simulated Chromium mobile viewport (`390×844`) |
| `fixture` | `17646` | Isolated demo API + independent readback store |

## Core Invariants

1. **Simulation vs. Physical Truth**: Simulated browser viewports are always tagged `simulated: true`. Physical drivers (`lab/agent/adapters.py`) expose probe state and refuse execution until commissioned.
2. **Idempotent Evidence Delivery**: Pull nodes upload SHA-256-verified artifacts, wait for a central checksum receipt, and only delete local staging files after receipt confirmation.
3. **Rule Snapshot Pinning**: Every dispatched job freezes the rule fingerprint. If the rule mutates mid-run, the result is marked `INCONCLUSIVE` rather than silently regraded.
4. **No Silent Model Fallback**: `lab/ai/routes.py` permits only explicit GPT (local Codex desktop runtime) or Gemini (`agy` CLI) models matching policy, and rejects mismatched model receipts.
5. **Strict Device Preview Isolation**: `lab/platform/harmony_preview.py` reads all SSH/device parameters from `var/platform/harmony-preview.json` (never hardcoded), authenticates the SSH route before sending any script, checks `udid_sha256`, and enforces single-viewer loopback-only admin access.

## Extending With a Private App Plugin

Keep company/private business rules, frozen UI fragments, signing configs, and device inventories outside this repository:
- Supply custom `LAB_DATA` / `var/platform/harmony-preview.json` / `LAB_ANDROID_TOOLS` / `LAB_STAGING_API_ORIGINS` via environment or local config files.
- Register new scenarios via `lab/cases.py` (or future plugin loader) and matching isolated fixtures.

## Roadmap

- **Phase 1**: Dynamic multi-device USB Hub pool (replace fixed 3-slot IDs with node-scoped device IDs while keeping browser slots separate).
- **Phase 2**: Lightweight resident Mac mini Device Agent + HarmonyOS AI autonomous execution loop (read-only live fan-out while jobs run; manual takeover requires pausing first).
- **Phase 3**: Android (`adb` + `scrcpy`) and iOS (`WebDriverAgent` / `XCUITest`) physical adapters + CI build ingestion.
- **Phase 4**: Unattended overnight queue orchestration and multi-device cooperative tests.
