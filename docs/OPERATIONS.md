# Operations Runbook — Deal Hunter Bot

Comprehensive operations guide for daily maintenance, backup management, disaster recovery, key rotation, and troubleshooting.

---

## 1. System Architecture & Observability

```text
[Internet Client / Browser]
          │
      HTTPS (443)
          ▼
     [ Caddy TLS ] ──────> [ Waitress WSGI ] ──────> [ Flask Dashboard ]
                            (Port 8000, 127.0.0.1)
                                      │
                         [ SQLite Database (WAL) ]
                         (/var/lib/deal-hunter/bot_data.db)
                                      │
               ┌──────────────────────┴──────────────────────┐
               ▼                                             ▼
       [ Worker Scheduler ]                          [ Durable Outbox ]
        (Flipkart Scraper)                         (Telegram 2-Photo Album)
```

### 1.1 Health Probes
- **`/health/live` (Liveness):**
  - Returns `HTTP 200` when worker thread is active, deliberately sleeping, or within declared bounded operation.
  - Returns `HTTP 503` if worker progress is stale > 120 seconds outside a declared operation, or if worker thread has died.
  - **Host Watchdog monitors `/health/live` exclusively.**
- **`/health/ready` (Readiness):**
  - Returns `HTTP 200` (`status: "ready"`) when database, migrations, and credentials permit normal operation.
  - Returns `HTTP 200` (`status: "paused"`) when bot is intentionally paused (`bot_status = 'OFF'`).
  - Returns `HTTP 503` if database is unavailable, master key is missing, or upstream provider is rejected (e.g. Telegram 401).
- **`/health/diagnostics` (Authenticated Telemetry):**
  - Requires admin login.
  - Returns uptime, current phase, staleness, outbox counts, disk usage, and credential presence without exposing secret values.

---

## 2. Backup & Retention Management

### 2.1 Automated Backups
The backup coordinator creates atomic encrypted snapshots of:
1. SQLite database (`bot_data.db`) using the online SQLite backup API.
2. Telethon session files.
3. Signed `manifest.json` containing SHA-256 hashes of all contents.

### 2.2 Manual Backup Command
```bash
python scripts/backup_state.py
```
Outputs:
- Archive name (e.g., `backup_20261002_023000.tar.enc`)
- SHA-256 checksum
- Database schema version
- List of files archived

### 2.3 Retention Policy
- Default retention: **7 days**.
- Total backup budget: **1 GB**.
- Backups older than 7 days are automatically pruned, keeping at least the latest backup.
- If total size exceeds 1 GB, oldest intermediate snapshots are automatically pruned.

---

## 3. Disaster Recovery Runbook

### 3.1 Prerequisite: Fence the Worker
Never restore a database while a worker process is active!
```bash
# Stop application container
docker compose -f deploy/compose.yaml stop app
```

### 3.2 Safe Restore Command
```bash
python scripts/restore_state.py /var/lib/deal-hunter/backups/backup_YYYYMMDD_HHMMSS.tar.enc
```
What `restore_state.py` does:
1. Checks `WorkerLock` to ensure no worker is running.
2. Decrypts archive in temporary staging directory.
3. Verifies SHA-256 checksums of all extracted files against `manifest.json`.
4. Runs `PRAGMA integrity_check` on the restored database.
5. **Forces `bot_status = 'OFF'`** so the bot starts in a paused state.
6. Saves a pre-restore backup of the existing database in `.pre_restore_backup_<timestamp>`.
7. Swaps verified files into `/var/lib/deal-hunter/`.

### 3.3 Post-Restore Reconciliation
1. Start the app container:
   ```bash
   docker compose -f deploy/compose.yaml start app
   ```
2. Log in to the web dashboard (`https://YOUR_DOMAIN/`).
3. Inspect recently sent deals against target Telegram channels.
4. Verify all channels and credentials.
5. Set Bot Status to **ON** when ready to resume publishing.

---

## 4. Master Key Rotation Runbook

To rotate the `ENCRYPTION_KEY` transactionally:
```bash
# Stop worker container
docker compose -f deploy/compose.yaml stop app

# Run key rotation tool
python scripts/rotate_master_key.py \
    --old-key "<CURRENT_OLD_KEY>" \
    --new-key "<NEW_STRONG_KEY_MIN_32_CHARS>"
```
Guarantees:
- Decrypts all sensitive credentials (`BOT_TOKEN`, `API_ID`, `API_HASH`, etc.) with old key.
- Re-encrypts with new key.
- Validates round-trip decryption of every record before committing.
- Updates `/etc/deal-hunter/production.env` with new key.
- If anything fails, rolls back cleanly to the pre-rotation state.

---

## 5. Troubleshooting & Error Codes

| Symptom / Code | Root Cause | Action |
|---|---|---|
| `/health/ready` returns 503 (`invalid_credentials`) | Telegram Bot Token revoked or invalid (HTTP 401) | Open BotFather in Telegram, generate new token, enter in Dashboard Settings. |
| Telegram send returns 403 Forbidden | Bot was removed from channel or lacks post rights | Check channel administrators, grant bot "Post Messages" permission. |
| Telegram send returns 429 Retry-After | Telegram rate limit hit | Bot automatically backs off by provider retry interval + 1s margin. No action needed. |
| `/health/live` returns 503 (`stale`) | Worker thread hung or frozen > 120s | Watchdog will trigger container restart after 3 consecutive failures. Check `bot.log`. |
| Watchdog restart cap reached | 3 restarts triggered within 1 hour | Check logs for persistent crash reason (e.g. out of memory, corrupted disk). |
