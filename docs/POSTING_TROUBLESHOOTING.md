# Deals found, but no Telegram posts (3 October 2026)

The supplied log proves discovery works: multiple products qualified. Posting
then stopped at `[ExtraPe] API_ID/API_HASH missing; userbot disabled.` The
subsequent `ValueError` came from treating the ordinary `AFFILIATE_PARAM_FALLBACK`
setting as an encrypted secret. That code bug is fixed: conversion unavailable
means the post is held, with the unverified fallback OFF by default.

## Complete setup locally

1. In the dashboard, pause the bot and open Settings. Save **API ID**, **API HASH**
   and **Bot Token**. Telegram API ID/hash and the BotFather token serve different
   clients; configuring only the token does not authorize the ExtraPe userbot.
   Obtain ID/hash via [Telegram API development tools](https://my.telegram.org/apps),
   following [Telegram's instructions](https://core.telegram.org/api/obtaining_api_id).
   Never share those values, OTP or password in chat.
2. Stop `main.py` with Ctrl+C. Wait for it to exit before accessing its user session.
3. From the project directory run:

   ```powershell
   .\.venv\Scripts\python.exe login_userbot.py
   ```

   Enter your Telegram phone number, verification code and any 2FA password into
   the local terminal. Login success establishes session authorization; it does
   not by itself prove ExtraPe conversion or commission attribution. Open
   `@ExtraPeBot` yourself in Telegram and complete its account onboarding if needed.
4. Ensure your posting bot is a channel admin with posting permission and the
   correct channel username/ID is entered in the dashboard.
5. Restart once with ` .\.venv\Scripts\python.exe main.py `. Check the console
   for missing credentials or session errors. Enable the bot after setup.
6. Try one fresh product using Instant Post. Success requires two Telegram album
   messages and a stored delivery receipt, not merely HTTP 202 or a scraped image.

## Interpret the supplied errors correctly

- Confirmed in the 16:26 Instant Post log: `Userbot is NOT authorized` after the
  product was scraped. This means the Telegram user session needs the interactive
  login above; dashboard login and stored API credentials are insufficient.
  `AFFILIATE_CONVERSION_FAILED` is the subsequent hold, not a channel-send error.
  The job has no recorded send attempts. ExtraPe diagnostics now use the shared
  application logger with actionable messages and no provider response/secret
  values, so a running `main.py` records the cause in its rotating log.

- `No module named 'waitress'`: missing web-server dependency. Install into the
  SAME `.venv`, then restart. If pip is absent, first run `python -m ensurepip`:

  ```powershell
  .\.venv\Scripts\python.exe -m ensurepip --upgrade
  .\.venv\Scripts\python.exe -m pip install 'waitress>=3.0.0,<3.1.0'
  ```

- `Bot is PAUSED`: intentional OFF state. The later log shows it was enabled.
- `No qualifying deals`: that search produced no eligible items; do not remove
  quality filters just to force posts. Other searches in this log did qualify.
- `Consumer Stopped` immediately after `/restart_bot`: the current in-memory queue
  is discarded during restart. Avoid restarting during a scan. Durable restart
  recovery remains a separate production-readiness blocker.
- Instant Post `409`: the product is recorded as already delivered/active or the
  instant worker is busy. The patch prevents NEW busy requests from creating orphan
  jobs and marks NEW pre-send exceptions as failed. It does not automatically clear
  older pending records. Inspect old jobs/receipts and channel history before any
  reset/retry; never assume an unacknowledged send was not delivered.
- `delivery_unknown`: manual channel review is required; no automatic resend.

Do not reset credentials or wipe posting history to solve this incident. The
encryption setup is already working in the supplied log; the missing userbot
credentials and authorization are separate requirements. Local tests do not
establish that your provider setup is complete.
