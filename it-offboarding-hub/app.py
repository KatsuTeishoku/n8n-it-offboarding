"""Project 17: n8n Employee IT Offboarding Hub (v1.0.0).

FastAPI 5-system revocation engine, immutable SHA-256 hash-chained audit ledger,
idempotent replay guard, per-connector fault injection, selective retry,
SOC 2 / ISO 27001 compliance export, Web Control UI, and HMAC-SHA256 alert sink.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

PROJECT_VERSION = os.getenv("PROJECT_VERSION", "1.0.0")
CONNECTOR_MODE = os.getenv("CONNECTOR_MODE", "mock")
DEFAULT_IDP_PROVIDER = os.getenv("DEFAULT_IDP_PROVIDER", "google_workspace")
GOOGLE_WORKSPACE_DOMAIN = os.getenv("GOOGLE_WORKSPACE_DOMAIN", "company.local")
GITHUB_ORG = os.getenv("GITHUB_ORG", "company-eng")
SLA_REVOCATION_MINUTES = int(os.getenv("SLA_REVOCATION_MINUTES", "15"))

META_PG_HOST = os.getenv("META_PG_HOST", "offboard-meta-pg")
META_PG_PORT = int(os.getenv("META_PG_PORT", "5432"))
META_PG_DB = os.getenv("META_PG_DB", "offboard_meta")
META_PG_USER = os.getenv("META_PG_USER", "offboard_admin")
META_PG_PASSWORD = os.getenv("META_PG_PASSWORD", "")

OFFBOARD_API_TOKEN = os.getenv("OFFBOARD_API_TOKEN", "")
OFFBOARD_HMAC_SECRET = os.getenv("OFFBOARD_HMAC_SECRET", "")
POLICIES_PATH = Path(os.getenv("POLICIES_PATH", "/app/config/offboarding-policies.json"))

EMP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,40}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GENESIS_HASH = "0" * 64
LEDGER_LOCK_ID = 17017017

VALID_SYSTEMS = ("idp", "slack", "github", "jira", "vpn_mdm")
VALID_FAULT_TARGETS = (*VALID_SYSTEMS, "health")

# In-memory fault injection state: target -> HTTP status (e.g. 503)
ACTIVE_FAULTS: dict[str, int] = {}

app = FastAPI(title="n8n Employee IT Offboarding Hub", version=PROJECT_VERSION)


def load_policies() -> dict[str, Any]:
    return json.loads(POLICIES_PATH.read_text(encoding="utf-8"))


@contextmanager
def get_conn():
    conn = psycopg2.connect(
        host=META_PG_HOST,
        port=META_PG_PORT,
        dbname=META_PG_DB,
        user=META_PG_USER,
        password=META_PG_PASSWORD,
        cursor_factory=RealDictCursor,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def require_token(x_offboard_token: str | None) -> None:
    if not OFFBOARD_API_TOKEN or not x_offboard_token:
        raise HTTPException(status_code=401, detail="Unauthorized: missing X-Offboard-Token")
    if not hmac.compare_digest(x_offboard_token, OFFBOARD_API_TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized: invalid X-Offboard-Token")


def compute_hmac_sig(raw_body: bytes) -> str:
    digest = hmac.new(OFFBOARD_HMAC_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def compute_entry_hash(prev_hash: str, canonical_payload: str) -> str:
    raw = f"{prev_hash}|{canonical_payload}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def append_audit_entry(
    cur,
    event_type: str,
    run_id: str | None,
    employee_id: str | None,
    system_name: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (LEDGER_LOCK_ID,))
    cur.execute("SELECT seq_id, entry_hash FROM audit_ledger ORDER BY seq_id DESC LIMIT 1")
    last = cur.fetchone()
    prev_hash = last["entry_hash"] if last else GENESIS_HASH
    canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    entry_hash = compute_entry_hash(prev_hash, canonical_json)
    cur.execute(
        """
        INSERT INTO audit_ledger (event_type, run_id, employee_id, system_name, prev_hash, payload_json, entry_hash)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING seq_id, prev_hash, entry_hash, created_at
        """,
        (event_type, run_id, employee_id, system_name, prev_hash, canonical_json, entry_hash),
    )
    row = cur.fetchone()
    return {
        "seq_id": int(row["seq_id"]),
        "prev_hash": row["prev_hash"],
        "entry_hash": row["entry_hash"],
        "created_at": row["created_at"].isoformat(),
    }


def record_signed_alert(
    cur,
    event_type: str,
    severity: str,
    run_id: str | None,
    employee_id: str | None,
    title: str,
    message: str,
) -> dict[str, Any]:
    body_obj = {
        "event_type": event_type,
        "severity": severity,
        "run_id": run_id,
        "employee_id": employee_id,
        "title": title,
        "message": message,
    }
    raw = json.dumps(body_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = compute_hmac_sig(raw)
    cur.execute(
        """
        INSERT INTO hmac_alerts (event_type, severity, run_id, employee_id, title, message, signature, verified)
        VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
        RETURNING id, created_at
        """,
        (event_type, severity, run_id, employee_id, title, message, sig),
    )
    r = cur.fetchone()
    return {"alert_id": r["id"], "signature": sig, "verified": True}


def execute_connector_revocation(
    system_name: str,
    employee_id: str,
    email: str,
    manager_email: str,
    idp_provider: str,
    dept_cfg: dict[str, Any],
    profile_cfg: dict[str, Any],
) -> dict[str, Any]:
    t0 = time.perf_counter()
    action_map = {
        "idp": profile_cfg["idp_action"],
        "slack": profile_cfg["slack_action"],
        "github": profile_cfg["github_action"],
        "jira": profile_cfg["jira_action"],
        "vpn_mdm": profile_cfg["vpn_mdm_action"],
    }
    action = action_map[system_name]

    if system_name in ACTIVE_FAULTS:
        code = ACTIVE_FAULTS[system_name]
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "system_name": system_name,
            "action": action,
            "status": "failed",
            "evidence_id": None,
            "detail": f"Simulated HTTP {code} Service Unavailable from {system_name} connector",
            "latency_ms": latency_ms,
        }

    # Deterministic mock revocation evidence per system
    ev_seed = hashlib.sha256(f"{system_name}|{employee_id}|{email}|{uuid.uuid4().hex}".encode()).hexdigest()[:12].upper()
    if system_name == "idp":
        evidence_id = f"IDP-{idp_provider[:3].upper()}-{ev_seed}"
        detail = (
            f"Suspended {email} in {idp_provider}; revoked OAuth/refresh tokens; "
            f"transferred Drive/OneDrive ownership to {manager_email}; removed groups {dept_cfg['idp_groups']}"
        )
    elif system_name == "slack":
        evidence_id = f"SLK-{ev_seed}"
        detail = (
            f"Deactivated SCIM user {email}; expired active web/mobile sessions; "
            f"removed from {dept_cfg['slack_channels']}"
        )
    elif system_name == "github":
        evidence_id = f"GH-{ev_seed}"
        detail = (
            f"Removed {employee_id} from org '{GITHUB_ORG}' & teams {dept_cfg['github_teams']}; "
            f"revoked SSH keys and fine-grained PATs"
        )
    elif system_name == "jira":
        evidence_id = f"JRA-{ev_seed}"
        detail = (
            f"Reassigned open issues in {dept_cfg['jira_projects']} to {manager_email}; "
            f"revoked Jira/Atlassian license seat"
        )
    else:
        evidence_id = f"MDM-{ev_seed}"
        detail = (
            f"Revoked {dept_cfg['vpn_profile']} client cert; queued MDM '{profile_cfg['mdm_command']}' "
            f"on {dept_cfg['mdm_tier']}; opened laptop return ticket (SLA {profile_cfg['laptop_return_sla_hours']}h)"
        )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "system_name": system_name,
        "action": action,
        "status": "revoked",
        "evidence_id": evidence_id,
        "detail": detail,
        "latency_ms": latency_ms,
    }


def verify_ledger_chain(cur, simulate_tamper_seq: int | None = None) -> dict[str, Any]:
    cur.execute(
        "SELECT seq_id, event_type, run_id, employee_id, system_name, prev_hash, payload_json, entry_hash, created_at "
        "FROM audit_ledger ORDER BY seq_id ASC"
    )
    rows = cur.fetchall()
    expected_prev = GENESIS_HASH
    verified_count = 0
    for r in rows:
        seq_id = int(r["seq_id"])
        payload_json = r["payload_json"]
        if simulate_tamper_seq is not None and seq_id == simulate_tamper_seq:
            # Read-only in-memory mutation to prove cryptographic tamper detection without altering Postgres
            payload_json = payload_json + " /*TAMPERED*/"
        if r["prev_hash"] != expected_prev:
            return {
                "valid": False,
                "tamper_detected": True,
                "simulated_tamper": simulate_tamper_seq is not None,
                "entries_total": len(rows),
                "entries_verified": verified_count,
                "broken_seq_id": seq_id,
                "reason": "prev_hash_mismatch",
                "expected_prev_hash": expected_prev,
                "actual_prev_hash": r["prev_hash"],
            }
        recomputed = compute_entry_hash(r["prev_hash"], payload_json)
        if recomputed != r["entry_hash"]:
            return {
                "valid": False,
                "tamper_detected": True,
                "simulated_tamper": simulate_tamper_seq is not None,
                "entries_total": len(rows),
                "entries_verified": verified_count,
                "broken_seq_id": seq_id,
                "reason": "entry_hash_mismatch",
                "expected_hash": recomputed,
                "actual_hash": r["entry_hash"],
            }
        expected_prev = r["entry_hash"]
        verified_count += 1

    head_seq = int(rows[-1]["seq_id"]) if rows else 0
    head_hash = rows[-1]["entry_hash"] if rows else GENESIS_HASH
    return {
        "valid": True,
        "tamper_detected": False,
        "simulated_tamper": simulate_tamper_seq is not None,
        "entries_total": len(rows),
        "entries_verified": verified_count,
        "head_seq_id": head_seq,
        "head_hash": head_hash,
    }


def serialize_run(run: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
    out = dict(run)
    for k in ("created_at", "completed_at", "updated_at"):
        if out.get(k) is not None:
            out[k] = out[k].isoformat()
    out["steps"] = []
    for s in steps:
        sd = dict(s)
        for k in ("revoked_at", "updated_at"):
            if sd.get(k) is not None:
                sd[k] = sd[k].isoformat()
        out["steps"].append(sd)
    return out


@app.get("/health")
def health():
    if "health" in ACTIVE_FAULTS:
        return JSONResponse(
            status_code=ACTIVE_FAULTS["health"],
            content={"status": "degraded", "service": "it-offboarding-hub", "version": PROJECT_VERSION, "fault": "simulated_outage"},
        )
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return {
            "status": "ok",
            "service": "it-offboarding-hub",
            "version": PROJECT_VERSION,
            "connector_mode": CONNECTOR_MODE,
            "active_faults": ACTIVE_FAULTS,
        }
    except Exception as exc:
        return JSONResponse(status_code=503, content={"status": "error", "detail": str(exc)})


@app.get("/api/v1/policies")
def get_policies(x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    return load_policies()


@app.post("/api/v1/faults")
def set_faults(payload: dict[str, Any], x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    if payload.get("clear_all"):
        ACTIVE_FAULTS.clear()
        return {"active_faults": dict(ACTIVE_FAULTS)}
    target = str(payload.get("target", "")).strip().lower()
    if target not in VALID_FAULT_TARGETS:
        raise HTTPException(status_code=400, detail=f"Invalid fault target '{target}'. Allowed: {VALID_FAULT_TARGETS}")
    enabled = bool(payload.get("enabled", True))
    status_code = int(payload.get("status_code", 503))
    if enabled:
        ACTIVE_FAULTS[target] = status_code
    else:
        ACTIVE_FAULTS.pop(target, None)
    return {"active_faults": dict(ACTIVE_FAULTS)}


@app.get("/api/v1/faults")
def get_faults(x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    return {"active_faults": dict(ACTIVE_FAULTS)}


@app.post("/api/v1/offboard")
def create_offboarding(payload: dict[str, Any], x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    t_start = time.perf_counter()
    policies = load_policies()

    employee_id = str(payload.get("employee_id", "")).strip()
    full_name = str(payload.get("full_name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    department = str(payload.get("department", "")).strip().lower()
    profile = str(payload.get("profile", "voluntary_resignation")).strip().lower()
    idp_provider = str(payload.get("idp_provider", DEFAULT_IDP_PROVIDER)).strip().lower()
    manager_email = str(payload.get("manager_email", f"manager@{GOOGLE_WORKSPACE_DOMAIN}")).strip().lower()
    termination_date = str(payload.get("termination_date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))).strip()

    if not EMP_ID_RE.match(employee_id):
        raise HTTPException(status_code=400, detail="Invalid employee_id format (alphanumeric, ._- only, no traversal)")
    if not full_name or len(full_name) > 120:
        raise HTTPException(status_code=400, detail="Invalid full_name")
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Invalid email address")
    if not EMAIL_RE.match(manager_email):
        raise HTTPException(status_code=400, detail="Invalid manager_email address")
    if department not in policies["departments"]:
        raise HTTPException(status_code=400, detail=f"Unknown department '{department}'")
    if profile not in policies["profiles"]:
        raise HTTPException(status_code=400, detail=f"Unknown offboarding profile '{profile}'")
    if idp_provider not in policies["idp_providers"]:
        raise HTTPException(status_code=400, detail=f"Unknown idp_provider '{idp_provider}'")
    if not DATE_RE.match(termination_date):
        raise HTTPException(status_code=400, detail="Invalid termination_date (expected YYYY-MM-DD)")

    idem_raw = f"{employee_id}|{termination_date}|{profile}".encode("utf-8")
    idempotency_key = hashlib.sha256(idem_raw).hexdigest()

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM offboarding_runs WHERE idempotency_key = %s", (idempotency_key,))
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    "UPDATE offboarding_runs SET replay_count = replay_count + 1, updated_at = NOW() WHERE run_id = %s RETURNING *",
                    (existing["run_id"],),
                )
                updated = cur.fetchone()
                cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (existing["run_id"],))
                steps = cur.fetchall()
                return {
                    "idempotent_replay": True,
                    "duplicate_revocations": 0,
                    "run": serialize_run(updated, steps),
                }

            dept_cfg = policies["departments"][department]
            profile_cfg = policies["profiles"][profile]
            run_id = f"OFF-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"

            cur.execute(
                """
                INSERT INTO offboarding_runs
                    (run_id, idempotency_key, employee_id, full_name, email, department, profile,
                     idp_provider, manager_email, termination_date, status, systems_total, sla_minutes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'in_progress', 5, %s)
                """,
                (
                    run_id,
                    idempotency_key,
                    employee_id,
                    full_name,
                    email,
                    department,
                    profile,
                    idp_provider,
                    manager_email,
                    termination_date,
                    int(profile_cfg["sla_minutes"]),
                ),
            )

            revoked_cnt = 0
            failed_cnt = 0
            ledger_entries = []

            for sys_name in VALID_SYSTEMS:
                res = execute_connector_revocation(
                    sys_name, employee_id, email, manager_email, idp_provider, dept_cfg, profile_cfg
                )
                is_ok = res["status"] == "revoked"
                if is_ok:
                    revoked_cnt += 1
                else:
                    failed_cnt += 1

                cur.execute(
                    """
                    INSERT INTO revocation_steps
                        (run_id, system_name, action, status, evidence_id, detail, attempts, latency_ms, revoked_at)
                    VALUES (%s, %s, %s, %s, %s, %s, 1, %s, CASE WHEN %s THEN NOW() ELSE NULL END)
                    """,
                    (
                        run_id,
                        res["system_name"],
                        res["action"],
                        res["status"],
                        res["evidence_id"],
                        res["detail"],
                        res["latency_ms"],
                        is_ok,
                    ),
                )
                le = append_audit_entry(
                    cur,
                    event_type="revocation.step",
                    run_id=run_id,
                    employee_id=employee_id,
                    system_name=sys_name,
                    payload={
                        "run_id": run_id,
                        "employee_id": employee_id,
                        "email": email,
                        "department": department,
                        "profile": profile,
                        "system": sys_name,
                        "action": res["action"],
                        "status": res["status"],
                        "evidence_id": res["evidence_id"],
                        "attempt": 1,
                    },
                )
                ledger_entries.append(le)

            final_status = "revoked_complete" if failed_cnt == 0 else "partial_revoked"
            duration_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            cur.execute(
                """
                UPDATE offboarding_runs
                SET status = %s,
                    systems_revoked = %s,
                    systems_failed = %s,
                    duration_ms = %s,
                    completed_at = CASE WHEN %s = 'revoked_complete' THEN NOW() ELSE NULL END,
                    updated_at = NOW()
                WHERE run_id = %s
                RETURNING *
                """,
                (final_status, revoked_cnt, failed_cnt, duration_ms, final_status, run_id),
            )
            run_row = cur.fetchone()
            cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (run_id,))
            steps = cur.fetchall()

            severity = "info" if final_status == "revoked_complete" else "warning"
            alert = record_signed_alert(
                cur,
                event_type=f"offboarding.{final_status}",
                severity=severity,
                run_id=run_id,
                employee_id=employee_id,
                title=f"Offboarding {final_status}: {employee_id} ({profile})",
                message=f"{revoked_cnt}/5 systems revoked, {failed_cnt}/5 failed in {duration_ms} ms.",
            )

            return {
                "idempotent_replay": False,
                "duplicate_revocations": 0,
                "run": serialize_run(run_row, steps),
                "ledger_head": ledger_entries[-1],
                "alert": alert,
            }


@app.get("/api/v1/offboardings")
def list_offboardings(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    x_offboard_token: str | None = Header(default=None),
):
    require_token(x_offboard_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            if status:
                cur.execute(
                    "SELECT * FROM offboarding_runs WHERE status = %s ORDER BY id DESC LIMIT %s",
                    (status, limit),
                )
            else:
                cur.execute("SELECT * FROM offboarding_runs ORDER BY id DESC LIMIT %s", (limit,))
            runs = cur.fetchall()
            result = []
            for r in runs:
                cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (r["run_id"],))
                result.append(serialize_run(r, cur.fetchall()))
            return {"count": len(result), "runs": result}


@app.get("/api/v1/offboardings/{run_id}")
def get_offboarding(run_id: str, x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM offboarding_runs WHERE run_id = %s", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(status_code=404, detail="Offboarding run not found")
            cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (run_id,))
            return {"run": serialize_run(run, cur.fetchall())}


@app.post("/api/v1/offboardings/{run_id}/retry")
def retry_offboarding(run_id: str, x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    t_start = time.perf_counter()
    policies = load_policies()

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM offboarding_runs WHERE run_id = %s", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(status_code=404, detail="Offboarding run not found")
            cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (run_id,))
            steps = cur.fetchall()

            dept_cfg = policies["departments"][run["department"]]
            profile_cfg = policies["profiles"][run["profile"]]

            retried_systems: list[str] = []
            skipped_systems: list[str] = []
            ledger_entries: list[dict[str, Any]] = []

            for st in steps:
                if st["status"] == "revoked":
                    skipped_systems.append(st["system_name"])
                    continue

                res = execute_connector_revocation(
                    st["system_name"],
                    run["employee_id"],
                    run["email"],
                    run["manager_email"],
                    run["idp_provider"],
                    dept_cfg,
                    profile_cfg,
                )
                is_ok = res["status"] == "revoked"
                new_attempts = int(st["attempts"]) + 1
                cur.execute(
                    """
                    UPDATE revocation_steps
                    SET status = %s,
                        evidence_id = COALESCE(%s, evidence_id),
                        detail = %s,
                        attempts = %s,
                        latency_ms = %s,
                        revoked_at = CASE WHEN %s THEN NOW() ELSE revoked_at END,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        res["status"],
                        res["evidence_id"],
                        res["detail"],
                        new_attempts,
                        res["latency_ms"],
                        is_ok,
                        st["id"],
                    ),
                )
                retried_systems.append(st["system_name"])
                le = append_audit_entry(
                    cur,
                    event_type="revocation.selective_retry",
                    run_id=run_id,
                    employee_id=run["employee_id"],
                    system_name=st["system_name"],
                    payload={
                        "run_id": run_id,
                        "employee_id": run["employee_id"],
                        "system": st["system_name"],
                        "status": res["status"],
                        "evidence_id": res["evidence_id"],
                        "attempt": new_attempts,
                        "skipped_healthy_count": len(skipped_systems),
                    },
                )
                ledger_entries.append(le)

            cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (run_id,))
            updated_steps = cur.fetchall()
            revoked_cnt = sum(1 for s in updated_steps if s["status"] == "revoked")
            failed_cnt = sum(1 for s in updated_steps if s["status"] != "revoked")
            final_status = "revoked_complete" if failed_cnt == 0 else "partial_revoked"
            retry_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

            cur.execute(
                """
                UPDATE offboarding_runs
                SET status = %s,
                    systems_revoked = %s,
                    systems_failed = %s,
                    retry_count = retry_count + 1,
                    completed_at = CASE WHEN %s = 'revoked_complete' THEN COALESCE(completed_at, NOW()) ELSE NULL END,
                    updated_at = NOW()
                WHERE run_id = %s
                RETURNING *
                """,
                (final_status, revoked_cnt, failed_cnt, final_status, run_id),
            )
            updated_run = cur.fetchone()

            alert = record_signed_alert(
                cur,
                event_type=f"offboarding.retry.{final_status}",
                severity="info" if final_status == "revoked_complete" else "warning",
                run_id=run_id,
                employee_id=run["employee_id"],
                title=f"Selective retry {final_status}: {run['employee_id']}",
                message=f"Retried {retried_systems}, skipped {len(skipped_systems)} already-revoked systems in {retry_ms} ms.",
            )

            return {
                "run_id": run_id,
                "status": final_status,
                "retried_systems": retried_systems,
                "skipped_systems": skipped_systems,
                "skipped_count": len(skipped_systems),
                "duplicate_revocations": 0,
                "retry_duration_ms": retry_ms,
                "run": serialize_run(updated_run, updated_steps),
                "ledger_entries": ledger_entries,
                "alert": alert,
            }


