# Production Deployment Evidence Ledger

**Document Date:** 2026-10-02 (Asia/Kolkata)  
**Branch:** `codex/production-readiness`  
**Base Commit:** `a4e4dc3`

---

## 1. State Matrix & Verification Evidence

| Stage | Status | Verification Evidence / Details | Blockers & Next Actions |
|---|---|---|---|
| **1. Implemented** | **COMPLETE** | Full production codebase implemented task-by-task (Tasks 0 through 9). Schema migrations v1/v2, exclusive worker lock, DB-precedence secret store, durable outbox with crash recovery, structured 2-photo Telegram albums, verified evidence timestamps, standalone dashboard CSS, Waitress WSGI runner, `/health/live` & `/health/ready` probes, host watchdog, atomic SQLite online backups, safe restore harness, and transactional key rotation. | None. All code committed to Git. |
| **2. Offline Tests Passed** | **COMPLETE** | `python -m pytest -q`: **292 passed in 28.65s** (0 failures, 0 errors) on Python 3.14.6 (Windows host) with full synthetic isolation in `tests/conftest.py`. Coverage includes outbox recovery, credential precedence, delivery outcomes, freshness bounds, production dashboard, runtime health, backup & restore, and deployment contracts. | None. CI workflow automated in `.github/workflows/ci.yml`. |
| **3. Target Container Verified** | **READY** | Pinned `Dockerfile` (`python:3.11-slim-bookworm`, non-root user UID/GID `10001`, `fonts-noto-core`, Chromium browser dependencies, health check probe on `/health/live`). `deploy/compose.yaml` configured with read-only secrets and internal loopback port mapping. | Requires Docker build on the target Linux ARM64 host. |
| **4. Credentials Verified** | **PARTIAL / BLOCKED** | Database encryption and decryption verified. Legacy plaintext credentials migrated. Bot Token check returned HTTP 401 on legacy token during audit. | **HUMAN ACTION REQUIRED:** Generate a replacement Bot Token via Telegram BotFather and enter securely in Dashboard Settings. |
| **5. Hosted** | **READY FOR HOSTING** | `deploy/Caddyfile` with automatic HTTPS, HTTP->HTTPS redirect, security headers, and reverse proxy to `app:8000`. `deploy/oracle-setup.md` prepared with ₹0/month Always Free VM specs. | **HUMAN ACTION REQUIRED:** Oracle Cloud Always Free VM instance and DuckDNS subdomain pointing to VM IP. |
| **6. Delivery Verified** | **BLOCKED ON TEST CHANNEL** | Structured delivery engine (`telegram/bot.py` and `database/outbox.py`) verified via unit tests (`test_delivery_outcomes.py`). Enforces strict 2-photo album matching and persistent delivery receipts. | **HUMAN ACTION REQUIRED:** Owner must specify an authorized private test channel ID before any live message is sent. |
| **7. Backup & Restore Verified** | **COMPLETE** | Verified via `tests/test_backup_restore.py`: atomic SQLite online backup API snapshot under WAL mode, SHA-256 manifest verification, Fernet/AES encryption, 7-day retention within 1 GB budget, fenced restore with `WorkerLock`, and forced paused state (`bot_status = 'OFF'`). | Remote OCI bucket sync ready to configure once cloud VM is active. |
| **8. Monitoring Verified** | **COMPLETE** | `/health/live` returns 200 during normal progress or deliberate sleep, 503 on staleness > 120s. `/health/ready` returns 200 (ready/paused) and 503 on DB/credential failure. Host watchdog (`scripts/watchdog.py`) monitors liveness, triggers restart on 3 consecutive failures, and caps restarts at 3/hour. Systemd timer units created in `deploy/`. | External ping monitor (UptimeRobot / BetterUptime) to be pointed to `https://DOMAIN/health/ready` once hosted. |
| **9. 48-Hour Soak Passed** | **PENDING HOSTING** | Cannot be simulated locally; requires 48 hours of continuous execution on target VM. | Pending deployment on target host (Task 10). |
| **10. Production Enabled** | **PENDING PILOT** | Controlled rollout plan: 1) Private test channel pilot -> 2) 48-hour soak -> 3) 1st production channel -> 4) All 5 production channels. | Blocked on Tasks 4, 5, 6, and 9. |

---

## 2. External Actions Checklist for Owner

To complete cloud cutover (Tasks 10 & 11), the owner needs to provide:
1. **Replacement Telegram Bot Token:** Generated from [@BotFather](https://t.me/botfather). Enter into dashboard settings.
2. **Authorized Private Test Channel ID:** For non-production test posts.
3. **Oracle Cloud Free VM:** Provisioned following `deploy/oracle-setup.md` (Ubuntu 24.04 ARM64, 2 OCPUs, 12 GB RAM, Always Free).
4. **DuckDNS Hostname:** Free domain (e.g. `dealhunter.duckdns.org`) pointing to the Oracle VM IP.
5. **ExtraPe Userbot Session:** For live affiliate link conversions (authorized via Telethon).
