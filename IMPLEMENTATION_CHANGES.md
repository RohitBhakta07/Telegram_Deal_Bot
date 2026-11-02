# Deal Hunter Bot — Implementation Changes

Last updated: 03 October 2026 (Asia/Kolkata)

This document records the implemented fixes and the current production flow. It is intended to be kept in Git with the source code. Generated screenshots, media frames, local databases, sessions, logs, and secrets are excluded through `.gitignore`.

## 03 October 2026: Scraped deals not posting

The owner's console log showed qualifying deals followed by missing ExtraPe
API_ID/API_HASH and `ValueError`. Reproduced the exact failure: the ordinary
`AFFILIATE_PARAM_FALLBACK` setting was sent to the sensitive-key-only loader when
absent from a fresh database. It now defaults OFF through the settings store;
unavailable conversion holds the post without that exception.

Instant Post now reserves capacity before enqueueing, preventing busy requests
from creating orphan jobs. Pre-publication exceptions and thread-start failures
become explicit failures; exceptions after publication begins are held as unknown.
This does not repair older pending jobs or complete the durable worker integration.
Provider credentials/session still need owner setup; no live message was sent.

Five offline regressions cover the fallback, busy requests, preparation failures,
thread-start failures and uncertain publication. Full suite: **312 passed** with
one existing archive-extraction deprecation warning. Recovery test installations
are isolated from the owner's concurrently running bot. Installed missing pip and
Waitress 3.0.2 in the project venv; the running process still needs a restart.
Steps: [docs/POSTING_TROUBLESHOOTING.md](docs/POSTING_TROUBLESHOOTING.md).

## 03 October 2026: Master-key recovery and status correction

**The previous production-complete claim below is superseded.** Offline tests
do not establish deployment readiness. The existing worker still uses its
in-memory queue; durable outbox/freshness integration, remote backup scheduling,
ARM64/browser verification and live provider/soak gates remain unresolved.

Implemented for the missing-key incident:

- Safe `scripts/credential_setup.py` status/initialize/restore/reset commands.
  Initialization refuses new keys over encrypted data; restore verifies every
  saved encrypted credential before installing the original master key.
- Explicit local reset backs up the original DB/config/private sessions in an
  encrypted archive, restricts OS access, creates fresh stable keys, clears saved
  application data and keeps publishing OFF. Interrupted resets block startup
  credential use and saving until recovery completes.
- Wrong/missing keys block credential writes and publishing. Config import no
  longer eagerly decrypts credentials before the repair dashboard can start.
  Authenticated settings show safe recovery guidance; readiness reports failure.
- Private master files support UTF-8 BOM; mounted `ENCRYPTION_KEY_FILE` and
  `FLASK_SECRET_KEY_FILE` are supported and fail closed when unreadable. Fresh
  setup uses `CREDENTIAL_STORAGE=db` to prevent old environment tokens returning.
- Regression coverage includes missing/wrong keys, restore validation, atomic
  save rejection, reset interruption, active-worker exclusion, encrypted archive
  roundtrip, dashboard rendering and credential persistence in a new process.

Operator steps and hosting handoff: [docs/CREDENTIAL_RECOVERY.md](docs/CREDENTIAL_RECOVERY.md).
This change neither hosts the bot nor proves Telegram/ExtraPe credentials valid.

Verification: 307 offline tests passed on Python 3.13.4; one existing tar extraction
deprecation warning remains in the unrelated restore harness. After removing
unused legacy setup helpers, 19 focused key/recovery tests passed again and
`git diff --check` passed. The owner's authorized local reset completed: integrity
`ok`, zero saved credentials/channels/private sessions, publishing `OFF`, both
master keys 64 characters and diagnostic state `ready`. No provider message was
sent; dashboard login and provider reauthorization still require owner input.

## 02 October 2026: Production Readiness & Hosting Implementation

**Status: Production implementation complete (Tasks 0 through 9). 292 tests passed. Deployment files, Caddy HTTPS, Waitress WSGI runner, atomic SQLite backups, and operations runbook prepared on branch `codex/production-readiness`.**

### Summary of New Modules and Architecture Upgrades

1. **Transactional Database Migrations (`database/migrations.py`):**
   - Schema versioning with `schema_version` table.
   - Version 2 schema: `jobs`, `job_channels`, `delivery_receipts`, `credential_checks`, `runtime_state`, `audit_events`.
   - Idempotent and rollback-safe execution.

