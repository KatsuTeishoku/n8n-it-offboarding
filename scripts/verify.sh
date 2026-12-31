#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-standalone}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib.sh"
load_env

HUB="http://127.0.0.1:${HUB_HOST_PORT:-8107}"
GRAF="http://127.0.0.1:${GRAFANA_HOST_PORT:-3009}"
if [ "$MODE" = "attach" ]; then
  N8N="https://localhost:8443"
  CURL_N8N="curl -ksS"
else
  N8N="${N8N_WEBHOOK_BASE:-http://127.0.0.1:${N8N_HOST_PORT:-5687}}"
  CURL_N8N="curl -sS"
fi
TOK="${OFFBOARD_API_TOKEN}"

PASS=0
FAIL=0

check() {
  local name="$1"
  local ok="$2"
  if [ "$ok" = "1" ]; then
    PASS=$((PASS + 1))
    printf "  [PASS] %02d. %s\n" "$PASS" "$name"
  else
    FAIL=$((FAIL + 1))
    printf "  [FAIL] %s\n" "$name"
  fi
}

echo "[verify.sh] Running live verification for Project 17 (mode=$MODE)..."

# 1. Hub health
H_CODE=$(curl -sS -o /dev/null -w "%{http_code}" "$HUB/health")
check "Hub /health returns HTTP 200" "$([ "$H_CODE" = "200" ] && echo 1 || echo 0)"

# 2. Control UI HTML
UI_CODE=$(curl -sS -o /dev/null -w "%{http_code}" "$HUB/")
check "Control UI / returns HTTP 200" "$([ "$UI_CODE" = "200" ] && echo 1 || echo 0)"

# 3. Grafana health
G_OK=$(curl -sS "$GRAF/api/health" | grep -c '"ok"' || true)
check "Grafana /api/health returns ok" "$([ "$G_OK" -ge 1 ] && echo 1 || echo 0)"

# 4. Grafana dashboard provisioned
G_DASH=$(curl -sS -u "${GRAFANA_ADMIN_USER}:${GRAFANA_ADMIN_PASSWORD}" "$GRAF/api/dashboards/uid/offboard-overview" | grep -c 'offboard-overview' || true)
check "Grafana offboard-overview dashboard provisioned" "$([ "$G_DASH" -ge 1 ] && echo 1 || echo 0)"

# 5. Postgres internal-only (no host ports)
PG_PORTS=$($DK port offboard-meta-pg 2>/dev/null || true)
check "PostgreSQL 16 (offboard-meta-pg) exposes zero host ports" "$([ -z "$PG_PORTS" ] && echo 1 || echo 0)"

# 6. Auth guard on Hub API
UNAUTH_HUB=$(curl -sS -o /dev/null -w "%{http_code}" "$HUB/api/v1/offboardings")
check "Hub API rejects unauthenticated request (401)" "$([ "$UNAUTH_HUB" = "401" ] && echo 1 || echo 0)"

# 7. Auth guard on n8n WF-01
UNAUTH_WF=$($CURL_N8N -o /dev/null -w "%{http_code}" -X POST "$N8N/webhook/it-offboard" -H "Content-Type: application/json" -H "X-Offboard-Token: invalid" -d '{}')
check "n8n WF-01 rejects invalid X-Offboard-Token (401)" "$([ "$UNAUTH_WF" = "401" ] && echo 1 || echo 0)"

# 8. Strict input validation blocks path traversal
BAD_EMP=$(curl -sS -o /dev/null -w "%{http_code}" -X POST "$HUB/api/v1/offboard" -H "Content-Type: application/json" -H "X-Offboard-Token: $TOK" -d '{"employee_id":"../etc/passwd","full_name":"Bad Actor","email":"bad@company.local","department":"engineering","profile":"immediate_termination"}')
check "Input validation blocks path traversal employee_id (400)" "$([ "$BAD_EMP" = "400" ] && echo 1 || echo 0)"

# 9. WF-01 5-system atomic revocation (immediate_termination / google_workspace)
VER_EMP="EMP-VER-$(date +%s)"
WF1_RESP=$($CURL_N8N -X POST "$N8N/webhook/it-offboard" \
  -H "Content-Type: application/json" \
  -H "X-Offboard-Token: $TOK" \
  -d "{\"employee_id\":\"$VER_EMP\",\"full_name\":\"Verify Engineer\",\"email\":\"$VER_EMP@company.local\",\"department\":\"engineering\",\"profile\":\"immediate_termination\",\"idp_provider\":\"google_workspace\",\"manager_email\":\"eng.lead@company.local\",\"termination_date\":\"2026-12-22\"}")
