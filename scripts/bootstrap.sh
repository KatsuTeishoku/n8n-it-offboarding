#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-standalone}"
if [ "$MODE" != "standalone" ] && [ "$MODE" != "attach" ]; then
  echo "Usage: $0 [standalone|attach]" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

# shellcheck disable=SC1091
source "$SCRIPT_DIR/lib.sh"

rand_hex() {
  python3 -c "import secrets; print(secrets.token_hex($1))"
}

echo "[bootstrap.sh] Project 17: n8n Employee IT Offboarding (mode=$MODE)"

if [ ! -f .env ]; then
  echo "[bootstrap.sh] Generating .env with cryptographically random secrets..."
  cat > .env <<EOF
PROJECT_VERSION=1.0.0
TZ=Asia/Manila
CONNECTOR_MODE=mock
DEFAULT_IDP_PROVIDER=google_workspace
GOOGLE_WORKSPACE_DOMAIN=company.local
ENTRA_TENANT_ID=
ENTRA_CLIENT_ID=
ENTRA_CLIENT_SECRET=
SLACK_SCIM_TOKEN=
GITHUB_ORG=company-eng
GITHUB_TOKEN=
JIRA_BASE_URL=
JIRA_API_EMAIL=
JIRA_API_TOKEN=
MDM_API_URL=
MDM_API_TOKEN=
META_PG_DB=offboard_meta
META_PG_USER=offboard_admin
META_PG_PASSWORD=$(rand_hex 20)
HUB_HOST_PORT=8107
OFFBOARD_API_TOKEN=$(rand_hex 24)
OFFBOARD_HMAC_SECRET=$(rand_hex 32)
SLA_REVOCATION_MINUTES=15
GRAFANA_HOST_PORT=3009
GRAFANA_ADMIN_USER=admin
GRAFANA_ADMIN_PASSWORD=$(rand_hex 16)
N8N_HOST_PORT=5687
N8N_ENCRYPTION_KEY=$(rand_hex 24)
N8N_OWNER_EMAIL=admin@offboard.local
N8N_OWNER_PASSWORD=Off!$(rand_hex 10)
N8N_WEBHOOK_BASE=http://127.0.0.1:5687
N8N_CONTAINER=offboard-n8n
EOF
  chmod 600 .env
fi

load_env

if [ "$MODE" = "standalone" ]; then
  $DK compose --profile standalone up -d --build
else
  $DK compose up -d --build
  $DK network connect offboard_net n8n 2>/dev/null || true
fi

echo "[bootstrap.sh] Waiting for it-offboarding-hub and Grafana..."
for _ in $(seq 1 45); do
  if curl -fsS "http://127.0.0.1:${HUB_HOST_PORT}/health" >/dev/null 2>&1 && \
     curl -fsS "http://127.0.0.1:${GRAFANA_HOST_PORT}/api/health" | grep -q '"ok"'; then
    break
  fi
  sleep 2
done

if [ "$MODE" = "standalone" ]; then
  echo "[bootstrap.sh] Waiting for standalone n8n on 127.0.0.1:${N8N_HOST_PORT}..."
  for _ in $(seq 1 45); do
    if curl -fsS "http://127.0.0.1:${N8N_HOST_PORT}/healthz/readiness" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done

  curl -sS -X POST "http://127.0.0.1:${N8N_HOST_PORT}/rest/owner/setup" \
    -H "Content-Type: application/json" \
    -d "{\"email\":\"${N8N_OWNER_EMAIL}\",\"firstName\":\"Jhaycee\",\"lastName\":\"Acain\",\"password\":\"${N8N_OWNER_PASSWORD}\"}" \
    >/dev/null 2>&1 || true
  sleep 3

  echo "[bootstrap.sh] Importing and activating n8n workflows 01-03..."
  for wf in /workflows/01-employee-it-offboarding.json /workflows/02-selective-retry-compliance.json /workflows/03-sla-watchdog-alerts.json; do
    $DK exec "$N8N_CONTAINER" n8n import:workflow --input="$wf" >/dev/null
  done
  for wid in offboard-wf-01 offboard-wf-02 offboard-wf-03; do
    $DK exec "$N8N_CONTAINER" n8n publish:workflow --id="$wid" >/dev/null 2>&1 || \
      $DK exec "$N8N_CONTAINER" n8n update:workflow --id="$wid" --active=true >/dev/null 2>&1 || true
  done
  $DK restart "$N8N_CONTAINER" >/dev/null
  for _ in $(seq 1 45); do
    if curl -fsS "http://127.0.0.1:${N8N_HOST_PORT}/healthz/readiness" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
fi

echo "[bootstrap.sh] Stack ready!"
echo "  Control UI : http://127.0.0.1:${HUB_HOST_PORT}/"
echo "  Grafana    : http://127.0.0.1:${GRAFANA_HOST_PORT}/d/offboard-overview"
if [ "$MODE" = "standalone" ]; then
  echo "  n8n        : http://127.0.0.1:${N8N_HOST_PORT}/"
fi
