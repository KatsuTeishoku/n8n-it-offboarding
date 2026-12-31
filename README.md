# Project 17 — n8n Employee IT Offboarding (`v1.0.0`)

Enterprise-grade **5-system atomic IT offboarding automation** orchestrated by **n8n**, backed by a hardened non-root **FastAPI Revocation & Audit Hub**, an **internal-only PostgreSQL 16** database with an **immutable SHA-256 hash-chained audit ledger**, **SOC 2 / ISO 27001 compliance evidence export (JSON & CSV)**, **per-connector fault injection & selective partial-failure retry**, **HMAC-SHA256 signed SLA watchdog alerts**, a live **Web Control UI**, and a **Grafana** telemetry dashboard.

![n8n Employee IT Offboarding Workflow Architecture](docs/diagrams/n8n-offboard-workflow.svg)

---

## Key Capabilities
- **5-System Atomic Revocation (`WF-01`, `POST /webhook/it-offboard`)**: Supports 3 offboarding profiles (`immediate_termination`, `voluntary_resignation`, `contractor_expiry`), 5 departments (`engineering`, `devops`, `product`, `finance`, `support`), and dual IdPs (`google_workspace`, `entra_id`), revoking access across:
  1. **IdP** — suspend identity, revoke OAuth/refresh tokens, transfer Drive/OneDrive to manager.
  2. **Slack** — deactivate SCIM user and expire active web/mobile sessions.
  3. **GitHub** — remove org/team membership, revoke SSH keys and fine-grained PATs.
  4. **Jira** — reassign open issues to manager and revoke license seat.
  5. **VPN / MDM** — revoke WireGuard/OpenVPN client cert, queue MDM remote lock/wipe + laptop return ticket.
- **Immutable SHA-256 Hash-Chained Audit Ledger**: Every revocation step, selective retry, and compliance export appends to `audit_ledger` under a PostgreSQL transaction advisory lock (`entry_hash = sha256(prev_hash + "|" + canonical_json)`), verifiable live via `GET /api/v1/audit/verify` with read-only dry-run tamper proof (`?simulate_tamper_seq=1`).
- **Idempotent Replay Guard**: SHA-256 key (`employee_id + termination_date + profile`) blocks duplicate HR termination webhooks with `0` duplicate revocations.
- **Fault Injection & Selective Partial-Failure Retry (`WF-02`, `POST /webhook/it-offboard-retry`)**: Transient HTTP `503` failures land in `partial_revoked` (`4/5` revoked, `1/5` failed); `WF-02` retries **only** the failed connector while skipping `4/4` already-revoked systems.
- **SOC 2 / ISO 27001 Compliance Evidence Export**: `GET /api/v1/offboardings/{run_id}/compliance-report?format=json|csv` outputs full revocation evidence plus cryptographic hash-chain proof.
- **SLA Watchdog & HMAC-SHA256 Alert Sink (`WF-03`)**: Monitors hub health and stalled partial runs, emitting constant-time `X-Signature-256` verified alerts.

---

## Prerequisites
Install or verify the following dependencies before running the stack:

| Dependency | Minimum Version | Purpose |
|---|---|---|
| **Windows 11 (64-bit) or Linux** | Win 11 22H2+ / Ubuntu 22.04+ | Host OS (WSL 2 enabled on Windows 11) |
| **Docker Desktop / Docker Engine** | Docker 24+ & Compose v2.20+ | Runs PostgreSQL 16, FastAPI Hub, Grafana, and n8n |
| **PowerShell 7 (`pwsh`)** *(Windows 11)* | 7.4+ | Runs `bootstrap.ps1`, `verify.ps1`, and `PSScriptAnalyzer` |
| **Bash & `curl`** *(Linux / WSL 2)* | Bash 5+ | Runs `bootstrap.sh` and `verify.sh` |
| **Python 3** *(optional for benchmarks/demo)* | 3.11+ (`requests`, `playwright`) | Runs `security-checklist.py`, `benchmark.py`, `scan-secrets.py` |
| **Git** | 2.40+ | Version control and secret-scan tracked-file enumeration |

**Docker images pulled automatically (zero paid API keys required in `mock` mode):**
- `postgres:16-alpine`
- `python:3.12-slim` (builds `offboard-hub:1.0.0`)
- `grafana/grafana-oss:13.0.2`
- `n8nio/n8n:latest` *(standalone profile only)*

---

## Step-by-Step Quickstart on Windows 11 + Docker Desktop + n8n

### Option A — Standalone Mode (Self-Contained n8n on `127.0.0.1:5687`)
1. Open **Docker Desktop** on Windows 11 and confirm the engine is running (WSL 2 backend).
2. Open **PowerShell 7 (`pwsh`)** in the repository root:
   ```powershell
   cd C:\path\to\n8n-it-offboarding
   pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1 -Mode standalone
   ```
3. Open the live interfaces in your browser (all bound strictly to `127.0.0.1`):
   - **Web Control UI:** `http://127.0.0.1:8107/`
   - **Grafana Dashboard:** `http://127.0.0.1:3009/d/offboard-overview` (credentials in `.env`)
   - **Standalone n8n:** `http://127.0.0.1:5687/` (3 workflows auto-imported & published)
4. Run the live verification suite:
   ```powershell
   pwsh -NoProfile -File .\scripts\verify.ps1 -Mode standalone
   ```
5. Tear down cleanly when finished:
   ```powershell
   docker compose --profile standalone down -v
   ```

