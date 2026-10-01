# Deal Hunter Bot — Implementation and Hosting Handoff

> For agentic workers: implement this plan task by task. Use your environment's executing-plans workflow if available; no particular agent, plugin, or proprietary tool is required. Do not require the user to install a planning skill. This document is equally usable in Google Antigravity, Codex, Claude Code, or another coding agent with repository and terminal access.

**Goal:** Make one owner's Telegram deal bot recoverable, accurate, observable, and deployable on free infrastructure, then verify a public HTTPS dashboard and controlled delivery to up to five channels.

**Architecture:** One Oracle Always Free Linux VM, one application process with a supervised worker and Waitress dashboard, persistent SQLite, a private Telethon session, Caddy HTTPS, and encrypted off-instance backups. No Supabase migration, public signup, or multi-customer rewrite.

**Tech stack:** Python 3.11, Flask, Waitress, SQLite, Playwright Chromium, Telethon, Requests, cryptography, Pillow, Docker Compose, Caddy, Oracle Object Storage, DuckDNS, and external HTTP monitoring.

**Spec:** This file is the authoritative, self-contained specification and implementation plan. No earlier chat or private agent memory is needed. User corrections override this plan; document any change in scope before implementing it.

**Document date:** 2026-10-01, Asia/Kolkata. Status: PLAN ONLY. Proposed files, APIs, migrations, deployment, and tests below are NOT already implemented.

## 1. Read this before working

### 1.1 Project and approved scope

- Original workspace: `C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2`.
- Actual repository: `C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot`.
- Last verified branch/commit: `new-update`, `a4e4dc3`. The working tree was clean before these handoff documents were added. Inspect again; never reset other work to match this baseline.
- On another machine, locate the checkout containing `main.py`, `database/db_manager.py`, and `dashboard/app.py`. All paths below are relative to that repository.
- One owner, one Telegram bot, one ExtraPe user session, four or five channels receiving the same qualifying deals.
- Public HTTPS dashboard accessible in an ordinary phone/PC browser.
- Strict two-photo Telegram album: matching 1080×1350 product and price-proof frames. Preserve current captions and features unless this plan explicitly changes their behavior.
- Budget is zero recurring cloud cost. Oracle first. No paid upgrade, paid trial dependency, payment transaction, paid proxy, or paid domain without explicit user authorization.
- The user wants execution and honest results, not another generic architecture proposal. Read code, implement, test, and deploy when prerequisites exist. Ask only for genuinely missing inputs.
- Do not rewrite the frontend framework, introduce Kubernetes/Redis/Postgres, or build multi-tenant accounts for this scope.
- Do not claim zero downtime, exactly-once delivery under every failure, or guaranteed affiliate commission attribution.

### 1.2 What has already been observed

These are dated audit observations, not continuing guarantees. Recheck after changes and before deployment.

| Observation from the 2026-10-01 audit | Consequence |
|---|---|
| 213 tests passed in 18.57 seconds in a clean temporary copy, Python 3.13.4 | Existing offline baseline is useful; target Python 3.11/Linux/ARM64 remains unverified. |
| All five sensitive DB settings were encrypted and decryptable | Do not reset the database or generate a replacement master key as a supposed persistence fix. |
| Live Telegram `getMe` returned HTTP 401 | Replacement token is a launch blocker. Never publish the old token in logs or chat. |
| One channel and three categories were configured | Discover their current values privately; ask only for additional target channel IDs. |
| A Telethon session file existed | Existence does not prove current authorization, ExtraPe conversion, or attribution. |
| Environment credential overrides a newly saved DB value | Reproduced with dummy values. Current real values had no such override, so this is a confirmed code defect but not proof of the user's current symptom. |
| `/health` returned 200 with no running worker | Endpoint availability is not worker readiness. |
| Queue is an in-memory PriorityQueue; failed items are removed | Restart recovery and deliberate retry are missing. |
| Telegram send and local receipt persistence are separate | A crash or timeout can leave an ambiguous delivery; automatic resend may duplicate it. |
| No queue freshness gate; frame label uses render-time `datetime.now()` | Old price proof can look newly verified. |
| Flask development server, secure-cookie flag unset, Tailwind runtime CDN | Public hosting requires production hardening and local static assets. |
| Media fonts point to Windows font files | Linux visual output must be explicitly fixed and checked. |
| Buyers filter uses product rating count | Correct terminology, model names, and migration compatibility. |
| Git history contains database/session paths | Rotate/revoke exposed provider credentials/session authorization as appropriate; `.gitignore` does not repair history. |
| Windows redirected stdout raised UnicodeEncodeError on an emoji | Set UTF-8 logging/output and test redirected startup. |

No Oracle VM, domain, current cloud account access, successful live album, ARM64 container build, or 48-hour soak test has been verified by this document.

### 1.3 Agent execution rules

1. Inspect Git status, repository instructions, runtime paths, and available tools before changing anything. Preserve unrelated changes.
2. Use a branch such as `codex/production-readiness` when isolation is appropriate. Do not copy real secrets into a worktree. Do not push, rewrite history, or force-push merely because you created commits.
3. Before migrating production state, create and verify a protected recovery backup. Test with synthetic state or a protected copy, not the live database/session.
4. Implement small tasks with failing regression tests first, then fixes, then relevant tests. Inspect failures rather than weakening assertions to make the suite green.
5. Continue independent local work while waiting for a human sign-in, token entry, or cloud access. A missing token does not block writing offline tests or deployment files.
6. Never print secret values, raw environment dumps, Telegram token URLs, session contents, or unredacted provider exception bodies.
7. No unauthorized posts to production channels. Ask the owner to identify a private test channel and the production rollout channels; existing channel configuration alone is not test-post authorization.
8. Keep `docs/PRODUCTION_EXECUTION_STATUS.md` updated at task boundaries: commit, completed tasks, evidence, failing checks, user inputs needed, and exact next step. It contains no secrets.
9. Make a security/code review pass before live rollout. Do not assume passing unit tests cover browser behavior or external providers.
10. State separately: implemented, unit-tested, container-tested, credentials-validated, deployed, delivery-tested, and soak-tested. Pending work must remain pending.

