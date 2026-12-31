# Troubleshooting & FAQ — Project 17 (v1.0.0)

## Common Issues & Fixes

1. **Docker permission denied on Linux (`unix:///var/run/docker.sock`)**
   - `scripts/lib.sh` automatically falls back to `sudo docker` when the current user cannot talk to the Docker socket directly. Alternatively, add your user to the `docker` group (`sudo usermod -aG docker $USER`).
2. **Windows 11 PowerShell execution policy blocks `bootstrap.ps1`**
   - Run with: `pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1 -Mode standalone`.
3. **Port already in use (`8107`, `3009`, or `5687`)**
   - Override `HUB_HOST_PORT`, `GRAFANA_HOST_PORT`, or `N8N_HOST_PORT` in `.env` before starting the stack. All defaults were chosen to avoid collisions with Projects 1–16.
4. **n8n webhook returns HTTP 404 right after bootstrap**
   - Wait 5–10 seconds for n8n to finish reloading published workflows after container restart, then re-run `./scripts/verify.sh standalone`.
5. **Attach Mode (`https://localhost:8443`) cannot reach `it-offboarding-hub`**
   - Ensure the shared Project 1 `n8n` container is connected to `offboard_net` (`docker network connect offboard_net n8n`) and has `OFFBOARD_API_TOKEN` configured in its environment.

## FAQ
- **Does `simulate_tamper_seq=1` corrupt my database?** No — it mutates only an in-memory copy of row 1 during `GET /api/v1/audit/verify` so auditors can verify tamper detection safely without altering PostgreSQL.
- **How do I switch from mock connectors to live SaaS APIs?** Populate the connector credentials in `.env` and set `CONNECTOR_MODE=live` (see README Honest Limitations regarding live third-party tenant testing).