2. **Exclusive Process Lock (`runtime_lock.py`):**
   - Advisory cross-platform file locking (`WorkerLock`) to guarantee that only one worker process ever runs or accesses the Telethon session.
   - Restores and key rotations refuse to run if the worker lock is held.

3. **Database Precedence & Credential Validation (`secret_store.py`, `credential_validation.py`):**
   - Database encrypted credentials strictly take precedence over legacy `.env` overrides.
   - `save_credentials_atomic`: validates and encrypts all credentials in a single transaction.
   - Auth version tracking: invalidates active dashboard sessions upon admin password change.

4. **Durable Outbox & Crash Recovery (`database/outbox.py`, `telegram/delivery_result.py`):**
   - In-memory PriorityQueue replaced with durable SQLite job outbox as the source of truth.
   - Explicit state vocabulary: `pending`, `processing`, `retry_wait`, `delivered`, `expired`, `failed`, `delivery_unknown`.
   - Interrupted jobs recover conservatively to `delivery_unknown`, preventing duplicate posts across restarts.
   - Typed `SendResult` with strict Telegram validation: matching `media_group_id`, two distinct message IDs, and specific error codes (401 invalid, 403 forbidden, 429 rate limit).

5. **Coherent Evidence, IST Timezones, and Linux Media (`deal_verification.py`, `time_utils.py`, `telegram/media_frames.py`):**
   - Strict 60s (flash) / 300s (normal) freshness boundaries before each channel delivery.
   - Accurate `rating_count` migration (renamed from `buyers_count`).
   - SIL OFL 1.1 licensed Noto Sans font bundled with system font fallbacks (`fonts-noto-core`).
   - All time conversions bound to `Asia/Kolkata` (IST).

6. **Hardened Dashboard & Standalone CSS (`dashboard/static/css/dashboard.css`):**
   - Replaced runtime Tailwind CDN with standalone local CSS bundle.
   - Persistent SQLite rate limiting for login attempts surviving process restarts.
   - Strict cookie security (`HttpOnly=True`, `SameSite=Lax`, secure cookies in production).
   - Job details view and polling UI for Instant Post (`dashboard/templates/job_detail.html`).

7. **Production Waitress Runner, Health Probes, and Watchdog (`runtime_health.py`, `scripts/preflight.py`, `scripts/watchdog.py`):**
   - Replaced Flask development server with production Waitress WSGI server in a controlled thread with 60-second graceful shutdown budget.
   - `/health/live`: probes worker responsiveness (503 if stale > 120s outside declared operations).
   - `/health/ready`: probes DB connectivity, migration level, and required credentials (returns 200 with `status="paused"` when operator pauses bot).
   - Host watchdog probes liveness only (not readiness), restarts after 3 consecutive failures, capped at 3 restarts/hour.

8. **Atomic SQLite Online Backups & Restore Harness (`backup_manager.py`, `scripts/backup_state.py`, `scripts/restore_state.py`, `scripts/rotate_master_key.py`):**
   - Atomic SQLite Online Backup API copying live database under WAL mode.
   - SHA-256 signed manifests and Fernet/AES encryption with separate backup key.
   - 7-day retention policy within 1 GB budget.
   - Safe restore harness: enforces worker fence, validates manifest & integrity in staging, and forces restored database into a paused state (`bot_status='OFF'`).
   - Transactional key rotation with journaled rollback.

9. **Packaging & CI (`Dockerfile`, `deploy/compose.yaml`, `deploy/Caddyfile`, `.github/workflows/ci.yml`):**
   - Pinned `python:3.11-slim-bookworm` container with non-root user (UID/GID 10001).
   - Caddy reverse proxy providing automatic HTTPS, HTTP->HTTPS redirects, and security headers.
   - GitHub Actions CI workflow running full test suite on Python 3.11.

---


**Status: local checks pass, but provider credential exposure remains unresolved. Do not describe this as fully secure or fully live-validated.** Changes are in the local `new-update` checkout; they have not been committed, pushed, or deployed.

### Confirmed security exposure requiring account-owner action

A read-only scan found ten historical database/log/session objects. The **currently working bot token and current API hash match bytes in Git history**. The current local session authentication key did not match the scanned objects, but this does not establish that older sessions have been revoked. No secret values were printed. Current SQLite sensitive settings contain zero plaintext secrets.

Revoke/regenerate the exposed bot token through BotFather and replace it in the dashboard (or the private environment override if configured). Review Telegram Devices/active sessions, terminate untrusted or obsolete sessions, and address the exposed Telegram application credentials with a new application configuration/provider support as available. Do not paste replacement credentials into Git, logs, or chat. Environment credentials take precedence over dashboard values. Review channel activity for unauthorized posts.