## 2. Missing inputs: discover first, ask only when needed

Do not send the user this entire list as a blocking questionnaire. Inspect the environment, then group the remaining questions by the next dependent action. Ask for resource identifiers or secure-entry completion, not raw secrets in chat.

| Requirement | Discover first | If absent, ask the user | Work that can continue |
|---|---|---|---|
| Source checkout | Current folder, project selection, Git roots | Open/attach the actual `deal-hunter-bot` repository | Read this plan |
| Oracle access | Authenticated browser/OCI CLI and existing resources, without dumping keys | Complete Oracle signup/login/MFA and identify the tenancy/home region | All local implementation/tests |
| Free capacity | Actual tenancy limits, existing usage, Always Free labels | Choose another eligible availability domain or retry later if no capacity | Container build and runbooks |
| SSH access | Existing VM address and authorized key paths | Provide host/user/public key or authorize public-key installation; private key stays local | Packaging |
| Replacement bot token | Sanitized `getMe` validation of the configured token | Generate a replacement in BotFather and enter it into the protected setup/dashboard field | Mocked integration tests |
| API ID/API hash | Encrypted existing DB settings | Enter missing values using protected local setup | Bot API-only tests |
| Telegram session | Authorized check under exclusive session access | Complete phone/OTP/2FA privately; review and revoke exposed old sessions | All non-Telethon tasks |
| Channels | Existing channel records and bot permissions | Give additional channel IDs/usernames and identify the private test channel | Queue and rendering tests |
| Affiliate account | Existing ExtraPe settings/session; safe read-only validation | Confirm permitted test conversion and verify attribution in their provider account | Failure-path testing |
| HTTPS hostname | Existing domain/DuckDNS setup | Sign in to DuckDNS; accept an available project hostname, or name their existing domain | Local dashboard testing |
| Admin password | Existing password hash; never retrieve plaintext | Set/change through a hidden interactive prompt | Server configuration |
| Backup access | OCI instance principal, compartment, private bucket | Sign in/authorize minimum bucket permissions | Local encrypted restore tests |
| Monitoring access | Existing monitoring account | Add/authorize external monitors and notification destination | Health endpoint/watchdog tests |
| Recovery key custody | Protected local key file and verified backup | Save the separate recovery key securely and confirm custody | Non-production tests |

Suggested concise question: "I can continue the implementation. To finish Telegram validation, please replace the revoked token in the protected setup screen and identify a private test channel. Do not paste the token here."

Account creation, OTP, MFA, payment-card verification, and provider console actions may require the human. Explain the specific dependency without repeatedly asking permission for already-approved routine work.

## 3. Locked architecture and operational defaults

```text
Owner browser ---- HTTPS ---- Caddy ---- internal HTTP ---- Waitress/Flask
                                                        same app process
                                                              |
                        persistent SQLite <---- durable worker/scheduler
                                                              |
                                          Playwright -> ExtraPe -> Telegram

Host watchdog -> liveness endpoint        External monitor -> readiness endpoint
App backup coordinator -> encrypted snapshot -> private OCI Object Storage
Recovery key -> separate protected owner-controlled storage
```

### 3.1 Host and runtime

- Primary target: Ubuntu 24.04 ARM64, Oracle A1 Flex, 2 OCPUs/12 GB RAM/50 GB boot disk **only if the actual account confirms eligibility and free headroom**. Never assume an old tutorial's quota.
- The account's home region determines eligible placement. Select an available home-region availability domain. Do not switch to a paid shape or another billable region automatically.
- Application image: Python 3.11 on a pinned Debian Bookworm base, exact Python dependencies, matching installed Playwright Chromium and OS libraries. Record the tested image digest.
- One application replica/process. Worker owns the main thread/signals; Waitress serves Flask in a controlled thread. Keep restart coordination compatible. Do not launch multiple WSGI worker processes.
- Compose services: `app` and `caddy`. `app` has no public port; optional host mapping is loopback-only for the watchdog. Caddy alone publishes 80/443.
- Fixed non-root app UID/GID 10001. Writable data belongs to that UID. Secrets file is read-only to the container, readable only by required service identities on host. Inspect actual bind-mount permissions; Compose secrets are not a magical encrypted secret vault.
- Separate persistent locations: `/var/lib/deal-hunter` for app data, `/etc/deal-hunter` for protected master configuration, and persistent Caddy data/config volumes. No database in image layers or Git/OneDrive.
- `DEAL_HUNTER_DATA_DIR=/var/lib/deal-hunter` and `DEAL_HUNTER_ENV_FILE=/run/secrets/deal_hunter_env` inside the container. `APP_ENV=production`, `TZ=Asia/Kolkata`, `PYTHONUTF8=1`, `PYTHONUNBUFFERED=1`.
- API credentials live encrypted in SQLite. The protected master file holds stable encryption/Flask keys and infrastructure settings, not competing copies of dashboard-managed credentials.
- Two scraper workers maximum initially; never scale Chrome concurrency based on an unmeasured memory estimate. Preserve round/long-break/flash intervals of 15/60/3 minutes as initial defaults. Minimum 15 seconds between deal jobs; at least one second between channel send attempts, with Telegram retry limits taking precedence.
- UTC epoch timestamps in new storage; convert to `Asia/Kolkata` at display/query boundaries. Use `zoneinfo` and provide tzdata where the OS lacks it.

