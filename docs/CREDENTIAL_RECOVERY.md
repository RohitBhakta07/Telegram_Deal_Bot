# Missing encryption key: recovery and hosting handoff

The `32 characters` error means the application cannot load a usable master
encryption key. It does not mean the Telegram API ID or Python version is wrong.
Setting `DEAL_HUNTER_ENV_FILE` only selects a file; it does not create that file.
The owner's diagnostic showed `File exists: False`, so repeating the variable
assignment cannot solve it.

## Start here on Windows

Run from the repository directory in PowerShell. Stop any running bot/dashboard
with Ctrl+C before maintenance. Never paste keys or passwords into chat.

```powershell
.\.venv\Scripts\python.exe scripts/credential_setup.py status
```

`ready` means the master key can decrypt saved credentials. It does not validate
Telegram, ExtraPe, channel permissions, or cloud hosting.

| State | Action |
|---|---|
| `missing_key`, empty database | Run `initialize` once as below. |
| `missing_key`, encrypted credentials present | Restore the ORIGINAL private `.env`, or explicitly reset saved data. |
| `wrong_key` | Restore the original key. A newly generated key cannot decrypt old ciphertext. |
| `source_unreadable` | Repair the configured path or mounted-secret permissions. No silent fallback. |
| `reset_interrupted` | Stop all bot processes, correct disk/permission problem, rerun the explicitly authorized reset. |
| `database_unavailable` | Repair DB access before modifying keys. |

Fresh empty installation only:

```powershell
.\.venv\Scripts\python.exe scripts/credential_setup.py initialize
```

The command is idempotent, never overwrites an existing config, and refuses to
invent a new key over encrypted credentials. Keys are randomly generated and
stored with restricted Windows ACLs or POSIX permissions. They survive restarts.
On Windows the default private file is `%LOCALAPPDATA%\DealHunterBot\.env`.
An existing malformed config is not silently replaced.

If an original `.env` backup is available, restore it only to a missing target:

```powershell
.\.venv\Scripts\python.exe scripts/credential_setup.py restore --env-file 'D:\PrivateBackup\DealHunterBot.env'
```

That is an example path: replace it with your actual backup file. Restore checks
all stored ciphertext before writing the credential/session master keys. Preserve
any existing backup-encryption key separately for older backup archives.

## Owner-approved fresh reset

The owner approved re-entering all credentials from scratch. This command clears
the configured bot database (including credentials, login, settings, channels,
jobs and posting history) and private Telegram session files. Source code and Git
history are not deleted. It refuses a running worker or a detected dashboard.

**Do not repeat this after entering new credentials unless you intend to erase them.**

```powershell
.\.venv\Scripts\python.exe scripts/credential_setup.py reset --confirm 'RESET SAVED BOT DATA'
.\.venv\Scripts\python.exe scripts/credential_setup.py status
.\.venv\Scripts\python.exe reset_dashboard_login.py
.\.venv\Scripts\python.exe main.py
```

Reset first makes a verified encrypted recovery archive outside the repository
under `%USERPROFILE%\.deal_hunter_recovery\<timestamp>`. It contains the original
database, available master file and private sessions. `recovery.key` can decrypt
`recovery.zip.enc`: both are initially protected by OS permissions in the same
folder. Move the recovery key to a separate protected offline store; encryption
does not protect against an attacker who obtains both files. Reset is logical
application-data clearing, not forensic erasure of disk/cloud/Git copies.

A durable marker prevents credential use after a partially completed reset.
Fresh credentials are database-managed, and publishing remains OFF. Existing
environment tokens are not a fallback in this mode.

Set the new dashboard username/password through the hidden terminal prompt.
Open the local dashboard at the address printed at startup, enter fresh API ID,
API hash, bot token and ExtraPe settings, and add channels. Reauthorize the Telegram
user session using `login_userbot.py`. Validate provider access before enabling
posting. Local session deletion does not revoke an old Telegram authorization;
revoke exposed authorizations using Telegram's Devices settings.

After saving, stop and restart, then confirm stored statuses and provider checks.
If a different terminal/machine still reports a missing private file, that terminal
has a different effective filesystem/configuration. Run `status` there: success
in an agent's process is not proof that another terminal can access the same file.

## Hosting handoff: Oracle first, with launch gates

Use the detailed plan in `superpowers/plans/2026-10-01-production-hosting.md` and
`../START_HERE_AI_AGENT.md`. This recovery patch does not certify full deployment.
As inspected, production queue/freshness integration and backup scheduling/upload
still need completion/verification. The earlier implementation-complete claim in
`IMPLEMENTATION_CHANGES.md` is superseded by its latest correction.

1. Create/sign in to an Oracle Cloud account yourself. Select home-region Always
   Free eligible Ubuntu ARM64, targeting 2 OCPUs, 12 GB RAM and a 50 GB boot disk
   within the account's remaining allocation. Do not select a paid upgrade.
   Availability is not guaranteed and idle VMs can be reclaimed.
2. Supply the agent the VM public IP, SSH username, local SSH-key path (not key
   contents) and an owned hostname. Supply provider credentials in the private
   dashboard or secret file, never Git/chat. Keep SSH restricted to your IP;
   expose only 80/443 for public web access.
3. Complete the launch blockers in the plan; build/test the Docker image on the
   target ARM64 host, verify browser launch and genuine cloud-IP scraping.
4. Use one app instance with persistent `deal_hunter_data` volume and Caddy.
   Current compose path is `deploy/compose.yaml`. Its master-file bind mount is
   `/etc/deal-hunter/production.env` to `/run/secrets/deal_hunter_env` (read-only).
   UID 10001 must be able to read the private file and write the data volume.
   Pass the actual owned `DOMAIN` to Compose; don't use the example default.
5. Migrate an existing database with its SAME encryption key, or start an empty
   database with freshly initialized keys. Never combine an old DB with new keys.
   Keep Flask's key stable, too. Never run local and hosted workers concurrently.
6. Configure encrypted backups, off-host upload and a separate protected key
   recovery copy. Demonstrate restore into a fresh instance, always paused.
7. Verify HTTPS, readiness, reboot/container recreation, genuine provider checks,
   a private-channel two-photo send and the planned 48-hour soak. Enable one
   production channel first only after these gates pass.

Files/builds existing locally are not evidence of a completed deployment.
SQLite is for one active application instance; mounted stable secrets support
portable deployment but do not make this a multi-instance or multi-tenant system.

Sources checked 3 October 2026:
- [Oracle Always Free limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)