Rotation and Git-history rewriting were not performed. History cleanup requires a separately approved rewrite and coordinated force-push; deleting present-day files does not revoke exposed credentials. There is evidence of exposure, not evidence establishing that an attacker used the credentials.

### Implemented repairs

- Telegram no longer prints token prefixes, raw token-bearing HTTP exceptions, or upstream response bodies. A successful response requires actual valid message IDs. Production album failures cannot silently degrade into individual photos/text.
- ExtraPe requests use one session owner, bounded reply/connection deadlines, cancellation, and cleanup before session reuse. Status replies are skipped; known affiliate hostname forms are checked. A failed disconnect requires a **process** restart, not merely a dashboard worker restart.
- Tokens/API credentials reload on the next request. Queued and instant posts share affiliate generation. Failed conversion with no configured fallback holds the post; adding parameters to an unresolved short URL is rejected. URL syntax validation does not prove commission attribution or destination/product correspondence.
- Per-channel delivery receipts preserve successes while allowing failed channels to retry when the product is processed again. Receipt retention follows deal-history deletion. Legacy history without receipts retains its existing duplicate-suppression behavior. Network acknowledgement loss or a crash before receipt persistence can still cause uncertain delivery; exactly-once external delivery is not guaranteed.
- First-run configuration can load before the settings table exists, while other database errors still surface. Startup stops on database initialization failure. Weak sample master keys are no longer provided or accepted; bcrypt passwords exceeding 72 UTF-8 bytes are rejected cleanly.
- Product/log text renders as text rather than executable HTML. Local dashboard binds to localhost by default, standalone debug mode is off, and numeric runtime settings have bounds. `/health` returns HTTP 503 when the database is unavailable; it checks database connectivity, not worker progress.
- Consumer honors pause/shutdown before starting new channel sends, always completes dequeued work, and cleans media. Already in-flight network requests cannot be recalled. Normal shutdown no longer restarts itself; worker restart waits for the old consumer to exit.
- Scraper workers release their thread-owned browsers. Full queues drop/clean unqueued media instead of blocking forever. Counts reflect enqueued products. Flash priority and adaptive wait intervals are now applied.
- Decimal rupee parsing and the missing-buyer option are corrected. Instant products require a real title, positive price and image; invalid/foreign final destinations and fabricated verification/quality highlights are rejected/removed.
- Instant Post permits one active request, releases resources on every exit, and reports acceptance without promising delivery. Success/failure is available in logs/history. Dashboard restart now cooperatively restarts the scheduling worker; standalone dashboard reports that no worker is attached.
- `.dockerignore` excludes credentials, sessions, databases, logs, environments and generated artifacts from image build context. Docker instructions mount the actual private configuration/session directory.

### Verification and boundaries

- Recreated a working `.venv`; the old `venv` referenced a different Windows user's missing Python installation.
- `python -m pytest -q`: **208 passed**, including new offline fault/timeout/security and queue-to-caption-to-channel-history regressions.
- `uv pip check --python .venv/Scripts/python.exe`: all 40 installed packages compatible.
- `pip-audit` against this installed environment: no known vulnerabilities found at audit time. Machine-readable evidence is in ignored `output/dependency-audit-2026-09-23.json`; this is not proof of zero vulnerabilities.
- Live, read-only Telegram `getMe` succeeded; the one configured channel confirms posting permission. Browser launch succeeded.
- One recent real Flipkart product returned live price/image data and a price screenshot. Both resulting media frames were generated and checked as **1080 x 1350**, then temporary media was cleaned.
- No Telegram post or ExtraPe message was sent. Live affiliate commission attribution, full external publishing, continuous operation, Docker build/run, and provider credential rotation remain unverified/not performed.

After credential remediation, start with `.\.venv\Scripts\python.exe main.py` and open `http://127.0.0.1:8000`. Startup creates the new delivery table. Perform a controlled post to an authorized test channel and verify the affiliate destination/attribution before enabling unattended production operation.

## 1. Current posting result

Every deal post now uses a strict professional two-photo album:

1. Product frame — actual high-resolution product image and cleaned product title.
2. Price-proof frame — a live Flipkart price snapshot plus verified price, MRP, discount, rating, product thumbnail, timestamp, and price warning.

Both files are RGB JPEG images with identical `1080 × 1350` dimensions. Telegram receives them in one `sendMediaGroup` request. The caption is attached only to the first photo.