### 3.2 Database and job contracts

Keep existing tables and add versioned, transactional migrations. Use a schema-version table; rerunning a migration must be harmless. WAL with `synchronous=FULL` for durable writes; bounded busy timeout. No network filesystem.

Create `database/outbox.py` as the sole owner of new job/delivery writes. Transactions are short and never remain open during HTTP/browser work.

Minimum new records:

| Record | Required fields / invariant |
|---|---|
| `jobs` | UUID id; product_key; original_url; kind (`normal`, `flash`, `instant`); priority; validated JSON payload; state; created_at; verified_at; expires_at; next_attempt_at; attempt_count; last_error_code. No secrets in payload. |
| `job_channels` | Job ID, canonical numeric channel ID, state, attempt_count, attempted_at, next_attempt_at, sanitized error, two Telegram message IDs and media_group_id on verified delivery; unique `(job_id, channel_id)`. |
| `delivery_receipts` | Unique `(product_key, channel_id)`; job ID, delivered_at, message IDs/group ID, evidence kind. Existing legacy receipts may lack IDs and must be labeled legacy. |
| `credential_checks` | Credential key, version, state, checked_at, sanitized code; credential changes invalidate their checks. Never store a returned credential value here. |
| `runtime_state` | Last main/consumer progress, expected next wake/deadline, last verification, next scan, last backup status, startup gates, session version. |
| `audit_events` | Time, admin identity, action, entity ID, sanitized reason; append events for credential changes and manual ambiguous-delivery decisions. |

- Product identity: prefer validated Flipkart PID; otherwise normalized product path retaining any variant/listing fields that distinguish the actual item, removing only known tracking parameters. Resolve allowed short links before deduplication; never strip arbitrary query fields or accept redirects to untrusted/private-network destinations.
- Legacy sent history is conservative suppression, not fabricated per-channel proof. Copy explicit old channel deliveries into legacy receipts. Entries with only global sent history remain a global legacy suppression set; do not infer exact delivery IDs.
- Suppress rediscovery for a delivered or `delivery_unknown` product/channel. Permit rediscovery after failed/expired jobs only when there is no receipt, unknown attempt, or active job for that target. Snapshot active target channels at enqueue; a removed/disabled channel is skipped at send time. Adding a channel does not automatically replay old history.
- New jobs default `pending`; claim with one transaction. State vocabulary: `pending`, `processing`, `retry_wait`, `delivered`, `expired`, `failed`, `delivery_unknown`. Channel rows are authoritative for partial success.
- Aggregate precedence: unresolved unknown => `delivery_unknown`; runnable targets => `pending`/`processing`/`retry_wait`; all targets delivered => `delivered`; otherwise terminal failure/expiry. Successful channels remain individually successful even if the job is not fully delivered.
- Recovery after an unexpected restart: channel marked processing with an attempted-send marker => unknown; job interrupted before any send marker => eligible for revalidation. Do not infer Telegram failure from a missing receipt.
- Canonical numeric channel IDs are obtained during validation. Usernames are display/input aliases, preventing aliases from creating duplicate target identities.

Required module interfaces (new, to implement):

```python
# database/outbox.py
enqueue_job(payload: dict, channel_ids: list[str], *, now: float) -> str
claim_next_job(*, now: float) -> dict | None
mark_attempt(job_id: str, channel_id: str, *, now: float) -> None
finish_attempt(job_id: str, channel_id: str, result: "SendResult", *, now: float) -> None
recover_interrupted_jobs(*, now: float) -> None
get_job(job_id: str) -> dict | None
resolve_unknown(job_id: str, channel_id: str, action: str,
                reason: str, actor: str, *, now: float) -> None

# telegram/delivery_result.py
@dataclass(frozen=True)
class SendResult:
    outcome: str  # delivered | retryable | invalid_credentials | forbidden | rejected | unknown
    message_ids: tuple[int, ...] = ()
    media_group_id: str | None = None
    retry_after: int | None = None
    error_code: str | None = None
```

`resolve_unknown` accepts `suppress` (terminal failed, no automatic repost) or `retry` (only after the owner explicitly accepts duplicate risk and fresh verification). Neither action may fabricate a confirmed receipt. Keep this decision authenticated, CSRF-protected, and audited.

### 3.3 Send, freshness, and failure policy

- Before every network send: ensure enabled state, startup gates, fresh verified data, both frames, eligible channel, and no existing receipt/unknown attempt. Persist attempt marker before sending.
- Strict success requires two distinct positive message IDs, expected channel identity, and one matching nonempty media_group_id from a successful Telegram response. Save receipt and channel/job status atomically after response.
- Explicit 429 => `retry_wait` at provider retry_after plus one-second margin. No sleeping while holding a DB transaction.
- Verified Telegram 401 => block bot globally; 403 => disable affected channel pending owner correction; definitive invalid request => failed with sanitized explanation.
- A connect failure proven to occur before submission may retry. Read timeout, unclassified connection error, malformed/partial success, ambiguous 5xx response, or DB failure after successful send => unknown. Favor holding over a duplicate.
- Safe retry schedule: 30s, 120s, 300s; maximum three automatic retries, always bounded by job expiry. Upstream product/affiliate outages retry preparation safely but never submit incomplete media.
- Normal/instant verification maximum age 300s; flash 60s. Job lifetime from creation: normal/instant 1800s, flash 300s. Do not extend expiry just because a retry happened.
- Reverify before each remaining channel if the snapshot has aged out. Generate price/title/rating/screenshot from a coherent product observation; rerun qualification and regenerate caption/frames if anything changes. Record the actual observation time, not queue or render time.
- Unavailable stock, blocked pages, missing required price, conflicting variant, or parser uncertainty => hold/reject. No fake values, synthetic proof, or LLM-generated product facts.
- Rediscovery after expiry may create a new job based on fresh data; successful/unknown channel suppression still applies.
- Instant Post defaults to requiring a verified product and complete album. It is a deliberate manual product selection, not an automatic category-score override claim; apply factual validation and the same delivery/freshness rules.
- Attribution state is separate from conversion state. Default production affiliate query-parameter fallback OFF. ExtraPe returning a syntactically valid URL is not proof of paid commission attribution.

