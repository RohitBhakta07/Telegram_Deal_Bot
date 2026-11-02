"""Local, fail-closed master-key diagnostics and recovery. Never returns secrets in status."""
import base64
from contextlib import closing
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from dotenv import dotenv_values

import runtime_env
from secret_store import SecretConfigurationError, SENSITIVE_SETTING_KEYS


def valid_key(value):
    value = (value or "").strip()
    return len(value) >= 32 and not value.lower().startswith(("generate_", "replace_", "your_"))


def stored_credentials():
    from database import db_manager
    path = Path(db_manager.DB_PATH).resolve()
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            return {}
        return {k: v for k, v in conn.execute("SELECT key,value FROM settings")
                if k in SENSITIVE_SETTING_KEYS and v}


def verify_key(key, records):
    if not valid_key(key):
        raise SecretConfigurationError("Restore the original encryption key; it is missing or weak.")
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
    legacy = Fernet(base64.urlsafe_b64encode(key.encode()[:32].ljust(32, b"0")))
    try:
        for value in records.values():
            if value.startswith("enc:v1:"):
                cipher.decrypt(value[7:].encode())
            elif value.startswith("gAAAA"):
                legacy.decrypt(value.encode())
            # Legacy plaintext is migrated by the existing migration helper only.
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise SecretConfigurationError("Restore the original encryption key: current key cannot unlock existing credentials.") from exc


def key_status():
    result = {"state": "missing_key", "encrypted_credentials": 0,
              "message": "Master key missing. Restore the original .env, or explicitly reset saved bot data."}
    if (runtime_env.private_data_dir() / "credential-reset.pending").exists():
        return dict(result, state="reset_interrupted", message="Reset interrupted; stop the bot and run the explicit reset recovery command again.")
    try:
        records = stored_credentials()
        result["encrypted_credentials"] = sum(v.startswith(("enc:v1:", "gAAAA")) for v in records.values())
        key = runtime_env.master_secret("ENCRYPTION_KEY")
        if not valid_key(key):
            return result
        verify_key(key, records)
        return dict(result, state="ready", message="Master key can unlock stored credentials. Provider validity is checked separately.")
    except SecretConfigurationError:
        return dict(result, state="wrong_key", message="Current key cannot unlock saved credentials. Restore the original key; no values were replaced.")
    except (RuntimeError, OSError, UnicodeError):
        return dict(result, state="source_unreadable", message="Key file or secret mount is unreadable. Check its path and permissions.")
    except sqlite3.Error:
        return dict(result, state="database_unavailable", message="Credential database is unavailable. No keys or data were changed.")


def require_usable_key():
    status = key_status()
    if status["state"] != "ready":
        raise SecretConfigurationError(status["message"])


def restrict_path(path, directory=False):
    """Set permissions before writing sensitive bytes, including real Windows ACLs."""
    path = Path(path)
    if os.name != "nt":
        path.chmod(0o700 if directory else 0o600)
        return
    result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"],
                            capture_output=True, text=True, check=True)
    sid = next(csv.reader(io.StringIO(result.stdout.strip())))[1]
    flags = "(OI)(CI)F" if directory else "F"
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r",
                    f"*{sid}:{flags}", f"*S-1-5-18:{flags}"],
                   capture_output=True, check=True)