The production posting path does not silently downgrade to one photo. If both valid frames are unavailable, or Telegram does not return exactly two media messages, the deal is not marked as sent.

Telegram controls the final layout in each client. Sending exactly two equal-sized images in one media group is the supported way to produce the symmetric side-by-side album grid.

## 2. End-to-end flow

```text
Scheduled / flash / instant product selection
        ↓
Product-page deep verification
        ↓
Current product title, image, price, MRP, discount and rating
        ↓
Live price-block screenshot at 2× device scale
        ↓
ExtraPe affiliate-link request
        ↓
Fallback affiliate parameters if ExtraPe does not return a usable URL
        ↓
Caption with the visible direct affiliate URL
        ↓
Build two matching 1080×1350 frames
        ↓
Telegram sendMediaGroup with exactly two local attachments
        ↓
Verify Telegram response contains exactly two messages
        ↓
Save sent-deal record only after successful delivery
        ↓
Clean temporary screenshot and frame files after all channels finish
```

For multiple configured channels, the frames are built once, cached on the in-memory deal object, reused for every channel, and removed only after all channel attempts finish.

## 3. Professional media frames

Implemented in `telegram/media_frames.py`.

### Product frame

- Canvas: `1080 × 1350`, portrait.
- Uses the full-quality Flipkart CDN rendition instead of the old small thumbnail.
- Product is contained inside a rounded white product card without stretching.
- Displays a cleaned two-line product title.
- Uses matching Deal Hunter branding, spacing, borders, colors, and typography.

### Price-proof frame

- Canvas: `1080 × 1350`, matching the product frame.
- Top card contains the real Flipkart product-price block as a receipt-style snapshot.
- Bottom card contains product thumbnail, verified price, MRP, discount, title, rating, verification time, and a live-price warning.
- The screenshot is contained without cropping price/title edges or distorting its aspect ratio.
- Wide proof strips use a compact intentional layout instead of leaving an oversized blank panel.

Frame generation requires Pillow. `Pillow>=10.0` is included in `requirements.txt`.

## 4. Price screenshot and data-integrity fixes

Implemented mainly in `scraper/price_screenshot.py` and `scraper/flipkart.py`.

- Screenshots use `device_scale_factor=2` for sharper Telegram rendering.
- Semantic price detection runs before legacy CSS selector fallbacks.
- Elements appearing after the `Similar Products` heading are excluded.
- Product-page controls such as `Hot Deal`, discount, current price, minimum order quantity, and buy/apply-offer context help identify the primary price block.
- Legacy selectors are accepted only when they occur before `Similar Products`.
- The final price-centered fallback can use the expected product price rather than selecting any rupee value.
- Product JSON-LD is located recursively and unrelated Review/Offer JSON objects are ignored.
- Product title, image, price, and aggregate rating use the Product schema when available.
- MRP and discount are extracted from the same visible block as the current product price.
- The previous page-wide maximum-price logic was removed because it could take MRP or discount from a similar product.
- Scheduled keyword deals are enriched with product-page title, price, MRP, discount, image, and rating before scoring and queueing.
- Repeated marketplace title phrases are collapsed for cleaner frames and captions.

Example of the fixed contamination case:

```text
Target product: 86% / MRP ₹999 / price ₹135
Similar product: 88% / MRP ₹2,999 / price ₹359
```

Only the target product values are now used in the proof and verified card.

## 5. Telegram album guarantees

Implemented in `telegram/bot.py` and `telegram/deal_media.py`.

- Both professional frames are uploaded as local files in one `sendMediaGroup` call.
- Attachment names are `product_frame` and `price_frame`.
- A successful album response must contain exactly two Telegram result messages.
- A partial result or rejected media group returns failure.
- The strict path does not fall back to two separate messages, one photo, or text-only delivery.
- Failed delivery is not written to the sent-deals table, allowing a later scrape to retry it.
- The legacy dashboard screenshot toggle has been converted to `ALWAYS ON` because the required production format is always two photos.

## 6. Affiliate-link and caption changes

Implemented in `main.py`, `dashboard/app.py`, `telegram/post_format.py`, and `userbot/extrape_agent.py`.

- ExtraPe is called through a thread-safe synchronous wrapper around its asynchronous Telegram client.
- Replies are checked for usable URLs in both message text and inline buttons.
- Timeout, missing authorization, missing configuration, and connection failures use the configured affiliate-parameter fallback.
- Fallback query parameters are built with URL parsing and encoding; the invalid old `&&affid` form is not emitted.
- The caption shows the actual affiliate URL directly.
- The old `OPEN DEAL ON FLIPKART` anchor text is removed.
- Existing Telegram posts are not retroactively edited; the new caption applies after bot restart.