## 4. File ownership and task sequence

Avoid a monolithic rewrite. New filenames in this section are deliverables to create, not files that currently exist. For each task: add the named failing tests, implement, run its targeted tests, then run relevant existing regressions. Record evidence before checking it off.

### Task 0 — Safe baseline and recovery material

**Existing:** `runtime_env.py`, `scripts/secure_local_secrets.py`, `database/db_manager.py`, `.gitignore`, `.dockerignore`.
**Create:** `scripts/audit_readiness.py`, `docs/PRODUCTION_EXECUTION_STATUS.md`.

- [ ] Inspect instructions, Git state, Python interpreters, Docker/SSH/OCI availability. Note unavailable capabilities without inventing account access.
- [ ] Audit using read-only SQLite and sanitized output: encryption/decryption booleans, credential source names, DB integrity, channel count, session presence. Avoid importing code that migrates state just to inspect it.
- [ ] Stop any state-mutating process only when needed for the initial coherent session/config snapshot; record whether it was running. Do not start the production bot as a test.
- [ ] SQLite backup API copies the database, including WAL content. Verify `PRAGMA integrity_check` on the copy. Copy session with exclusive ownership and preserve the original master key in protected local recovery storage outside repo and cloud sync.
- [ ] Encrypt backup content; store the decryption/recovery key separately. Record checksums and access restrictions, never contents. Do not upload sensitive backups to the source repository.
- [ ] Run the existing suite in a clean temporary source copy with synthetic ENV/master keys and temporary DB/session paths. Existing test imports can touch runtime state; isolate before running them.
- [ ] Create the status ledger and list actual external blockers.

**Acceptance:** backup copy is readable/decryptable; original data is unchanged; test output and interpreter version recorded. Original recovery material remains available until final restore validation succeeds.

### Task 1 — Stable paths, migrations, and exclusive ownership

**Modify:** `runtime_env.py`, `config.py`, `database/db_manager.py`, `main.py`, `userbot/extrape_agent.py`.
**Create:** `database/migrations.py`, `runtime_lock.py`, `tests/test_storage_migrations.py`.

- [ ] Centralize the data root; DB, session, job artifacts, and logs derive from it. Preserve legacy path discovery for the explicit migration tool only.
- [ ] Add schema versioning and new records defined in section 3.2, with foreign keys/check constraints/indexes. Failed migrations roll back as one unit.
- [ ] Add a cross-platform OS advisory lock held for the entire active worker lifetime. A second worker exits without opening Telethon or publishing. Admin maintenance mode may run only with no worker owner.
- [ ] Migrate existing settings/categories/history/admin hash without changing user values. New installations and the first production migration start paused; subsequent valid restarts preserve operator enablement.
- [ ] Do not silently create an empty production DB when the configured existing data path is unavailable. Require explicit first-install initialization.

**Tests:** migration twice; populated legacy history; canonical collisions; missing volume; DB locked; process A holds lock and process B fails; interrupted transaction leaves old schema/data intact.

### Task 2 — Credential persistence and validation

**Modify:** `secret_store.py`, `runtime_env.py`, `config.py`, `dashboard/app.py`, `dashboard/templates/settings.html`, `reset_dashboard_login.py`.
**Create:** `credential_validation.py`, `scripts/import_legacy_credentials.py`, `tests/test_credentials_production.py`.

- [ ] `get_secret` reads encrypted DB records only in the managed mode. Explicit legacy import previews source names/conflicts, validates the stable key, and commits all selected credentials atomically.
- [ ] `save_settings` validates/encrypts all supplied values before one transaction. Blank means keep; explicit clear means remove and invalidate readiness. Other settings cannot partially persist on failure.
- [ ] Detect master-key source conflicts; explain source locations without revealing values. A wrong/missing key disables posting and leaves a protected recovery UI reachable; do not wipe stored credentials or substitute plaintext.
- [ ] Require stable Flask key at public-server startup. Do not derive it from the encryption key or use a random per-start fallback in production.
- [ ] Credential checks bind to a stored version number; changed credentials invalidate prior checks. States: not_configured, stored, validated, invalid, unavailable; show check time. Network outage is unavailable, not invalid.
- [ ] Validate Bot API `getMe`, then target membership/media-post permissions. Validate Telethon authorization under its session lock. Do not automatically send an ExtraPe message from a read-only validation button.
- [ ] Refresh session identity safely after API/session changes. No concurrent use of the same session from local and cloud deployments.
- [ ] Invalidate existing dashboard sessions when password changes using a DB-backed auth version checked on protected requests.

**Example regression contract:**

```python
def test_saved_db_secret_wins_over_legacy_environment(secret_db, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "old-env-dummy")
    set_secret("BOT_TOKEN", "new-db-dummy")
    assert get_secret("BOT_TOKEN") == "new-db-dummy"
```

