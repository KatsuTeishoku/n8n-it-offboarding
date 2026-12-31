-- Project 17: n8n Employee IT Offboarding (v1.0.0)
-- Internal PostgreSQL 16 schema: offboarding runs, 5-system revocation steps,
-- immutable SHA-256 hash-chained audit ledger, compliance exports, and HMAC alert sink.

CREATE TABLE IF NOT EXISTS offboarding_runs (
    id                  SERIAL PRIMARY KEY,
    run_id              TEXT NOT NULL UNIQUE,
    idempotency_key     TEXT NOT NULL UNIQUE,
    employee_id         TEXT NOT NULL,
    full_name           TEXT NOT NULL,
    email               TEXT NOT NULL,
    department          TEXT NOT NULL,
    profile             TEXT NOT NULL,
    idp_provider        TEXT NOT NULL,
    manager_email       TEXT NOT NULL,
    termination_date    TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'in_progress',
    systems_total       INTEGER NOT NULL DEFAULT 5,
    systems_revoked     INTEGER NOT NULL DEFAULT 0,
    systems_failed      INTEGER NOT NULL DEFAULT 0,
    retry_count         INTEGER NOT NULL DEFAULT 0,
    replay_count        INTEGER NOT NULL DEFAULT 0,
    sla_minutes         INTEGER NOT NULL DEFAULT 15,
    duration_ms         DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at        TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS revocation_steps (
    id                  SERIAL PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES offboarding_runs(run_id) ON DELETE CASCADE,
    system_name         TEXT NOT NULL,
    action              TEXT NOT NULL,
    status              TEXT NOT NULL,
    evidence_id         TEXT,
    detail              TEXT,
    attempts            INTEGER NOT NULL DEFAULT 1,
    latency_ms          DOUBLE PRECISION NOT NULL DEFAULT 0,
    revoked_at          TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, system_name)
);

-- Append-only SHA-256 hash-chained audit ledger
CREATE TABLE IF NOT EXISTS audit_ledger (
    seq_id              BIGSERIAL PRIMARY KEY,
    event_type          TEXT NOT NULL,
    run_id              TEXT,
    employee_id         TEXT,
    system_name         TEXT,
    prev_hash           TEXT NOT NULL,
    payload_json        TEXT NOT NULL,
    entry_hash          TEXT NOT NULL UNIQUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS compliance_exports (
    id                  SERIAL PRIMARY KEY,
    export_id           TEXT NOT NULL UNIQUE,
    run_id              TEXT NOT NULL REFERENCES offboarding_runs(run_id) ON DELETE CASCADE,
    employee_id         TEXT NOT NULL,
    format              TEXT NOT NULL,
    chain_head_seq      BIGINT NOT NULL,
    chain_head_hash     TEXT NOT NULL,
    chain_valid         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hmac_alerts (
    id                  SERIAL PRIMARY KEY,
    event_type          TEXT NOT NULL,
    severity            TEXT NOT NULL,
    run_id              TEXT,
    employee_id         TEXT,
    title               TEXT NOT NULL,
    message             TEXT,
    signature           TEXT NOT NULL,
    verified            BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_runs_status ON offboarding_runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_dept ON offboarding_runs(department);
CREATE INDEX IF NOT EXISTS idx_runs_profile ON offboarding_runs(profile);
CREATE INDEX IF NOT EXISTS idx_runs_created ON offboarding_runs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_steps_run ON revocation_steps(run_id);
CREATE INDEX IF NOT EXISTS idx_ledger_run ON audit_ledger(run_id);
CREATE INDEX IF NOT EXISTS idx_alerts_created ON hmac_alerts(created_at DESC);