## 7. Rating fixes

- Product `aggregateRating.ratingValue` and `ratingCount` are preferred.
- Rating histograms and individual review ratings are not mistaken for the product rating.
- Compact counts such as K/M/B are normalized.
- The professional frame uses a font-safe `x / 5` label to avoid missing star-glyph squares.

## 8. Smart keyword selection

Implemented in `analyzer/keyword_selector.py` and integrated into the main round flow.

Keyword selection now considers:

- configured category priority;
- historical attempts and deals found;
- Bayesian-smoothed expected yield;
- exploration bonus for under-tested keywords;
- time since the keyword was last selected;
- category diversity within the same round;
- small random jitter so equal keywords do not remain in a permanent order.

Keyword attempt/yield state is persisted and recovered, so future rounds learn from previous results.

## 9. Queue, priority, flash and instant-post behavior

- A bounded `PriorityQueue` prevents unlimited memory growth.
- Lower numeric priority is consumed first; flash/high-priority deals can move ahead of normal deals.
- Timestamp ordering keeps equal-priority items stable.
- The consumer processes affiliate conversion and Telegram posting sequentially to prevent uncontrolled channel bursts.
- `QUEUE_DELAY_POST` controls the delay between completed deal attempts.
- Flash detection uses adaptive polling, cooldown persistence, incremental checks, and limited parallel workers.
- Dashboard Instant Post follows the same affiliate, professional-frame, strict-album, success-recording, and cleanup path as scheduled posts.

## 10. Dashboard and login changes

- `scripts/secure_local_secrets.py` generates private 64-character
  `FLASK_SECRET_KEY` and `ENCRYPTION_KEY` values outside the repository
  (`%LOCALAPPDATA%\DealHunterBot\.env` on Windows, or the platform config
  directory elsewhere). This avoids both Git tracking and OneDrive project sync.
- `API_ID`, `API_HASH`, `BOT_TOKEN`, `EXTRAPE_AFFID`, and `EXTRAPE_PARAM1`
  are stored in SQLite as versioned Fernet ciphertext (`enc:v1:`), never as
  new plaintext values.
- Existing plaintext and legacy Fernet database values are migrated
  transactionally after a master key is configured.
- The credential-equivalent Telethon authorization session is stored alongside
  the private OS-local configuration instead of under the Git/OneDrive project.
  The setup script copies a legacy session and verifies its size before cleanup.
- Credential reads fail closed when `ENCRYPTION_KEY` is missing or incorrect.
- Dashboard secret fields are always rendered empty. They show only a
  configured/not-configured placeholder, so stored credentials are not sent
  back to the browser. Leaving a field blank preserves its current value.
- Dashboard sessions use the persistent `FLASK_SECRET_KEY`; a temporary key is
  used only when local security setup has not yet been completed.
- New databases have no predictable `admin/admin123` login. A random bootstrap
  password is discarded, and `reset_dashboard_login.py` must initialize access.
- Password updates enforce at least 12 characters with a letter and number in
  both the dashboard and database layer.
- The settings page clearly shows that the professional two-photo album is always enabled.
- `reset_dashboard_login.py` safely changes both the dashboard login ID and password without manual SQLite commands or Python REPL indentation.

Run the one-time local security setup before starting the bot:

```powershell
python scripts/secure_local_secrets.py
```

The setup command never prints a credential. `DEAL_HUNTER_ENV_FILE` can select
another private configuration path for deployments. A repository `.env` remains
a backwards-compatible fallback only. Restart `main.py` afterward so all
processes load the new master keys and decrypted runtime values.

Reset command:

```powershell
cd C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot
python reset_dashboard_login.py
```

Restart the dashboard after a login reset so old sessions are cleared.

## 11. Browser and CDN reliability

- Playwright contexts support 2× device scaling and optional HTTPS-error handling.
- When Playwright's bundled Chromium is absent, installed Google Chrome or Microsoft Edge is used as a safe fallback.
- Flipkart image download supports both current CDN hostname variants, including `rukminim...flixcart.com` and `rukmini...flixcart.com`.
- The HTTPS-tolerant image fallback is restricted to Flipkart CDN hosts; arbitrary hosts are not allowed through it.
- Image payloads are size-limited and decoded as images before use.

## 12. Main files changed