Use the existing isolated `secret_db` fixture pattern. Add fresh-process round-trip, blank keep, clear, wrong key, atomic rollback, stale validation version, 401 versus network unavailable, and password session-revocation tests.

### Task 3 — Durable outbox and crash recovery

**Modify:** `main.py`, `publishing.py`, `scraper/flipkart.py`, `dashboard/app.py`.
**Create:** `database/outbox.py`, `tests/test_outbox_recovery.py`.

- [ ] Replace PriorityQueue as the source of truth with durable jobs. An in-memory event/queue may wake the worker but cannot own delivery state.
- [ ] Route scheduled, flash, and Instant Post inputs through `enqueue_job`. Instant Post saves the input URL even before browser preparation, so a server restart does not lose the request.
- [ ] Use section 3.2 interfaces and state semantics. Unique active work and permanent receipts prevent concurrent rediscovery duplicates.
- [ ] Recover interrupted attempts conservatively; unknown targets remain suppressed across restart and future rediscovery. Continue untouched channels only after fresh verification.
- [ ] Keep temporary media per job inside the data root; never persist untrusted absolute paths. Cleanup terminal job artifacts after 24 hours; keep history/receipts. Missing artifacts trigger re-preparation, not blind send.
- [ ] Job history deletion must not remove the deduplication ledger. Explicit suppression-reset is outside this release.

**Tests:** abrupt subprocess exit before claim/after claim/before send/after send/before receipt; partial five-channel success; duplicate enqueue; unknown rediscovery; channel removal; DB write failure; deleted media; expired-job rediscovery.

### Task 4 — Structured Telegram results and retries

**Modify:** `telegram/bot.py`, `telegram/deal_media.py`, `publishing.py`.
**Create:** `telegram/delivery_result.py`, `tests/test_delivery_outcomes.py`.

- [ ] Replace truthy/None outcomes on the production send path with `SendResult`. Update every caller and mock deliberately; no truthy error object may count as a successful send.
- [ ] Preparation occurs before the attempted-send marker. The marker immediately precedes the network request; a crash in that tiny interval is conservatively unknown.
- [ ] Implement the classification, retry bounds, strict response validation, and receipt transaction from section 3.3.
- [ ] Persist per-channel next-attempt time; do not sleep under `_publish_lock` for a long provider retry. One scheduler serializes sends and allows health progress.
- [ ] Protect all production paths against silent text/single-photo fallback. Legacy helper functions must not be reachable from mandatory album publishing.

**Tests:** two correct messages/group; wrong channel; mismatched group; one message; malformed JSON; 401/403/429; connect failure before submission; read timeout after submission; ambiguous 5xx; receipt-write exception; already-delivered targets skipped.

### Task 5 — Coherent evidence, scheduling, and Linux media

**Modify:** `scraper/flipkart.py`, `scraper/price_screenshot.py`, `analyzer/deal_selector.py`, `affiliate_links.py`, `telegram/media_frames.py`, `telegram/post_format.py`, `main.py`.
**Create:** `deal_verification.py`, `time_utils.py`, `dashboard/static/fonts/`, `tests/test_freshness_and_time.py`.

- [ ] Implement `verify_for_delivery(payload, *, now) -> dict` returning a complete verified payload or a typed preparation error with sanitized code. Snapshot must include product identity, price, MRP/discount when supported, rating/count when present, availability evidence, source URL, verified_at, and screenshot path.
- [ ] Capture data and proof coherently from the actual product; do not label an old screenshot with a new timestamp. Reject interstitial/CAPTCHA and product/variant mismatches.
- [ ] Revalidation reruns existing qualification for automatic jobs. Unknown values remain unknown. Rename buyers-count logic to rating_count while migrating old setting names once; UI only exposes the accurate term.
- [ ] Disable unvalidated affiliate fallback by default; distinguish link conversion from attribution confirmation in UI/logs.
- [ ] Persist next scheduled scan and last completion. On startup resume with one fresh scan, not replay of all missed intervals. Store expected sleep deadline for monitoring.
- [ ] Render actual verification time in IST. Compute today's count using IST start/end converted to UTC, not SQLite `DATE('now')`.
- [ ] Bundle an appropriately licensed Noto Sans regular/bold font plus its license; verify ₹ and relevant Unicode glyphs. Keep frame dimensions/style and long-title wrapping. Do not copy proprietary Windows fonts into Linux images.

**Tests:** age at 60/300-second boundaries; 5/30-minute expiry; price/stock change between channels; missing evidence; mismatched snapshot; midnight IST; server TZ set UTC; restart after long downtime; missing glyph/font failure; short-link identity; redirects to private/untrusted destinations.

### Task 6 — Public dashboard and inspectable job status

**Modify:** `dashboard/app.py`, templates, static files, `reset_dashboard_login.py`.
**Create:** `tests/test_production_dashboard.py`, local CSS build configuration/lockfile, `scripts/build_assets` documentation or script.

- [ ] Keep Flask/Jinja. Replace runtime Tailwind CDN with a pinned build dependency and committed/generated static CSS; include all template classes, including dynamic status variants. Runtime container does not need Node.
- [ ] Add mobile navigation and readable forms/status tables at 360px, 768px, and desktop width. Preserve current visual style and working routes.
- [ ] Show worker state, last verification, next scan IST, queue totals, per-channel results, unknown deliveries, and last verified backup.
- [ ] `POST /instant_post_send` returns 202 with `{status: "accepted", job_id: string}`; authentication and CSRF required. Add `GET /jobs/<job_id>` and a visible job detail page/polling UI.
- [ ] Add `POST /credentials/validate` returning only sanitized version-bound validation statuses. Add `POST /jobs/<job_id>/resolve` for authenticated, audited unknown-resolution actions.
- [ ] Secure/HttpOnly/SameSite cookies, stable key, request-body limit, CSRF, and login rate limits per account and trusted client IP. Keep at least the existing 5 attempts/minute protection; expire limiter entries and preserve enforcement across process restart through SQLite.
- [ ] Trust exactly the deployed Caddy proxy hop only while application ingress is private. Do not let a client-supplied X-Forwarded-For bypass throttling. Apply session-version checks on every protected route.
- [ ] Provide safe errors for locked DB/provider failure/expired login. Disable double submission while a request is pending. Include credential source and validation time, never stored secret values.

