# Changelog

All notable changes to **n8n Employee IT Offboarding** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-22

### Fixed (2026-12-23)
- Redrew the architecture diagrams so text stays inside its boxes and connector lines no longer cut through them. The deck and PDF report use the corrected versions.
- `bootstrap.sh` and `bootstrap.ps1` now wait for `/healthz/readiness`, so the import and owner setup no longer race the first n8n database migration.
- Added `.gitattributes` so Windows clones keep LF line endings in the shell scripts.
- The `bootstrap.ps1` changes are syntax-checked only, because PowerShell 7 is not installed on this PC.

### Verified on Windows 11 (2026-12-23)
- `verify.sh` passed 18/18 from a fresh standalone setup (n8n 3.5.8, Docker Desktop, mock data): `benchmarks/verify-windows-standalone-2026-12-23-0111.txt`.

### Added
- **5-System Atomic Revocation Engine (`WF-01`, `POST /webhook/it-offboard`)**: Revokes access across IdP (Google Workspace / Microsoft Entra ID), Slack, GitHub, Jira, and VPN/MDM with per-profile SLA and department policies.
- **3 Offboarding Profiles x 5 Departments**: Supports `immediate_termination`, `voluntary_resignation`, and `contractor_expiry` across `engineering`, `devops`, `product`, `finance`, and `support`.
- **Immutable SHA-256 Hash-Chained Audit Ledger**: Every revocation step, selective retry, and compliance export appends to `audit_ledger` (`entry_hash = sha256(prev_hash + "|" + canonical_json)`) with live chain verification (`GET /api/v1/audit/verify`) and dry-run tamper proof.
- **Idempotent Replay Guard**: SHA-256 idempotency key (`employee_id + termination_date + profile`) blocks duplicate HR termination webhooks with zero duplicate revocations.
- **Fault Injection & Selective Partial-Failure Retry (`WF-02`, `POST /webhook/it-offboard-retry`)**: Per-connector HTTP `503` fault injection and selective retry that revokes only failed systems while skipping already-revoked systems.
- **SOC 2 / ISO 27001 Compliance Evidence Export**: On-demand JSON & CSV compliance bundles (`GET /api/v1/offboardings/{id}/compliance-report`) with cryptographic hash-chain proof.
- **SLA Watchdog & HMAC-SHA256 Alert Sink (`WF-03`)**: Monitors hub health and stalled `partial_revoked` runs, emitting constant-time `X-Signature-256` signed alerts.
- **Web Control UI (`127.0.0.1:8107`) & Grafana Dashboard (`127.0.0.1:3009`, `offboard-overview`)**: Real-time visibility into runs, 5-system revocations, hash-chain integrity, compliance exports, and signed alerts.
- **Cross-Platform Automation & Security Suite**: Bash + PowerShell 7 bootstrap/verify scripts (both `standalone` and `attach` modes), 0-finding PSScriptAnalyzer compliance, 9-gate live security checklist, benchmark harness, Playwright demo, monochrome workflow SVG, and 12-page formal PDF documentation.