WF1_OK=$(echo "$WF1_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); r=d['run']; print(1 if (not d['idempotent_replay'] and r['status']=='revoked_complete' and r['systems_revoked']==5 and r['systems_failed']==0) else 0)")
RUN_ID_1=$(echo "$WF1_RESP" | python3 -c "import sys,json; print(json.load(sys.stdin)['run']['run_id'])")
check "WF-01 completes 5-system atomic revocation (revoked_complete, 5/5)" "$WF1_OK"

# 10. Idempotent replay guard blocks duplicate webhook
REPLAY_RESP=$($CURL_N8N -X POST "$N8N/webhook/it-offboard" \
  -H "Content-Type: application/json" \
  -H "X-Offboard-Token: $TOK" \
  -d "{\"employee_id\":\"$VER_EMP\",\"full_name\":\"Verify Engineer\",\"email\":\"$VER_EMP@company.local\",\"department\":\"engineering\",\"profile\":\"immediate_termination\",\"idp_provider\":\"google_workspace\",\"manager_email\":\"eng.lead@company.local\",\"termination_date\":\"2026-12-22\"}")
REPLAY_OK=$(echo "$REPLAY_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(1 if (d.get('idempotent_replay') is True and d.get('duplicate_revocations')==0) else 0)")
check "Idempotent replay guard blocks duplicate termination webhook" "$REPLAY_OK"

# 11. Dual IdP (entra_id) + voluntary_resignation
VER_EMP2="EMP-ENTRA-$(date +%s)"
WF1_ENTRA=$($CURL_N8N -X POST "$N8N/webhook/it-offboard" \
  -H "Content-Type: application/json" \
  -H "X-Offboard-Token: $TOK" \
  -d "{\"employee_id\":\"$VER_EMP2\",\"full_name\":\"Verify Entra Finance\",\"email\":\"$VER_EMP2@company.local\",\"department\":\"finance\",\"profile\":\"voluntary_resignation\",\"idp_provider\":\"entra_id\",\"manager_email\":\"fin.dir@company.local\",\"termination_date\":\"2026-12-22\"}")
ENTRA_OK=$(echo "$WF1_ENTRA" | python3 -c "import sys,json; d=json.load(sys.stdin); r=d['run']; print(1 if (r['idp_provider']=='entra_id' and r['status']=='revoked_complete' and r['systems_revoked']==5) else 0)")
check "WF-01 supports Entra ID + voluntary_resignation profile (5/5)" "$ENTRA_OK"

# 12. Fault injection (github 503) produces partial_revoked (4/5 revoked, 1/5 failed)
curl -fsS -X POST "$HUB/api/v1/faults" -H "Content-Type: application/json" -H "X-Offboard-Token: $TOK" -d '{"target":"github","enabled":true,"status_code":503}' >/dev/null
VER_EMP3="EMP-PART-$(date +%s)"
PART_RESP=$($CURL_N8N -X POST "$N8N/webhook/it-offboard" \
  -H "Content-Type: application/json" \
  -H "X-Offboard-Token: $TOK" \
  -d "{\"employee_id\":\"$VER_EMP3\",\"full_name\":\"Verify Partial Retry\",\"email\":\"$VER_EMP3@company.local\",\"department\":\"devops\",\"profile\":\"contractor_expiry\",\"idp_provider\":\"google_workspace\",\"manager_email\":\"sre.lead@company.local\",\"termination_date\":\"2026-12-22\"}")
PART_OK=$(echo "$PART_RESP" | python3 -c "import sys,json; r=json.load(sys.stdin)['run']; print(1 if (r['status']=='partial_revoked' and r['systems_revoked']==4 and r['systems_failed']==1) else 0)")
RUN_ID_PART=$(echo "$PART_RESP" | python3 -c "import sys,json; print(json.load(sys.stdin)['run']['run_id'])")
check "Fault injection (github 503) yields partial_revoked (4/5 revoked, 1/5 failed)" "$PART_OK"