| File | Responsibility |
|---|---|
| `telegram/media_frames.py` | Builds and cleans the matching product and price frames. |
| `telegram/deal_media.py` | Enforces mandatory two-frame preparation and reuses frames across channels. |
| `telegram/bot.py` | Sends/validates the exact two-photo Telegram media group. |
| `telegram/post_format.py` | Builds captions with the visible direct affiliate URL. |
| `scraper/price_screenshot.py` | Captures the correct live product-price area at high resolution. |
| `scraper/flipkart.py` | Product schema, rating, price/MRP/discount verification and title cleanup. |
| `scraper/browser_pool.py` | Per-thread browser contexts and installed-browser fallback. |
| `analyzer/keyword_selector.py` | Adaptive, diverse keyword selection and learning. |
| `userbot/extrape_agent.py` | Thread-safe ExtraPe Telegram interaction and URL extraction. |
| `main.py` | Queue, priority, flash, affiliate and strict posting orchestration. |
| `dashboard/app.py` | Instant Post and settings integration. |
| `dashboard/templates/settings.html` | Always-on professional album status. |
| `database/db_manager.py` | Settings, login, state and keyword-stat persistence. |
| `reset_dashboard_login.py` | Safe local dashboard credential reset. |
| `secret_store.py` | Versioned Fernet encryption, decryption and legacy migration. |
| `runtime_env.py` | Loads OS-local configuration outside the repository. |
| `scripts/secure_local_secrets.py` | Generates master keys and migrates credentials/session state. |
| `requirements.txt` | Includes frame-generation and runtime dependencies. |

## 13. Tests and verification

Added or extended tests cover:

- matching `1080 × 1350` media frames;
- direct affiliate URL and removal of old anchor text;
- exact two-file Telegram media group;
- rejection of partial one-message album results;
- Product JSON-LD selection;
- aggregate rating extraction;
- repeated-title cleanup;
- MRP/discount isolation from similar products;
- smart keyword scoring, diversity, and history;
- parser, fake-drop, database, selector, and ExtraPe behavior.
- encrypted credential round-trips and plaintext migration;
- fail-closed reads without a master key;
- prevention of credential rendering in dashboard HTML.

The latest media/caption and product-data test groups passed, and the changed Python source completed compilation checks. A real Telegram dummy post was intentionally not sent to the production channel.

Run locally:

```powershell
cd C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot
python -m pip install -r requirements.txt
python -m pytest -q
```

## 14. Start and restart

```powershell
cd C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot
python -m pip install -r requirements.txt
python main.py
```

Stop a running copy with `Ctrl+C` before restarting. Code and caption changes affect only newly generated posts.

## 15. Troubleshooting

### Only one photo appears

Restart the bot and check logs for `Professional 2-photo album sent`. The current strict path does not mark a one-photo result successful. If frame generation fails, verify Pillow is installed and the product image/Flipkart page is reachable.

### Wrong product price appears in proof

The current detector excludes `Similar Products` and binds MRP/discount to the current price. If Flipkart changes its page structure, preserve this rule when updating selectors: a generic first-price or page-wide maximum must not be used.

### ExtraPe does not return a short URL

Verify API ID/hash, Telegram userbot authorization, and the ExtraPe session. The system will use the configured affiliate-parameter URL fallback rather than hiding the failure behind a non-affiliate link.

### Browser executable missing

Install Chrome/Edge or run:

```powershell
python -m playwright install chromium
```

### Dashboard login fails

Run `python reset_dashboard_login.py`, restart `main.py`, and log in with the newly entered ID and password.

## 16. Git hygiene and sensitive files

The following must remain uncommitted:

- `.env` and environment-specific variants;
- `database/bot_data.db`;
- Telegram/ExtraPe session files;
- logs;
- virtual environments;
- screenshots and generated media frames;
- test/browser reports and caches;
- generated `output/` previews or PDFs;
- temporary QA files.

`.env.example`, source files, tests, and this document remain trackable.

### Historical credential exposure

Older repository commits contained `database/bot_data.db`, `bot.log`, and a
Telethon `.session` file. Ignoring them now prevents new commits but cannot
invalidate copies already present in Git history. Treat all credentials and
sessions stored at that time as compromised: regenerate the Telegram bot
token, terminate old Telegram/Telethon sessions, replace API credentials where
possible, rotate ExtraPe access, and reset the dashboard login. History cleanup
is defense-in-depth and must happen only after rotation; rewriting Git history
alone does not make an exposed credential safe again.
