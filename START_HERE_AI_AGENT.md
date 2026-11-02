# Start here — Antigravity / any coding agent

This is a handoff package, not a completed deployment. The implementation and hosting are still to be performed.

## Use it

1. Open the **deal-hunter-bot repository folder** in Google Antigravity (or your preferred coding agent). Give the agent access to the actual source; a plan alone cannot replace the repository.
2. Keep this file and [the complete plan](docs/superpowers/plans/2026-10-01-production-hosting.md) in that repository.
3. Paste the prompt below into the agent. No Antigravity-specific plugin, rule format, or proprietary command is required.
4. When the agent needs a login/token/OTP, complete it through a protected local prompt or the provider's own UI. Do not paste secrets into AI chat.

## Ready-to-paste prompt

```text
Implement and host my existing Deal Hunter Bot by following:
docs/superpowers/plans/2026-10-01-production-hosting.md

Read the entire file first. It is the approved, self-contained implementation
specification, including the task order, behavior contracts, tests, hosting,
backup/restore, rollback, and launch criteria. Do not stop after proposing
another plan. Work through implementation and verification, then deploy when
the required account access and free resources are available.

Original repository location:
C:\Users\hp\OneDrive\Desktop\Telegram_BOt_2\deal-hunter-bot
If I opened a different checkout, use that checkout after confirming its code
and Git state. Preserve my existing data, encrypted credentials, Telegram
session, unrelated changes, captions, and mandatory two-photo album behavior.

Scope: personal use only; one owner, one Telegram bot, one ExtraPe user session,
four or five of my channels, the same qualifying deals in all channels, and a
public HTTPS dashboard. Oracle Always Free VM + persistent SQLite + Caddy +
encrypted off-instance backups is the selected design. No Supabase migration,
multi-user product, Kubernetes, or unnecessary framework rewrite.

Inspect the repository and available tools before asking questions. Ask me
only for information or human actions that you cannot discover yourself:
Oracle login/MFA or access, a replacement Bot Token entered securely, missing
channel IDs, an authorized private test channel, Telegram OTP/2FA, DuckDNS
login/hostname, or backup/monitoring permissions. Ask in small useful batches,
explain exactly why each input is needed, and continue independent local work
while waiting. Never ask me to paste tokens, passwords, private keys, or session
files into chat. Do not print them in logs or commit them.

Zero recurring cloud budget. Verify current account-specific Always Free
eligibility before provisioning. Do not upgrade to paid services, rely on
expiring credits, perform payment transactions, or create paid resources.
If Oracle is unavailable, follow the plan's fallback procedure and report the
real blocker; do not pretend uptime-monitor pings make another host reliable.

First create a verified protected recovery backup, then implement in small
tested tasks. Use isolated synthetic test data so the suite cannot alter my
live database or publish to a real channel. Add regression tests for credential
source conflicts, restart recovery, partial/unknown Telegram delivery, stale
prices, timezone handling, dead-worker health, and backup restore.

Do not send test posts until I identify an authorized private test channel.
Do not start both local and cloud publishers or reuse the same Telethon session
concurrently. Do not rewrite Git history or force-push without my explicit
authorization. Prepare all necessary reversible work before asking me for an
external action that you cannot perform yourself.

Keep docs/PRODUCTION_EXECUTION_STATUS.md updated so another agent can resume
without this chat. Record what is implemented, tests actually run, evidence,
current blockers, and the exact next step. Keep docs/DEPLOYMENT_EVIDENCE.md and
docs/OPERATIONS.md accurate, and update IMPLEMENTATION_CHANGES.md.

Validate on the actual Linux ARM64 target, verify the public HTTPS URL, perform
controlled album delivery and recovery tests, and record the real 48-hour soak
test. If the soak is still running or any live prerequisite is missing, say so;
do not claim completion. Separate code completion, credential validation,
deployment, Telegram delivery, backup restore, and soak status.

Communicate briefly in clear Hinglish. Be direct about failures and do not
promise zero downtime or guaranteed affiliate commission attribution.
Start by inspecting the project and writing the execution-status ledger.
```

## What the agent may need from you

- Oracle sign-in/account verification and an eligible free VM, or approval to use an existing eligible VM.
- Replacement Telegram Bot Token through secure entry (the 2026-10-01 audit received HTTP 401 from the saved token).
- Your final channel IDs and a private channel explicitly authorized for test posts.
- Telegram OTP/2FA for session authorization when necessary.
- DuckDNS sign-in or access to your existing domain.
- Secure admin-password setup and independent recovery-key custody.
- Monitoring notification destination and private backup access if not already configured.

These are just-in-time inputs, not reasons for the agent to stop all local work. The plan tells it what to discover first and what it can continue without each input.

## Expected delivery

Working source changes and tests; reproducible container/deployment files; a verified public HTTPS dashboard when access permits; durable posting and recovery; encrypted backup/restore evidence; an operations runbook; and an honest checklist of live verification and pending user actions.

You do not need to share previous chats. Share the repository plus these two Markdown files.
