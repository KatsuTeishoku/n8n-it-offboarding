# Security & Secrets Checklist — Project 17 (v1.0.0)

All 9 live security gates are verified automatically by `python3 scripts/security-checklist.py` (results saved in `benchmarks/security-checklist.json`):

| Gate ID | Control | Verification Method | Result |
|---|---|---|---|
| **SEC-01** | Owner-only `.env` file permissions (`0600`) | `stat.S_IMODE` check on `.env` | **PASS** |
| **SEC-02** | Zero wildcard (`0.0.0.0` / `:::`) host port bindings | `docker ps` port inspection across all 4 containers | **PASS** |
| **SEC-03** | Internal-only PostgreSQL 16 (`offboard-meta-pg`) | `docker port offboard-meta-pg` returns empty string | **PASS** |
| **SEC-04** | Hub API authentication enforcement | Unauthenticated `GET /api/v1/offboardings` returns HTTP `401` | **PASS** |
| **SEC-05** | n8n WF-01 webhook authentication enforcement | Invalid `X-Offboard-Token` returns HTTP `401` | **PASS** |
| **SEC-06** | Constant-time HMAC-SHA256 alert sink verification | Forged `X-Signature-256` rejected (`401`), valid signature accepted (`200`) | **PASS** |
| **SEC-07** | Strict input validation (path traversal & policy allowlist) | `../../etc/passwd` and unknown profile return HTTP `400` | **PASS** |
| **SEC-08** | SHA-256 hash-chain integrity, tamper detection & non-root hub | `/api/v1/audit/verify` valid=true, dry-run tamper detected at seq 1, hub UID=999 | **PASS** |
| **SEC-09** | Zero secret leakage on public Control UI API | `/api/ui/overview` contains none of API token, HMAC secret, or DB password | **PASS** |

## Secrets Hygiene
- `.env` is gitignored and auto-generated with cryptographically random secrets (`secrets.token_hex` / `RandomNumberGenerator`).
- Run `python3 scripts/scan-secrets.py` before every commit to verify **0 secret hits** across all git-tracked files.
- Never paste live Google Workspace, Entra ID, Slack SCIM, GitHub, Jira, or MDM tokens into workflows or documentation; inject them via `.env` only.
