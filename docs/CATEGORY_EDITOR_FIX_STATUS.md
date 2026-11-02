# Category Editor + Verified Bug Fixes — execution ledger

Spec: user-approved plan in this conversation, including first explicit discount wins.

## Rulings
- Work in the existing dirty feature checkout: uncommitted modules are the implementation under repair; a clean worktree would omit them. Preserve unrelated edits; no commits/pushes.
- Source-only safety snapshot: C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot\tmp\category-fix-baseline-20261007-170356
- Live database, credentials, channels and worker state will not be modified. Migration validation uses synthetic databases.
- Root and child chips are category nodes. Exact query variants stay in Advanced, with stable IDs.

## Implementation
- Regression-first: the initial 10 acceptance regressions failed before repairs; they now pass. Follow-up tests cover real concurrent claims, duplicate results, no-op transaction cleanup, and persisted ambiguous trend rotation.
- Storage/API: nullable discounts, stable child and exact-variant IDs, atomic revision checks, normalized sibling deduplication, authenticated and CSRF-protected JSON CRUD. Schema v4 adds per-target attempt history and durable task context; existing explicit discounts/variants remain stored.
- Query selection: exact parent variants are fallbacks; enabled usable child endpoints take precedence. Trend matches descend using sibling weights. Pure matching returns equivalent candidates; the scheduler persists ambiguous-match rotation. Per-variant coverage and batch query deduplication apply across selection lanes.
- Discounts: root-to-endpoint first explicit value, including zero; all NULL falls back to 60. Duplicate final queries use the strictest resolved contributor discount.
- Dispatch/recovery: resume existing pending IDs; recheck current eligibility, revision and resolved policies before scraping; count only claimed executions. Delays are 5/15/60 minutes, then six-hour cooldown. Unexecuted/duplicate results cannot consume retries.
- Publication: SQLite receipt check and reservation share BEGIN IMMEDIATE. Only a reserved claim can transition to sending; sending/unknown blocks even the same job ID. Publisher checks transition success before calling the sender.
- UI: cascading desktop panels with a horizontal strip, mobile selected-panel/breadcrumb/Back flow, keyboard chips, explicit branch deletion, separate close action, comma/Enter child creation, nullable priority/discount, two toggles, exact variant editing/enabling, roles/aliases/moving and saved-query previews.
- CSS source rebuilt to the shipped dashboard.css. Mobile header fixes are scoped to the category editor page.

## Design rulings
- New main categories are groups; new child keyword nodes are products by default. Set brand nodes to **Brand** in Advanced and organizational nodes to **Group**. Guessing brands from arbitrary user text would create incorrect queries. Example: Running uses Product + `running shoes`; Nike uses Brand + `Nike`.
- Query previews explicitly show **saved** configuration; Save refreshes the query and discount-source result. The trend simulator now traces matching branches and their possible queries independently of the worker queue (see follow-up below).
- Unsent drafts survive panel navigation, closing and refreshing. Refresh after a revision conflict keeps drafts with a review warning. While saving/refreshing, editing is temporarily disabled so a late response cannot erase newer input.
- Legacy simulation/tests now claim tasks through start_task before recording results. Fake pending-result advancement was removed because it violated execution-only counting.
- Existing historical status document is preserved with a superseded notice; its earlier broad audit claims are not new verification evidence.

## Verification
- Targeted backend suite: **74 passed** (12.23 seconds).
- Real Chromium desktop/mobile checks: **2 passed** (10.22 seconds). Synthetic loopback server/SQLite, remote requests blocked. Covers four panels, rename/priority save and reload, comma/Enter multi-word deduplication, close without deletion, exact-variant disable persistence, mobile Back, keyboard opening, page overflow, and delayed-request edit locking. JavaScript errors: none.
- Screenshot inspection: `tmp/category-editor-verification/desktop.png` and `mobile.png`.
- Fresh reviewer found one P2 (input edits during pending requests). A delayed-fetch regression failed before the lock fix and passed afterward. Reviewer found no additional blockers in scheduler/discount/dispatch/publication changes.
- Final full offline suite: **390 passed, 1 pre-existing tarfile deprecation warning**, 68.01 seconds. Output: `tmp/category-editor-full-suite-final.txt`. Includes normal worker dispatch, quality checks, flash behavior, and two-photo posting tests.
- `node --check dashboard/static/js/category-editor.js` and scoped `git diff --check` passed. Four-batch synthetic scheduler/recovery demonstration also completed using the test environment; output: `tmp/category-editor-simulation.txt`. Retry timing assertions are covered through actual dispatch in pytest; the demonstration alone does not establish all retry/recovery behavior.
- Styles: `npm run build` in `tools/dashboard` succeeded; existing Browserslist dataset-age warning is non-blocking.

## Reproduce
```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm --prefix tools/dashboard run build
```
Browser tests need installed Chromium/Chrome/Edge; they skip if unavailable. They ran locally with an installed browser.

## Operational status
Implemented and checked locally. No deployment, live database migration, running-bot restart, real search, or Telegram delivery was performed. Tests use isolated temporary databases, fake credentials, blocked browser external requests, and mocked senders. Quality, flash and two-photo posting contracts are included in the full offline suite.

## Follow-up: misleading `retry: Bedsheets` in trend preview
- User reported this text as an error. Reproduced against an isolated copy of category/scheduler data: a due Bedsheets retry occupied the one-slot scheduler preview, regardless of the entered trend. It was a job status, but presenting it as the trend result was incorrect.
- Replaced queue planning in `/category/preview_trend` with read-only configured-route inspection. Matching parents expand into usable descendants; specific exact keyword matches filter unrelated variants. Responses distinguish matched, blocked, unmatched and no-query outcomes, and show query paths plus resolved discount/source.
- UI now explains that results are saved configuration options, not the next job. Unmatched inputs show an actionable message; old async responses cannot overwrite a newer input. Pending tasks, retries, counters, credits and cooldowns are unchanged.
- Regression-first: three new regressions failed before repair and passed afterward. Current targeted category suite: **77 passed in 13.63 seconds**; JS syntax and scoped diff checks passed. The earlier 390-test full-suite result above belongs to the preceding implementation, not this follow-up.
- CUA browser verification against a synthetic loopback app with a due Bedsheets retry: Adidas -> Adidas running shoes; boat earbuds -> boat earbuds; unconfigured xyz -> clear unmatched message. No searches or Telegram sends.
- Restarted only the identified standalone local dashboard to load the new backend; port 5000/login returns HTTP 200. The bot worker was not restarted, and no schema migration was introduced by this fix. Live database schema was checked read-only at v4 before restart.
