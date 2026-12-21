# AI Device Lab

An open-source, multi-process QA workbench designed to orchestrate **simulated mobile viewports**, **dual-model AI planning & review** (GPT + Gemini CLI adapters), **content-addressed Ed25519 artifact verification**, and **on-demand live HarmonyOS device preview & touch control**.

> **Status & Honesty Boundary (v0.1.0)**  
> This release cleanly separates the reusable framework from any private business rules or internal infrastructure.  
> - ✅ **Working today**: 7-service local workbench, SQLite migrations & lease/heartbeat/idempotent-receipt node protocol, Ed25519 signed artifact downloads, built-in **PromoCart Checkout Demo** (clean vs. seeded pricing bug), **Antigravity (`agy`) CLI planner & independent blind reviewer** (multi-round follow-up with strict schema + receipt checks and zero silent fallback), dynamic multi-device pool (with mDNS/serial deduplication) + zero-LLM `lab/host_agent`, HTML report export, and config-driven **HarmonyOS** (`hdc` + `uitest_agent`) & **Android** (`adb` + `scrcpy-server` + `ffmpeg` + `input motionevent`) live preview & touch control.  
> - 🚧 **On the roadmap (fail-closed today)**: Automated AI execution on physical **HarmonyOS**, **Android (`adb` + `scrcpy`)**, and **iOS (`WebDriverAgent` / `XCUITest`)** devices, dynamic multi-device USB Hub pooling, and unattended overnight scheduling. All physical adapters in `lab/agent/adapters.py` intentionally fail closed (`not-commissioned`) until real hardware is attached and verified.

## Quick Start (Windows / Python 3.12+)

```powershell
# 1. Build the Vue 3 web UI
npm install
npm run build

# 2. Launch the 7 local services and open the workbench
.\start.cmd open

# Check status / stop
.\start.cmd status
.\stop.cmd
```

Manual run (without `start.cmd`):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium --only-shell
.venv\Scripts\python -m pytest -q
```

## Built-in Demo: Clean vs. Seeded Bug

The repository ships with **PromoCart Checkout Demo** (`harness/demo.html`), a completely synthetic mobile checkout page:
- **PromoCart v1 (Clean)** (`demo-v1`): free split-pay orders stay `0.00` for both participants.
- **PromoCart v1 (Seeded Bug)** (`demo-v1-bug`): reproduces a classic free-item fallback bug where the partner quote displays `98.00` instead of `0.00`, letting you verify end-to-end evidence capture, independent backend readback, and HTML report generation offline.

## Optional: Remote HarmonyOS Live Preview

Copy `config/harmony-preview.example.json` to `var/platform/harmony-preview.json` and fill in your own SSH config path, host aliases, target wireless address, and SHA-256 digest of the device UDID (`var/` is gitignored and never committed).

The preview channel supports:
- Automatic **LAN direct → jump relay** SSH route failover before launching any phone command.
- **USB-first → wireless TCP** device selection with mandatory device identity matching.
- Read-only screen view by default, with explicit toggle for mouse click / drag / wheel control.
- Complete isolation from automated test leases (never injects preview frames into test reports).

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the service layout, lease/receipt invariants, security boundaries, and extension guide for plugging in private app targets.

## Security & Configuration

- Never commit `var/`, `.env*`, SSH configs, device identifiers, signing keys, or private business rules.
- Copy `.env.example` when overriding ports, storage roots, or model CLI paths.
- Physical device drivers remain strictly fail-closed until commissioned.