**Tests:** unauthorized routes; CSRF; forged forwarding headers; password invalidation; 401/403 distinction; transactional save feedback; no secrets in HTML/JSON/logs; mobile browser flows; unknown-resolution audit; Instant Post polling survives browser refresh.

### Task 7 — Production server, health, and shutdown

**Modify:** `main.py`, `runtime_control.py`, `dashboard/app.py`, logging setup.
**Create:** `runtime_health.py`, `scripts/preflight.py`, `tests/test_runtime_health.py`.

- [ ] Start Waitress in the controlled dashboard thread; retain signal ownership in main. Join/stop with a bounded shutdown budget of 60s; the durable queue covers interrupted work.
- [ ] Preflight checks keys, DB integrity/schema, expected data mount, writable job paths, free disk (at least 1 GB), available Chromium launch, and session authorization/provider state. A provider outage blocks readiness/sending without losing the repair dashboard.
- [ ] Health progress comes from actual worker/consumer execution, not a separate ticker that masks a hung worker. Track phase start and bounded operation deadline; scheduled sleep reports an expected wake time. Check stop state at least every 30s during deliberate waits.
- [ ] `/health/live`: 200 when process/worker phase is responsive, 503 when progress is stale beyond 120s outside a declared bounded operation. Missing initial configuration is not a crash loop.
- [ ] `/health/ready`: 200 when DB and gates permit safe operation; 503 for startup/credential/provider blocking. Intentional operator pause is a healthy state when configured; return a minimal paused status. Existing `/health` aliases readiness.
- [ ] Detailed diagnostics remain authenticated. Monitor URLs never contain credentials. A no-deals round is successful execution, not a failure.
- [ ] Watchdog probes liveness, not readiness. After three failed minute-spaced probes, restart the app; cap at three restarts per hour and alert. Restart policy covers process exit. Provider outage must not trigger endless restarts.
- [ ] Rotation/UTF-8 logging, sanitized exceptions, and bounded disk use. Persist last stage/progress without exposing secrets.

**Tests:** sleeping worker; frozen scheduler; dead consumer; long bounded browser phase; valid no-deal scan; DB outage; missing credentials; provider outage; intentional pause; signal shutdown; watchdog restart cap; redirected Windows stdout.

### Task 8 — Encrypted backups, restore, and key rotation

**Create:** `backup_manager.py`, `scripts/backup_state.py`, `scripts/restore_state.py`, `scripts/rotate_master_key.py`, `tests/test_backup_restore.py`.

- [ ] Integrate a backup coordinator into the app, not a competing Telethon process. Every 15 minutes take a DB backup; acquire the session lock for a short, bounded coherent session snapshot. If unavailable, record failure/retry; do not silently label an incomplete session snapshot complete.
- [ ] Include DB, session, schema/version manifest, and required configuration metadata. Jobs can rebuild media, so do not back up large temporary frames by default. Encrypt sensitive contents before upload with a separate stable backup key from protected configuration.
- [ ] Use private OCI Object Storage with a least-privilege instance principal restricted to the dedicated bucket/compartment. Do not bake long-lived OCI API keys into the image.
- [ ] Verify uploaded encrypted bytes/checksum. Retain seven days within a 1 GB application bucket budget. If size exceeds budget, thin oldest intermediate backups while retaining recent and daily recovery points; record actual coverage. Never silently discard all verified backups or assume the requested RPO is still met after missed uploads.
- [ ] Store manifests/checksums with no credentials. Keep backup encryption key and master-key recovery copy outside the bucket and repository under owner control. An independent offline encrypted recovery export covers Oracle-account loss.
- [ ] Restore only with worker stopped/fenced. Validate archive paths, size limits, checksum, decryption, DB integrity, and schema compatibility in a staging directory before swapping any live files.
- [ ] Restored bot is always paused. Reconcile the interval after the backup with the owner; hold pre-restore uncertain deliveries. Never promise a 15-minute backup makes Telegram sends exactly once.
- [ ] Rotation tool decrypts all credentials with old key, re-encrypts transactionally under new key, verifies, then atomically switches protected key configuration with a crash-recovery journal. Keep paired old DB/key recovery material until verification; no normal startup key rotation.

**Tests:** live WAL snapshot; active session; wrong key; corrupt/truncated backup; path traversal; quota/retention limit; upload failure; restore into empty directory; restore rollback; crash at each key-rotation step; paused restored state; no secret leakage.

### Task 9 — Reproducible packaging and CI

**Modify:** `Dockerfile`, `requirements.txt`, `.dockerignore`, `.env.example`.
**Create:** `requirements-dev.txt`, version-locked dependency manifests, `deploy/compose.yaml`, `deploy/Caddyfile`, `deploy/production.env.example`, watchdog systemd units, `.github/workflows/ci.yml`, `tests/test_deployment_contract.py`.