### Option B — Attach Mode (Reuse Project 1 Self-Hosted n8n at `https://localhost:8443`)
```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1 -Mode attach
```
Import the 3 JSON files from `workflows/` into your existing n8n instance and set `OFFBOARD_API_TOKEN` in n8n's environment.

### Linux / WSL 2 Equivalent
```bash
./scripts/bootstrap.sh standalone
./scripts/verify.sh standalone
python3 scripts/security-checklist.py
python3 scripts/benchmark.py
python3 scripts/scan-secrets.py
```

---

## Quantified Live Verification & Benchmark Results (`v1.0.0`)

All metrics below were measured live on the running Docker stack (full JSON/logs in `benchmarks/`):

| Verification / Benchmark Metric | Measured Result |
|---|---|
| Bash Live Verification (`scripts/verify.sh`) | **18/18 PASS (100%)** |
| PowerShell 7 Live Verification (`scripts/verify.ps1`) | **9/9 PASS (100%)** |
| PowerShell Static Analysis (`PSScriptAnalyzer`) | **0 findings (0 errors, 0 warnings)** |
| Live Security Checklist (`scripts/security-checklist.py`) | **9/9 PASS (100%)** |
| Secret Scan (`scripts/scan-secrets.py`) | **0 secret hits** across all tracked files |
| 5-System Atomic Offboardings (`WF-01`) | **20/20 (100%)** — 100 systems revoked |
| E2E Offboarding Latency (p50 / p95 / mean) | **51.43 ms / 59.52 ms / 51.73 ms** |
| Sustained Offboarding Throughput | **19.30 offboardings/s** |
| Duplicate Webhook Replay Guard | **10/10 blocked** (0 duplicates; p50 **41.78 ms**) |
| Per-Connector Fault-Injection Selective Retry (`WF-02`) | **5/5 recovered** (20/20 healthy skipped, 0 duplicates; p50 **44.86 ms**) |
| SOC 2 / ISO 27001 Compliance Exports (JSON + CSV) | **5/5 verified** (p50 **30.89 ms**) |
| SHA-256 Hash-Chained Audit Ledger | **valid=true (164 entries verified in 10.16 ms)**; dry-run tamper detected at seq 1 |
| SLA Watchdog Outage (`503`) / Recovery (`200`) (`WF-03`) | **54.83 ms / 50.57 ms** |
| Verified HMAC-SHA256 Alerts | **40** |

---

## Hardware Footprint & Operating Cost

| Deployment Mode | Containers | Measured Live RAM | Monthly Cloud Cost |
|---|---|---|---|
| **Standalone Mode** | `offboard-meta-pg`, `it-offboarding-hub`, `offboard-grafana`, `offboard-n8n` | **970.35 MiB** | **PHP 0/mo ($0)** self-hosted |
| **Attach Mode** *(reusing Project 1 n8n)* | `offboard-meta-pg`, `it-offboarding-hub`, `offboard-grafana` | **303.65 MiB** | **PHP 0/mo ($0)** self-hosted |

*Per-container live breakdown (`benchmarks/docker-stats.txt`): `offboard-n8n` ~666.70 MiB, `offboard-grafana` ~209.60 MiB, `it-offboarding-hub` ~59.53 MiB, `offboard-meta-pg` ~34.52 MiB.*

---

## Portfolio Demo & Live Screenshots
- **Demo Video:** [`demo/demo.mp4`](demo/demo.mp4) | **Animated GIF:** [`demo/demo.gif`](demo/demo.gif)
- **Live Screenshots (1280×720):**
  - [`demo/screenshots/control-ui.png`](demo/screenshots/control-ui.png) — Web Control UI with verified SHA-256 chain badge & 5-system matrix
  - [`demo/screenshots/grafana-dashboard.png`](demo/screenshots/grafana-dashboard.png) — Grafana `offboard-overview` telemetry dashboard
  - [`demo/screenshots/n8n-workflow.png`](demo/screenshots/n8n-workflow.png) — Published `WF-01` workflow canvas in n8n

---

## Security, Troubleshooting & Honest Limitations
- **Security & Secrets Checklist:** See [`docs/SECURITY-CHECKLIST.md`](docs/SECURITY-CHECKLIST.md) (9/9 gates verified).
- **Troubleshooting & FAQ:** See [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).
- **Honest Untested Limitations:**
  - All 5 SaaS/IdP connectors (`idp`, `slack`, `github`, `jira`, `vpn_mdm`) were verified in deterministic `CONNECTOR_MODE=mock` mode; live production calls against paid Google Workspace, Microsoft Entra ID, Slack SCIM, GitHub Enterprise, Jira Cloud, and MDM tenants were not executed because no live enterprise tenant credentials are attached to this sandbox.
  - `bootstrap.ps1` and `verify.ps1` were verified live on Linux PowerShell 7 (`pwsh`) with 0 `PSScriptAnalyzer` findings; native Windows 11 Docker Desktop execution was not run directly on a Windows host in this build environment.
  - The SHA-256 hash chain protects against post-hoc row tampering within PostgreSQL, but production deployments should also ship periodic ledger head hashes to an external WORM store (e.g., S3 Object Lock) to defeat full-database replacement by a compromised DBA.

---

## Versioning & License
- **Current Version:** `v1.0.0` — see [`CHANGELOG.md`](CHANGELOG.md).
- **License:** MIT — see [`LICENSE`](LICENSE).