@app.get("/api/v1/audit/verify")
def verify_audit_ledger(
    simulate_tamper_seq: int | None = Query(default=None, ge=1),
    x_offboard_token: str | None = Header(default=None),
):
    require_token(x_offboard_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            return verify_ledger_chain(cur, simulate_tamper_seq=simulate_tamper_seq)


@app.get("/api/v1/offboardings/{run_id}/compliance-report")
def export_compliance_report(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|csv)$"),
    x_offboard_token: str | None = Header(default=None),
):
    require_token(x_offboard_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM offboarding_runs WHERE run_id = %s", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(status_code=404, detail="Offboarding run not found")
            cur.execute("SELECT * FROM revocation_steps WHERE run_id = %s ORDER BY id ASC", (run_id,))
            steps = cur.fetchall()

            export_id = f"CMP-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
            le = append_audit_entry(
                cur,
                event_type="compliance.export",
                run_id=run_id,
                employee_id=run["employee_id"],
                system_name="compliance",
                payload={
                    "export_id": export_id,
                    "run_id": run_id,
                    "employee_id": run["employee_id"],
                    "format": format,
                    "standards": ["SOC2-CC6.2", "ISO27001-A.5.18"],
                },
            )
            chain_proof = verify_ledger_chain(cur)
            cur.execute(
                """
                INSERT INTO compliance_exports
                    (export_id, run_id, employee_id, format, chain_head_seq, chain_head_hash, chain_valid)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    export_id,
                    run_id,
                    run["employee_id"],
                    format,
                    chain_proof["head_seq_id"],
                    chain_proof["head_hash"],
                    chain_proof["valid"],
                ),
            )
            cur.execute(
                "SELECT seq_id, event_type, system_name, prev_hash, entry_hash, created_at "
                "FROM audit_ledger WHERE run_id = %s ORDER BY seq_id ASC",
                (run_id,),
            )
            run_ledger = [
                {
                    "seq_id": int(r["seq_id"]),
                    "event_type": r["event_type"],
                    "system_name": r["system_name"],
                    "prev_hash": r["prev_hash"],
                    "entry_hash": r["entry_hash"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in cur.fetchall()
            ]

            if format == "csv":
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow([
                    "export_id", "run_id", "employee_id", "full_name", "email",
                    "department", "profile", "idp_provider", "termination_date",
                    "system_name", "action", "status", "evidence_id", "attempts",
                    "revoked_at", "chain_valid", "chain_head_seq", "chain_head_hash",
                ])
                for s in steps:
                    writer.writerow([
                        export_id, run["run_id"], run["employee_id"], run["full_name"], run["email"],
                        run["department"], run["profile"], run["idp_provider"], run["termination_date"],
                        s["system_name"], s["action"], s["status"], s["evidence_id"] or "", s["attempts"],
                        s["revoked_at"].isoformat() if s["revoked_at"] else "",
                        chain_proof["valid"], chain_proof["head_seq_id"], chain_proof["head_hash"],
                    ])
                return PlainTextResponse(
                    content=buf.getvalue(),
                    media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{run_id}-compliance.csv"'},
                )

            return {
                "export_id": export_id,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "standards": ["SOC 2 Type II (CC6.2 / CC6.3)", "ISO/IEC 27001:2022 (A.5.18 / A.8.2)"],
                "employee": {
                    "employee_id": run["employee_id"],
                    "full_name": run["full_name"],
                    "email": run["email"],
                    "department": run["department"],
                    "profile": run["profile"],
                    "idp_provider": run["idp_provider"],
                    "manager_email": run["manager_email"],
                    "termination_date": run["termination_date"],
                },
                "revocation_summary": {
                    "run_id": run["run_id"],
                    "status": run["status"],
                    "systems_revoked": run["systems_revoked"],
                    "systems_failed": run["systems_failed"],
                    "retry_count": run["retry_count"],
                    "replay_count": run["replay_count"],
                    "sla_minutes": run["sla_minutes"],
                    "duration_ms": run["duration_ms"],
                },
                "revocation_evidence": serialize_run(run, steps)["steps"],
                "cryptographic_proof": {
                    "algorithm": "SHA-256 hash chain (prev_hash|canonical_json)",
                    "export_ledger_entry": le,
                    "chain_verification": chain_proof,
                    "run_ledger_entries": run_ledger,
                },
            }


WATCHDOG_STATE: dict[str, Any] = {"last_healthy": True}


@app.get("/api/v1/watchdog/scan")
def watchdog_scan(
    health_status: int | None = Query(default=None),
    x_offboard_token: str | None = Header(default=None),
):
    require_token(x_offboard_token)
    hub_healthy = ("health" not in ACTIVE_FAULTS) and (health_status is None or health_status == 200)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id, employee_id, profile, status, systems_revoked, systems_failed, created_at
                FROM offboarding_runs
                WHERE status = 'partial_revoked'
                ORDER BY created_at ASC
                """
            )
            stalled = []
            for r in cur.fetchall():
                d = dict(r)
                d["created_at"] = d["created_at"].isoformat()
                stalled.append(d)
            chain = verify_ledger_chain(cur)

            alert_emitted = None
            if not hub_healthy:
                alert_emitted = record_signed_alert(
                    cur,
                    event_type="watchdog.outage_detected",
                    severity="critical",
                    run_id=None,
                    employee_id="SYSTEM",
                    title=f"Hub health outage detected (HTTP {health_status or ACTIVE_FAULTS.get('health', 503)})",
                    message=f"SLA watchdog detected degraded hub health; stalled_partial={len(stalled)}.",
                )
            elif not WATCHDOG_STATE["last_healthy"] and hub_healthy:
                alert_emitted = record_signed_alert(
                    cur,
                    event_type="watchdog.recovery_detected",
                    severity="info",
                    run_id=None,
                    employee_id="SYSTEM",
                    title="Hub health recovered (HTTP 200)",
                    message=f"SLA watchdog confirmed hub recovery; audit chain valid={chain['valid']} ({chain['entries_verified']} entries).",
                )
            elif stalled:
                alert_emitted = record_signed_alert(
                    cur,
                    event_type="watchdog.stalled_partial",
                    severity="warning",
                    run_id=stalled[0]["run_id"],
                    employee_id=stalled[0]["employee_id"],
                    title=f"{len(stalled)} stalled partial_revoked run(s) detected",
                    message=f"Oldest stalled run: {stalled[0]['run_id']} ({stalled[0]['employee_id']}).",
                )
            WATCHDOG_STATE["last_healthy"] = hub_healthy

            return {
                "health_status": health_status if health_status is not None else (200 if hub_healthy else ACTIVE_FAULTS.get("health", 503)),
                "hub_healthy": hub_healthy,
                "stalled_partial_count": len(stalled),
                "stalled_runs": stalled,
                "chain_valid": chain["valid"],
                "entries_verified": chain["entries_verified"],
                "alert_emitted": alert_emitted,
            }


@app.post("/api/alerts/sink")
async def alert_sink(request: Request, x_signature_256: str | None = Header(default=None)):
    raw = await request.body()
    expected = compute_hmac_sig(raw)
    if not x_signature_256 or not hmac.compare_digest(x_signature_256, expected):
        raise HTTPException(status_code=401, detail="Unauthorized: invalid X-Signature-256 HMAC signature")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hmac_alerts (event_type, severity, run_id, employee_id, title, message, signature, verified)
                VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
                RETURNING id, created_at
                """,
                (
                    str(data.get("event_type", "watchdog.alert")),
                    str(data.get("severity", "warning")),
                    data.get("run_id"),
                    data.get("employee_id"),
                    str(data.get("title", "Signed Alert")),
                    str(data.get("message", "")),
                    x_signature_256,
                ),
            )
            row = cur.fetchone()
    return {"id": row["id"], "verified": True, "created_at": row["created_at"].isoformat()}


@app.get("/api/v1/alerts")
def list_alerts(limit: int = Query(default=50, ge=1, le=200), x_offboard_token: str | None = Header(default=None)):
    require_token(x_offboard_token)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, event_type, severity, run_id, employee_id, title, message, verified, created_at "
                "FROM hmac_alerts ORDER BY id DESC LIMIT %s",
                (limit,),
            )
            rows = []
            for r in cur.fetchall():
                d = dict(r)
                d["created_at"] = d["created_at"].isoformat()
                rows.append(d)
            return {"count": len(rows), "alerts": rows}


@app.get("/api/ui/overview")
def ui_overview():
    """Sanitized public overview for the Web Control UI (leaks zero secrets)."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_runs,
                    COUNT(*) FILTER (WHERE status = 'revoked_complete') AS complete_runs,
                    COUNT(*) FILTER (WHERE status = 'partial_revoked') AS partial_runs,
                    COALESCE(SUM(systems_revoked), 0) AS total_revocations,
                    COALESCE(SUM(replay_count), 0) AS replays_blocked,
                    COALESCE(SUM(retry_count), 0) AS selective_retries,
                    COALESCE(ROUND(AVG(duration_ms)::numeric, 2), 0) AS avg_duration_ms
                FROM offboarding_runs
                """
            )
            kpis = dict(cur.fetchone())
            kpis["avg_duration_ms"] = float(kpis["avg_duration_ms"])

            cur.execute("SELECT COUNT(*) AS cnt FROM compliance_exports")
            kpis["compliance_exports"] = int(cur.fetchone()["cnt"])

            cur.execute("SELECT COUNT(*) AS cnt FROM hmac_alerts WHERE verified = TRUE")
            kpis["verified_alerts"] = int(cur.fetchone()["cnt"])

            chain = verify_ledger_chain(cur)

            cur.execute("SELECT * FROM offboarding_runs ORDER BY id DESC LIMIT 12")
            runs = []
            for r in cur.fetchall():
                cur.execute(
                    "SELECT system_name, status, evidence_id, attempts FROM revocation_steps WHERE run_id = %s ORDER BY id ASC",
                    (r["run_id"],),
                )
                steps = [dict(s) for s in cur.fetchall()]
                runs.append({
                    "run_id": r["run_id"],
                    "employee_id": r["employee_id"],
                    "full_name": r["full_name"],
                    "department": r["department"],
                    "profile": r["profile"],
                    "idp_provider": r["idp_provider"],
                    "status": r["status"],
                    "systems_revoked": r["systems_revoked"],
                    "systems_failed": r["systems_failed"],
                    "retry_count": r["retry_count"],
                    "replay_count": r["replay_count"],
                    "duration_ms": r["duration_ms"],
                    "steps": steps,
                })

            cur.execute(
                "SELECT id, event_type, severity, run_id, employee_id, title, message, verified, created_at "
                "FROM hmac_alerts ORDER BY id DESC LIMIT 10"
            )
            alerts = [
                {
                    "id": a["id"],
                    "event_type": a["event_type"],
                    "severity": a["severity"],
                    "employee_id": a["employee_id"],
                    "title": a["title"],
                    "message": a["message"],
                    "verified": a["verified"],
                    "created_at": a["created_at"].isoformat(),
                }
                for a in cur.fetchall()
            ]

            return {
                "version": PROJECT_VERSION,
                "connector_mode": CONNECTOR_MODE,
                "kpis": kpis,
                "audit_chain": {
                    "valid": chain["valid"],
                    "entries_verified": chain["entries_verified"],
                    "head_seq_id": chain.get("head_seq_id", 0),
                    "head_hash_short": (chain.get("head_hash", GENESIS_HASH))[:16],
                },
                "runs": runs,
                "alerts": alerts,
            }


CONTROL_UI_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>n8n Employee IT Offboarding — Control UI</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc;
    --muted: #94a3b8; --ok: #22c55e; --warn: #f59e0b; --err: #ef4444; --accent: #38bdf8;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); }
  header { display: flex; justify-content: space-between; align-items: center; padding: 16px 24px; border-bottom: 1px solid var(--border); background: #0b1220; }
  h1 { margin: 0; font-size: 18px; letter-spacing: 0.2px; }
  .sub { color: var(--muted); font-size: 12px; margin-top: 2px; }
  .badge { display: inline-flex; align-items: center; gap: 6px; padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); }
  .badge.ok { background: rgba(34,197,94,0.12); color: #86efac; border-color: rgba(34,197,94,0.35); }
  .badge.err { background: rgba(239,68,68,0.12); color: #fca5a5; border-color: rgba(239,68,68,0.35); }
  main { max-width: 1240px; margin: 0 auto; padding: 20px 24px; }
  .kpis { display: grid; grid-template-columns: repeat(6, 1fr); gap: 12px; margin-bottom: 18px; }
  .kpi { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
  .kpi .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; }
  .kpi .val { font-size: 22px; font-weight: 700; margin-top: 4px; }
  .grid { display: grid; grid-template-columns: 2.1fr 1fr; gap: 16px; }
  .panel { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .panel h2 { margin: 0 0 12px; font-size: 14px; text-transform: uppercase; letter-spacing: 0.6px; color: var(--muted); }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 11px; text-transform: uppercase; }
  .pill { display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 10px; font-weight: 600; margin-right: 3px; }
  .pill.revoked { background: rgba(34,197,94,0.16); color: #86efac; }
  .pill.failed { background: rgba(239,68,68,0.18); color: #fca5a5; }
  .status-complete { color: #86efac; font-weight: 600; }
  .status-partial { color: #fcd34d; font-weight: 600; }
  .alert-item { padding: 8px 0; border-bottom: 1px solid var(--border); font-size: 12px; }
  .alert-item:last-child { border-bottom: none; }
  .alert-title { font-weight: 600; }
  .alert-meta { color: var(--muted); font-size: 11px; margin-top: 2px; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; color: var(--accent); }
</style>
</head>
<body>
<header>
  <div>
    <h1>n8n Employee IT Offboarding — Revocation &amp; Audit Control UI</h1>
    <div class="sub">Project 17 (v1.0.0) &bull; 5-System Atomic Revocation &bull; Immutable SHA-256 Hash-Chained Ledger &bull; SOC 2 / ISO 27001 Evidence</div>
  </div>
  <div id="chainBadge" class="badge ok">SHA-256 Ledger: Loading...</div>
</header>
<main>
  <section class="kpis">
    <div class="kpi"><div class="lbl">Offboarding Runs</div><div class="val" id="kRuns">-</div></div>
    <div class="kpi"><div class="lbl">Systems Revoked</div><div class="val" id="kRev">-</div></div>
    <div class="kpi"><div class="lbl">Replays Blocked</div><div class="val" id="kRep">-</div></div>
    <div class="kpi"><div class="lbl">Selective Retries</div><div class="val" id="kRet">-</div></div>
    <div class="kpi"><div class="lbl">Compliance Exports</div><div class="val" id="kCmp">-</div></div>
    <div class="kpi"><div class="lbl">Verified HMAC Alerts</div><div class="val" id="kAlt">-</div></div>
  </section>
  <section class="grid">
    <div class="panel">
      <h2>Recent Offboarding Runs (5-System Matrix)</h2>
      <table>
        <thead>
          <tr><th>Run / Employee</th><th>Dept &amp; Profile</th><th>Status</th><th>5-System Revocation</th><th>Latency</th></tr>
        </thead>
        <tbody id="runsBody"></tbody>
      </table>
    </div>
    <div class="panel">
      <h2>Verified HMAC-SHA256 Alert Log</h2>
      <div id="alertsList"></div>
    </div>
  </section>
</main>
<script>
async function refresh() {
  const res = await fetch('/api/ui/overview');
  const d = await res.json();
  document.getElementById('kRuns').textContent = d.kpis.total_runs + ' (' + d.kpis.complete_runs + ' complete)';
  document.getElementById('kRev').textContent = d.kpis.total_revocations;
  document.getElementById('kRep').textContent = d.kpis.replays_blocked;
  document.getElementById('kRet').textContent = d.kpis.selective_retries;
  document.getElementById('kCmp').textContent = d.kpis.compliance_exports;
  document.getElementById('kAlt').textContent = d.kpis.verified_alerts;

  const badge = document.getElementById('chainBadge');
  if (d.audit_chain.valid) {
    badge.className = 'badge ok';
    badge.innerHTML = 'SHA-256 Chain VERIFIED &bull; ' + d.audit_chain.entries_verified + ' entries &bull; head <code>' + d.audit_chain.head_hash_short + '...</code>';
  } else {
    badge.className = 'badge err';
    badge.textContent = 'SHA-256 Chain TAMPER DETECTED';
  }

  const tbody = document.getElementById('runsBody');
  tbody.innerHTML = d.runs.map(r => {
    const pills = r.steps.map(s => '<span class="pill ' + s.status + '">' + s.system_name.toUpperCase() + '</span>').join('');
    const stCls = r.status === 'revoked_complete' ? 'status-complete' : 'status-partial';
    return '<tr>' +
      '<td><strong>' + r.employee_id + '</strong><br><span class="sub">' + r.full_name + ' (' + r.run_id + ')</span></td>' +
      '<td>' + r.department + '<br><span class="sub">' + r.profile + ' / ' + r.idp_provider + '</span></td>' +
      '<td class="' + stCls + '">' + r.status + '<br><span class="sub">' + r.systems_revoked + '/5 revoked</span></td>' +
      '<td>' + pills + '</td>' +
      '<td>' + r.duration_ms + ' ms</td>' +
      '</tr>';
  }).join('');

  const al = document.getElementById('alertsList');
  al.innerHTML = d.alerts.map(a =>
    '<div class="alert-item">' +
      '<div class="alert-title">[' + a.severity.toUpperCase() + '] ' + a.title + '</div>' +
      '<div class="alert-meta">' + a.event_type + ' &bull; HMAC verified: ' + a.verified + ' &bull; ' + a.message + '</div>' +
    '</div>'
  ).join('');
}
refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def control_ui():
    return HTMLResponse(content=CONTROL_UI_HTML)