- [ ] Choose compatible exact dependency versions by resolving and testing on Python 3.11; do not blindly copy versions from the Python 3.13 audit. Lock transitives and record licenses where assets are bundled.
- [ ] Build for linux/arm64; run Chromium, media generation, DB, and HTTP smoke tests on real ARM64 host before declaring target compatibility. Emulation can assist but does not replace the target smoke test.
- [ ] Copy only source/build assets; no secrets, local DB, session, old `.git`, backups, logs, or test credentials in layers. Use non-root runtime and explicit volumes. Install matching Playwright browser/dependencies once.
- [ ] Configure Caddy automatic HTTPS and persistent certificate state. Redirect HTTP; add suitable security headers after verifying the UI. Restrict log body/header exposure.
- [ ] Host filesystem ownership enforces read-only secrets and writable data. `app` cannot reach Docker socket; watchdog runs as a narrowly scoped host service.
- [ ] CI runs offline unit/regression tests, dependency/security checks, static asset build, and container smoke checks without production secrets. Review scan findings; do not claim a scan is a proof of total security.
- [ ] Run `docker compose -f deploy/compose.yaml config --quiet` with synthetic deployment inputs. Do not print resolved secret-bearing configuration.

**Tests:** container recreation persistence; read-only secret mount; fresh boot paused; image layer exclusion; health ports not public; CSS builds deterministically; font/browser smoke; missing required configuration fails safely.

### Task 10 — Oracle, hostname, and controlled data cutover

**Create:** `docs/OPERATIONS.md`, `docs/DEPLOYMENT_EVIDENCE.md`, `deploy/oracle-setup.md`, `scripts/check_deployment.py`.

- [ ] Check account access early, before spending effort assuming capacity exists. Verify current official limits, account usage, Always Free eligibility, available ARM shape/image, and estimated ongoing cost of every requested resource. Free trial credits are not ongoing free eligibility.
- [ ] Provision only the selected eligible VM/boot disk/network. Avoid paid load balancers, NAT gateways, database services, reserved capacity, or automatic paid upgrade. If exact free eligibility cannot be established, stop provisioning and report the specific blocker.
- [ ] Allow TCP 80/443 from internet, SSH 22 only from owner's approved CIDR. Key-only SSH; disable password/root SSH only after confirming the working key session. Configure matching host firewall rules.
- [ ] Update OS, install Docker/Compose from official instructions, create protected directories, and record deployment image/version. Keep infrastructure resource IDs/IPs in private deployment notes, not secret-bearing public logs.
- [ ] Ask owner to sign into DuckDNS and choose/accept an available hostname. Set its record to the VM; store DDNS token privately. Configure Caddy and verify certificate chain, renewal state, and HTTP redirect from outside the VM.
- [ ] Stop/fence the local worker before transfer. Transfer protected DB/session/master configuration over SSH. Verify checksums and decryptability at destination without printing contents. Never run both local/cloud copies of the Telegram session simultaneously.
- [ ] Start cloud service paused. Set/validate admin login, replaced Bot Token, channel permissions, session, and affiliate readiness. A live HTTPS login page alone is not completed deployment.
- [ ] Run one allowed Flipkart product verification from the actual Oracle IP, capture real evidence, and inspect for blocked/interstitial responses. If blocked, stop live rollout; do not fake data or bypass access controls.
- [ ] Configure private bucket permissions, verified remote backup, DNS updater, watchdog, monitoring, and owner-selected notifications. Inspect free-tier resource/bucket growth limits.

**Acceptance:** publicly valid HTTPS; no public app/DB/SSH-password exposure; restart/reboot persistence; cloud-IP browser verification; correct secret sources; remote backup restore demonstrated; all findings recorded.

### Task 11 — Live pilot and 48-hour validation

- [ ] Obtain an explicitly designated private test channel. Validate a fresh token and the bot's permissions before posting.
- [ ] Run a dry-run path that produces verified payload/media but cannot invoke Telegram publication. Inspect actual images and caption.
- [ ] Run a controlled test album through the normal durable pipeline; verify both messages/group ID in the target channel and database. Test a failed channel among successful targets without duplicating the successful sends.
- [ ] Exercise process crash, container recreation, VM reboot, temporary network/provider failure, pending backlog, ambiguous send, and backup restore on the test setup. Never crash a live production send merely to test duplicate behavior.
- [ ] Run a real 48-hour soak on the test channel or delivery-disabled verification mode with explicit evidence of which mode was used. Persist UTC start/end, restarts, readiness incidents, resource usage, completed verification cycles, and backup results. Do not simulate elapsed wall time or claim this passed immediately.
- [ ] If the agent cannot remain active, set up the recorder/service and give a precise follow-up command; mark the soak pending. Only use a supported scheduled follow-up tool when actually available. Do not claim background monitoring was created without verification.
- [ ] After pilot/soak gates pass, enable one owner-approved production channel, inspect its first delivery, then enable the remaining approved channels. All enabled channels receive the same qualifying deals.
- [ ] Update README, IMPLEMENTATION_CHANGES, operations runbook, status ledger, and deployment evidence. Report exact remaining provider/history limitations.

## 5. Commands and verification protocol

### Existing inspection commands (safe, no secret output)

```powershell
Set-Location 'C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot'
git status --short
git branch --show-current
git rev-parse --short HEAD
rg --files -g AGENTS.md -g '*requirements*' -g Dockerfile -g '*.py'
.\.venv\Scripts\python.exe --version
```

The observed `.venv` uses Python 3.13.4 and did not have pip installed; the other `venv` may be stale. Discover a valid Python 3.11 environment for the target build rather than overwriting the user's environment blindly.

### Test commands after the new test files have been implemented

Run in an isolated source/runtime environment with synthetic keys and no production session. The implementer must first ensure the new test setup defaults to temporary data and refuses the known live data root.