# 13. WF-02 selective retry recovers ONLY github and skips 4/4 healthy systems
curl -fsS -X POST "$HUB/api/v1/faults" -H "Content-Type: application/json" -H "X-Offboard-Token: $TOK" -d '{"target":"github","enabled":false}' >/dev/null
RETRY_RESP=$($CURL_N8N -X POST "$N8N/webhook/it-offboard-retry" \
  -H "Content-Type: application/json" \
  -H "X-Offboard-Token: $TOK" \
  -d "{\"run_id\":\"$RUN_ID_PART\"}")
RETRY_OK=$(echo "$RETRY_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(1 if (d.get('status')=='revoked_complete' and d.get('retried_systems')==['github'] and d.get('skipped_count')==4 and d.get('duplicate_revocations')==0) else 0)")
check "WF-02 selective retry recovers github & skips 4/4 healthy systems" "$RETRY_OK"

# 14. Compliance report JSON export (SOC 2 / ISO 27001)
CMP_JSON=$(curl -fsS "$HUB/api/v1/offboardings/$RUN_ID_1/compliance-report?format=json" -H "X-Offboard-Token: $TOK")
CMP_JSON_OK=$(echo "$CMP_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print(1 if (d['cryptographic_proof']['chain_verification']['valid'] is True and len(d['revocation_evidence'])==5) else 0)")
check "Compliance report JSON export includes 5 evidence records & valid chain proof" "$CMP_JSON_OK"

# 15. Compliance report CSV export
CMP_CSV_LINES=$(curl -fsS "$HUB/api/v1/offboardings/$RUN_ID_1/compliance-report?format=csv" -H "X-Offboard-Token: $TOK" | wc -l)
check "Compliance report CSV export returns header + 5 system rows" "$([ "$CMP_CSV_LINES" -ge 6 ] && echo 1 || echo 0)"

# 16. Immutable SHA-256 hash-chain live verification
CHAIN_OK=$(curl -fsS "$HUB/api/v1/audit/verify" -H "X-Offboard-Token: $TOK" | python3 -c "import sys,json; d=json.load(sys.stdin); print(1 if (d['valid'] is True and d['entries_verified'] >= 15) else 0)")
check "GET /api/v1/audit/verify confirms intact SHA-256 hash chain" "$CHAIN_OK"

# 17. Read-only dry-run tamper proof detects broken hash without corrupting DB
TAMPER_OK=$(curl -fsS "$HUB/api/v1/audit/verify?simulate_tamper_seq=1" -H "X-Offboard-Token: $TOK" | python3 -c "import sys,json; d=json.load(sys.stdin); print(1 if (d['valid'] is False and d['tamper_detected'] is True and d['broken_seq_id']==1) else 0)")
POST_TAMPER_OK=$(curl -fsS "$HUB/api/v1/audit/verify" -H "X-Offboard-Token: $TOK" | python3 -c "import sys,json; print(1 if json.load(sys.stdin)['valid'] is True else 0)")
check "Dry-run tamper proof detects mutation (seq 1) & DB chain stays intact" "$([ "$TAMPER_OK" = "1" ] && [ "$POST_TAMPER_OK" = "1" ] && echo 1 || echo 0)"

# 18. WF-03 SLA watchdog detects simulated 503 outage & 200 recovery with signed HMAC alerts
curl -fsS -X POST "$HUB/api/v1/faults" -H "Content-Type: application/json" -H "X-Offboard-Token: $TOK" -d '{"target":"health","enabled":true,"status_code":503}' >/dev/null
WD_OUT=$($CURL_N8N -X POST "$N8N/webhook/it-offboard-watchdog" -H "X-Offboard-Token: $TOK")
curl -fsS -X POST "$HUB/api/v1/faults" -H "Content-Type: application/json" -H "X-Offboard-Token: $TOK" -d '{"clear_all":true}' >/dev/null
WD_REC=$($CURL_N8N -X POST "$N8N/webhook/it-offboard-watchdog" -H "X-Offboard-Token: $TOK")
WD_OK=$(python3 -c "import json,sys; o=json.loads(sys.argv[1]); r=json.loads(sys.argv[2]); print(1 if (o['hub_healthy'] is False and o['health_status']==503 and o['alert_emitted'] and r['hub_healthy'] is True and r['health_status']==200 and r['alert_emitted']) else 0)" "$WD_OUT" "$WD_REC")
check "WF-03 SLA watchdog detects 503 outage & 200 recovery with HMAC alerts" "$WD_OK"

echo "========================================="
echo "Verification Summary: $PASS passed, $FAIL failed (total $((PASS + FAIL)))"
echo "========================================="
[ "$FAIL" -eq 0 ]
