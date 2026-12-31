# Project 17 — Live Benchmark Summary (v1.0.0)

| Metric | Measured Result |
|---|---|
| 5-System Atomic Offboardings | **20/20 (100%)** — 100 systems revoked |
| E2E Offboarding Latency (p50 / p95 / mean) | **51.43 ms / 59.52 ms / 51.73 ms** |
| Sustained Throughput | **19.3 offboardings/s** |
| Duplicate Webhook Replay Guard | **10/10 blocked** (0 duplicates; p50 41.78 ms) |
| Fault-Injection Selective Retry (5 connectors) | **5/5 recovered** (20/20 healthy skipped, 0 duplicates; p50 44.86 ms) |
| SOC 2 / ISO 27001 Compliance Exports (JSON + CSV) | **5/5 verified** (p50 30.89 ms) |
| SHA-256 Hash-Chained Audit Ledger | **valid=true (164 entries verified in 10.16 ms)**; dry-run tamper detected at seq 1 |
| SLA Watchdog Outage (503) / Recovery (200) | **54.83 ms / 50.57 ms** |
| Verified HMAC-SHA256 Alerts | **40** |
| Live RAM Footprint (Standalone / Attach) | **970.35 MiB / 303.65 MiB** |