```bash
python -m pytest -q tests/test_storage_migrations.py tests/test_credentials_production.py
python -m pytest -q tests/test_outbox_recovery.py tests/test_delivery_outcomes.py
python -m pytest -q tests/test_freshness_and_time.py tests/test_runtime_health.py
python -m pytest -q tests/test_production_dashboard.py tests/test_backup_restore.py
python -m pytest -q tests/test_deployment_contract.py
python -m pytest -q
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml build app
```

Live migration/deployment/restore commands belong in OPERATIONS with the actual implemented CLI flags; do not invent commands for tools that do not yet exist. Every CLI above is either an existing inspection command or explicitly conditional on implementing its files.

### Review focus: cases easy to miss

1. Telegram accepts album but client times out; future rediscovery must remain suppressed until explicit unknown resolution (Tasks 3–4).
2. Encryption key survives but DB volume is absent, or vice versa; no destructive bootstrap fallback (Tasks 1–2).
3. Browser/consumer freezes while dashboard still answers requests; health must detect real work failure (Task 7).
4. Price/variant changes between the first and fifth channel; fresh proof and consistent per-channel receipts (Tasks 4–5).
5. Old backup restores without recent receipts; pause and reconcile rather than automatically replaying recent deals (Task 8).

## 6. Rollback and fallback

### 6.1 Application rollback

- Keep the previous known-good image and a matched pre-migration DB/key/session recovery set.
- Pause and fence the worker before rollback. Do not run old code against an incompatible new schema.
- Prefer code-only rollback when schema is backward compatible; otherwise restore the matched state into a separate staging path, verify, then switch.
- Restoring an older database loses newer delivery evidence. Leave publishing paused until the affected interval is reconciled. Never restore keys independently of the ciphertext they decrypt.
- Re-enable only after the same credential/browser/channel gates pass. Record actual recovery time and data gap; RPO target is 15 minutes when backups succeed, not a guarantee.

### 6.2 Oracle capacity/reclaim/provider failure

- Try another eligible home-region availability domain or later availability without paid upgrade. Report account/capacity errors accurately; never manufacture CPU/network load to avoid reclamation.
- Alternative zero-cloud-fee host: an owner-provided always-on Linux PC/server using the same stack. Public HTTPS needs a reachable public IP and forwarded 80/443. CGNAT is a real blocker; do not claim DuckDNS alone fixes it.
- If no eligible VM or reachable owner hardware exists, there is no established equally reliable zero-cost replacement. Keep the portable deployment package ready and ask whether the owner wants to wait or separately authorize a paid server.
- Render Free plus UptimeRobot is not an approved durable worker fallback: ephemeral files/restarts and service limits remain. A request ping cannot ensure a browser worker is healthy.
- Do not migrate to Supabase to conceal a compute-hosting problem. Revisit only if independently required and approved.
- Failover is manual after fencing the previous instance. Never start two publishers from copied state/session. If the old instance cannot be fenced, stop and ask for owner action rather than risking double posting.

## 8. Definition of done and final handoff

The implementing agent's final report must contain these separate states with evidence, not a single green "done":

| State | Required evidence |
|---|---|
| Implemented | Changed file summary, commit/reference, migration and configuration contracts |
| Offline tests passed | Command, interpreter/platform, pass/fail counts, date |
| Target container verified | ARM64 host, image digest, browser launch, font/media samples, persistence checks |
| Credentials verified | Sanitized provider status/check time; channel permissions and session status separately |
| Hosted | Actual HTTPS URL, TLS check, accessible authenticated dashboard; app/DB ports private |
| Delivery verified | Authorized test channel, two message IDs/group ID and persisted receipts; no token |
| Backup/restore verified | Remote object checksum, restore test, key custody, restored-paused state |
| Monitoring verified | Real failure/recovery detection and configured owner notification |
| Soak passed | Real elapsed 48-hour evidence; limitations of dry-run versus live mode stated |
| Production enabled | Exact owner-approved channel set, pilot results, remaining limitations |

If any row is blocked, list: the missing input/action, why it is required, what is complete, and the exact next step. Never mark credential rotation, Git history cleanup, or provider attribution complete without evidence. History rewrite/force-push requires separate explicit authorization and collaborator coordination.

Final user-facing summary should be simple Hinglish: what works, URL/files, verified tests, and remaining blockers. Do not burden the user with internal implementation details unless needed to operate or recover the bot.

## 9. Official references and changeable facts

Read these again during implementation; service limits, software versions, and account eligibility change. Console/account truth wins over a cached tutorial. The 2026-10-01 audit observed Oracle A1 free allocation equivalent to 2 OCPUs/12 GB, with capacity/reclaim restrictions; this is not a promise of availability or uptime.

- [Oracle Always Free resources and limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Docker Compose secret files](https://docs.docker.com/compose/how-tos/use-secrets/)
- [Caddy automatic HTTPS and DNS/port requirements](https://caddyserver.com/docs/automatic-https)
- [Waitress deployment for Flask](https://flask.palletsprojects.com/en/stable/deploying/waitress/)
- [DuckDNS free hostname service](https://www.duckdns.org/about.jsp)
- [Playwright Python platform support](https://playwright.dev/python/docs/intro)
- [Telegram Bot API, media groups and response parameters](https://core.telegram.org/bots/api)
- [SQLite online backup API](https://www.sqlite.org/backup.html)
- [Render Free restrictions](https://render.com/docs/free)
- [Supabase pricing](https://supabase.com/pricing) and [Edge Function runtime limits](https://supabase.com/docs/guides/functions/limits)

Source-code observations come from the dated repository audit described in section 1.2. This file deliberately contains no private credentials or dependency on previous chat memory.