def write_private_file(path, content, *, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not replace:
        raise SecretConfigurationError("Configuration file already exists; refusing to overwrite it.")
    fd, name = tempfile.mkstemp(prefix=".secure-", dir=path.parent)
    temp = Path(name)
    try:
        os.close(fd)
        restrict_path(temp)
        with temp.open("wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(temp, path)
        else:
            # Atomic no-clobber publication: another setup cannot overwrite our target.
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def key_file_content(encryption_key, flask_key=None):
    flask_key = flask_key if valid_key(flask_key) else secrets.token_hex(32)
    return ("# Private master keys. Keep a protected offline recovery copy.\n"
            f"ENCRYPTION_KEY={encryption_key}\nFLASK_SECRET_KEY={flask_key}\n"
            f"BACKUP_ENCRYPTION_KEY={secrets.token_hex(32)}\nCREDENTIAL_STORAGE=db\n").encode()


def initialize_keys():
    """Fresh installations only; encrypted data always requires its original key."""
    records = stored_credentials()
    key = runtime_env.master_secret("ENCRYPTION_KEY")
    if any(v.startswith(("enc:v1:", "gAAAA")) for v in records.values()):
        verify_key(key, records)
    target = runtime_env.private_env_path()
    if target.exists():
        verify_key(key, records)
        return target
    # Mounted secret files must stay managed by the deployment platform.
    if os.environ.get("ENCRYPTION_KEY_FILE"):
        verify_key(key, records)
        return target
    key = key if valid_key(key) else secrets.token_hex(32)
    write_private_file(target, key_file_content(key, runtime_env.master_secret("FLASK_SECRET_KEY")))
    return target


def restore_env(source):
    """Verify a supplied backup against the DB before installing only master keys."""
    from runtime_lock import WorkerLock
    with WorkerLock():
        target = runtime_env.private_env_path()
        if target.exists():
            raise SecretConfigurationError("Configuration file already exists; refusing to overwrite it.")
        values = dotenv_values(Path(source), encoding="utf-8-sig", interpolate=False)
        key = (values.get("ENCRYPTION_KEY") or "").strip()
        verify_key(key, stored_credentials())
        write_private_file(target, key_file_content(key, values.get("FLASK_SECRET_KEY")))
        return target


def reset_saved_data(*, confirmation, recovery_root=None):
    """Explicit offline factory reset; original DB/config/session archived first.

    A durable marker blocks use after an interrupted reset. Rerunning this
    explicitly authorized command finishes a fresh reset; older archives remain.
    """
    if confirmation != "RESET SAVED BOT DATA":
        raise SecretConfigurationError("Type RESET SAVED BOT DATA to authorize clearing saved bot data.")
    from database import db_manager
    from runtime_lock import WorkerLock
    import psutil
    repo = runtime_env.BASE_DIR.resolve()
    for proc in psutil.process_iter(["pid", "name", "cmdline", "cwd"]):
        try:
            args = proc.info["cmdline"] or []
            if proc.pid == os.getpid() or "python" not in (proc.info["name"] or "").lower():
                continue
            cwd = Path(proc.info["cwd"] or ".").resolve()
            scripts = [Path(a) for a in args[1:] if a.endswith(".py")]
            if any(((cwd / p).resolve() if not p.is_absolute() else p.resolve()) in
                   {repo / "main.py", repo / "dashboard" / "app.py"} for p in scripts):
                raise SecretConfigurationError("Stop the running bot/dashboard before resetting saved data.")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    # A deployment-managed secret mount must be reset through its operator.
    if os.environ.get("APP_ENV") == "production" or os.environ.get("ENCRYPTION_KEY_FILE"):
        raise SecretConfigurationError("Reset is a local maintenance operation. Stop deployment and reset a protected local copy first.")
    with WorkerLock():
        root = Path(recovery_root or (Path.home() / ".deal_hunter_recovery")).resolve()
        if root == repo or repo in root.parents:
            raise SecretConfigurationError("Recovery material must be outside the source repository.")
        root.mkdir(parents=True, exist_ok=True)
        tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
        archive_dir = root / tag
        archive_dir.mkdir()
        restrict_path(archive_dir, directory=True)
        db_path = Path(db_manager.DB_PATH).resolve()
        target_env = runtime_env.private_env_path()
        marker = runtime_env.private_data_dir() / "credential-reset.pending"
        snapshot = archive_dir / "snapshot.db"
        if db_path.exists():
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(snapshot)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise SecretConfigurationError("Database backup integrity check failed; reset cancelled.")
        session_dir = runtime_env.sessions_dir().resolve()
        data_root = runtime_env.private_data_dir().resolve()
        if session_dir.parent != data_root or runtime_env.sessions_dir().is_symlink():
            raise SecretConfigurationError("Unexpected session directory; reset cancelled.")
        session_files = []
        if session_dir.exists():
            for p in session_dir.iterdir():
                if p.is_symlink() or not p.is_file():
                    raise SecretConfigurationError("Unexpected session entry; reset cancelled.")
                session_files.append(p)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            if snapshot.exists():
                archive.write(snapshot, "bot_data.db")
            if target_env.is_file():
                archive.write(target_env, "master.env")
            for p in session_files:
                archive.write(p, "sessions/" + p.name)
            archive.writestr("manifest.json", json.dumps({"created_at": tag, "database": str(db_path), "config": str(target_env)}))
        backup_key = Fernet.generate_key()
        encrypted = Fernet(backup_key).encrypt(buffer.getvalue())
        # Verify archive round trip before altering live state.
        assert Fernet(backup_key).decrypt(encrypted) == buffer.getvalue()
        write_private_file(archive_dir / "recovery.zip.enc", encrypted)
        write_private_file(archive_dir / "recovery.key", backup_key)
        snapshot.unlink(missing_ok=True)
        write_private_file(marker, json.dumps({"recovery_directory": str(archive_dir)}).encode(), replace=True)
        # Marker remains on any failure; startup/saves then refuse to use mixed state.
        conn = sqlite3.connect(db_path, timeout=5)
        try:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("BEGIN EXCLUSIVE")
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            for name in tables:
                conn.execute('DROP TABLE "' + name.replace('"', '""') + '"')
            conn.commit()
        finally:
            conn.close()
        db_manager.init_db()
        db_manager.update_setting("bot_status", "OFF")
        write_private_file(target_env, key_file_content(secrets.token_hex(32)), replace=True)
        # Prior authorization is credential-equivalent and must not be silently reused.
        for p in session_files:
            p.unlink()
        marker.unlink()
        return archive_dir
