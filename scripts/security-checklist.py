#!/usr/bin/env python3
"""9-point live security verification checklist for Project 17 (n8n Employee IT Offboarding)."""

from __future__ import annotations

import hashlib
import hmac
import json
import stat
import subprocess
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


def dk() -> list[str]:
    if subprocess.run(["docker", "info"], capture_output=True).returncode == 0:
        return ["docker"]
    return ["sudo", "docker"]


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.strip().startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def main() -> None:
    env = load_env()
    hub = f"http://127.0.0.1:{env.get('HUB_HOST_PORT', '8107')}"
    n8n = env.get("N8N_WEBHOOK_BASE", f"http://127.0.0.1:{env.get('N8N_HOST_PORT', '5687')}")
    tok = env["OFFBOARD_API_TOKEN"]
    hmac_key = env["OFFBOARD_HMAC_SECRET"]

    checks = []

    def rec(cid: str, title: str, ok: bool, detail: str) -> None:
        checks.append({"id": cid, "title": title, "status": "PASS" if ok else "FAIL", "detail": detail})

    # SEC-01: .env permissions
    mode = stat.S_IMODE((ROOT / ".env").stat().st_mode)
    rec("SEC-01", ".env file restricted to owner (0600)", mode == 0o600, f"mode={oct(mode)}")

    # SEC-02: 127.0.0.1-only port bindings
    ps = subprocess.run(dk() + ["ps", "--format", "{{.Names}} {{.Ports}}"], capture_output=True, text=True, check=True).stdout
    relevant = [ln for ln in ps.splitlines() if any(n in ln for n in ("offboard-meta-pg", "it-offboarding-hub", "offboard-grafana", "offboard-n8n"))]
    bad_ports = [ln for ln in relevant if "0.0.0.0:" in ln or ":::" in ln]
    rec("SEC-02", "Zero 0.0.0.0 / wildcard host port bindings", len(bad_ports) == 0 and len(relevant) >= 3, f"checked {len(relevant)} containers")

    # SEC-03: Postgres zero host ports
    pg_ports = subprocess.run(dk() + ["port", "offboard-meta-pg"], capture_output=True, text=True).stdout.strip()
    rec("SEC-03", "PostgreSQL 16 (offboard-meta-pg) exposes zero host ports", pg_ports == "", f"ports='{pg_ports}'")

    # SEC-04: Auth enforcement on Hub API
    r4 = requests.get(f"{hub}/api/v1/offboardings", timeout=5)
    rec("SEC-04", "Hub API rejects missing X-Offboard-Token (401)", r4.status_code == 401, f"http={r4.status_code}")

    # SEC-05: Auth enforcement on n8n WF-01
    r5 = requests.post(f"{n8n}/webhook/it-offboard", headers={"X-Offboard-Token": "wrong-token"}, json={}, timeout=10)
    rec("SEC-05", "n8n WF-01 rejects invalid X-Offboard-Token (401)", r5.status_code == 401, f"http={r5.status_code}")

    # SEC-06: HMAC-SHA256 Alert Sink rejects forged signature & accepts valid signature
    r6a = requests.post(f"{hub}/api/alerts/sink", headers={"X-Signature-256": "sha256=0000"}, json={"title": "forged"}, timeout=5)
    body = json.dumps({"event_type": "sec.check", "severity": "info", "employee_id": "SEC-CHK", "title": "Signed Security Gate"}).encode()
    sig = "sha256=" + hmac.new(hmac_key.encode(), body, hashlib.sha256).hexdigest()
    r6b = requests.post(f"{hub}/api/alerts/sink", headers={"Content-Type": "application/json", "X-Signature-256": sig}, data=body, timeout=5)
    rec(
        "SEC-06",
        "HMAC Alert Sink rejects forged (401) & accepts valid X-Signature-256 (200)",
        r6a.status_code == 401 and r6b.status_code == 200 and r6b.json().get("verified") is True,
        f"forged={r6a.status_code}, valid={r6b.status_code}",
    )

    # SEC-07: Strict input validation blocks path traversal & unknown policy
    r7a = requests.post(
        f"{hub}/api/v1/offboard",
        headers={"X-Offboard-Token": tok},
        json={"employee_id": "../../etc/passwd", "full_name": "X Y", "email": "x@company.local", "department": "engineering", "profile": "immediate_termination"},
        timeout=5,
    )
    r7b = requests.post(
        f"{hub}/api/v1/offboard",
        headers={"X-Offboard-Token": tok},
        json={"employee_id": "EMP-SEC-7", "full_name": "X Y", "email": "x@company.local", "department": "engineering", "profile": "unknown_profile"},
        timeout=5,
    )
    rec("SEC-07", "Strict validation blocks path traversal & unknown profile (400)", r7a.status_code == 400 and r7b.status_code == 400, f"traversal={r7a.status_code}, profile={r7b.status_code}")

    # SEC-08: SHA-256 Hash-Chain integrity + tamper detection + non-root container check
    r8a = requests.get(f"{hub}/api/v1/audit/verify", headers={"X-Offboard-Token": tok}, timeout=10).json()
    r8b = requests.get(f"{hub}/api/v1/audit/verify?simulate_tamper_seq=1", headers={"X-Offboard-Token": tok}, timeout=10).json()
    hub_uid = subprocess.run(dk() + ["exec", "it-offboarding-hub", "id", "-u"], capture_output=True, text=True, check=True).stdout.strip()
    rec(
        "SEC-08",
        "SHA-256 audit chain verified, tamper detected & hub runs non-root",
        r8a.get("valid") is True and r8b.get("valid") is False and r8b.get("tamper_detected") is True and hub_uid != "0",
        f"chain_valid={r8a.get('valid')}, entries={r8a.get('entries_verified')}, hub_uid={hub_uid}",
    )

    # SEC-09: Control UI leaks zero secrets
    r9 = requests.get(f"{hub}/api/ui/overview", timeout=5)
    txt = r9.text
    leaked = (tok in txt) or (hmac_key in txt) or (env["META_PG_PASSWORD"] in txt)
    rec("SEC-09", "Control UI /api/ui/overview leaks zero secrets", (r9.status_code == 200) and (not leaked), f"http={r9.status_code}, leaked={leaked}")

    passed = sum(1 for c in checks if c["status"] == "PASS")
    out = {"total": len(checks), "passed": passed, "failed": len(checks) - passed, "checks": checks}
    (ROOT / "benchmarks").mkdir(exist_ok=True)
    (ROOT / "benchmarks" / "security-checklist.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

    for c in checks:
        print(f"  [{c['status']}] {c['id']} - {c['title']} ({c['detail']})")
    print(f"Security Checklist: {passed}/{len(checks)} PASS")
    if passed != len(checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
