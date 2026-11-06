"""Credential validation, atomic updates, and auth session invalidation."""

import json
import logging
import sqlite3
import time
from typing import Dict, Tuple

import requests

from database import db_manager, engine
from secret_store import (
    ENCRYPTED_PREFIX,
    SENSITIVE_SETTING_KEYS,
    SecretConfigurationError,
    encrypt_secret,
    get_secret,
)

logger = logging.getLogger(__name__)


def save_credentials_atomic(secrets_dict: Dict[str, str], actor: str = "admin") -> int:
    """Validate and encrypt all supplied credentials in memory before writing in one transaction."""
    # Step 1: Pre-validation and encryption in memory
    encrypted_updates = {}
    for key, val in secrets_dict.items():
        if key not in SENSITIVE_SETTING_KEYS:
            raise ValueError(f"Invalid sensitive key: {key}")
        clean_val = str(val or "").strip()
        if clean_val:  # Blank means preserve existing
            encrypted_updates[key] = encrypt_secret(clean_val)

    if not encrypted_updates:
        return 0

    # Prevent mixing new ciphertext with an existing DB encrypted by another key.
    from credential_recovery import require_usable_key
    require_usable_key()

    # Step 2: Atomic commit to database
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        now = time.time()
        for key, enc_val in encrypted_updates.items():
            cur.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, enc_val)
            )

            # Bump version in credential_checks and reset to 'stored'
            cur.execute(
                "SELECT version FROM credential_checks WHERE credential_key = ?",
                (key,)
            )
            row = cur.fetchone()
            new_version = (row[0] + 1) if row else 1

            cur.execute(
                "INSERT INTO credential_checks (credential_key, version, state, checked_at, sanitized_code) "
                "VALUES (?, ?, 'stored', ?, 'credential_updated') "
                "ON CONFLICT(credential_key) DO UPDATE SET "
                "version = excluded.version, state = 'stored', checked_at = excluded.checked_at, sanitized_code = 'credential_updated'",
                (key, new_version, now)
            )

            cur.execute(
                "INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason) "
                "VALUES (?, ?, 'CREDENTIAL_UPDATE', ?, 'updated via settings')",
                (now, actor, key)
            )

        conn.commit()
        return len(encrypted_updates)
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        if engine.is_postgres():
            conn.close()


def clear_secret_atomic(key: str, actor: str = "admin") -> bool:
    """Atomically remove a secret and mark its check state not_configured."""
    if key not in SENSITIVE_SETTING_KEYS:
        raise ValueError(f"Invalid sensitive key: {key}")

    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        now = time.time()
        cur.execute("DELETE FROM settings WHERE key = ?", (key,))

        cur.execute("SELECT version FROM credential_checks WHERE credential_key = ?", (key,))
        row = cur.fetchone()
        new_version = (row[0] + 1) if row else 1

        cur.execute(
            "INSERT INTO credential_checks (credential_key, version, state, checked_at, sanitized_code) "
            "VALUES (?, ?, 'not_configured', ?, 'cleared') "
            "ON CONFLICT(credential_key) DO UPDATE SET "
            "version = excluded.version, state = 'not_configured', checked_at = excluded.checked_at, sanitized_code = 'cleared'",
            (key, new_version, now)
        )

        cur.execute(
            "INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason) "
            "VALUES (?, ?, 'CREDENTIAL_CLEAR', ?, 'cleared via settings')",
            (now, actor, key)
        )
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        if engine.is_postgres():
            conn.close()


def record_credential_check(key: str, state: str, sanitized_code: str):
    """Update check state and timestamp for a credential."""
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        now = time.time()
        cur.execute("SELECT version FROM credential_checks WHERE credential_key = ?", (key,))
        row = cur.fetchone()
        version = row[0] if row else 1

        cur.execute(
            "INSERT INTO credential_checks (credential_key, version, state, checked_at, sanitized_code) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(credential_key) DO UPDATE SET "
            "state = excluded.state, checked_at = excluded.checked_at, sanitized_code = excluded.sanitized_code",
            (key, version, state, now, sanitized_code)
        )
        conn.commit()
    finally:
        if engine.is_postgres():
            conn.close()


def get_credential_status(key: str) -> dict:
    """Return status of a credential check without exposing secrets."""
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT version, state, checked_at, sanitized_code FROM credential_checks WHERE credential_key = ?",
            (key,)
        )
        row = cur.fetchone()
        if not row:
            has_val = bool(db_manager.get_setting(key, ""))
            return {
                "credential_key": key,
                "version": 1,
                "state": "stored" if has_val else "not_configured",
                "checked_at": 0.0,
                "sanitized_code": "unverified",
            }
        return {
            "credential_key": key,
            "version": row[0],
            "state": row[1],
            "checked_at": row[2],
            "sanitized_code": row[3],
        }
    finally:
        if engine.is_postgres():
            conn.close()


def validate_bot_token(token: str) -> Tuple[str, str]:
    """Validate Bot API token against getMe. Returns (state, sanitized_message)."""
    if not token or not str(token).strip():
        return "not_configured", "No Bot Token provided"

    clean_token = str(token).strip()
    url = f"https://api.telegram.org/bot{clean_token}/getMe"
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("ok"):
                username = data.get("result", {}).get("username", "unknown")
                return "validated", f"Connected as @{username}"
            return "invalid", "Telegram returned ok=False"
        elif resp.status_code == 401:
            return "invalid", "HTTP 401 Unauthorized: token revoked or invalid"
        elif resp.status_code == 404:
            return "invalid", "HTTP 404: Malformed Bot Token"
        else:
            return "invalid", f"Telegram returned HTTP {resp.status_code}"
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        return "unavailable", f"Connection error: {type(e).__name__}"
    except Exception as e:
        return "unavailable", f"Request failed: {type(e).__name__}"


def get_user_auth_version(username: str, conn: sqlite3.Connection = None) -> int:
    """Return current auth version for username (used for session revocation)."""
    if engine.is_postgres():
        try:
            from database.cache import get_fast_cache
            cached = get_fast_cache().get_setting(f"_auth_version_{username}")
            if cached is not None:
                return int(cached)
        except Exception:
            pass

    close_at_end = conn is None
    connection = conn if conn is not None else db_manager._get_connection()
    try:
        cur = connection.cursor()
        cur.execute("SELECT value FROM runtime_state WHERE key = ?", (f"auth_version_{username}",))
        row = cur.fetchone()
        val = 1
        if row and row[0]:
            try:
                val = int(row[0])
            except ValueError:
                val = 1
        if engine.is_postgres():
            try:
                from database.cache import get_fast_cache
                get_fast_cache().set_setting(f"_auth_version_{username}", val, ttl=60.0)
            except Exception:
                pass
        return val
    finally:
        if close_at_end and engine.is_postgres():
            connection.close()


def invalidate_user_sessions(username: str) -> int:
    """Bump auth version for username, invalidating all current active sessions."""
    conn = db_manager._get_connection()
    try:
        cur = conn.cursor()
        now = time.time()
        current = get_user_auth_version(username, conn=conn)
        new_version = current + 1
        cur.execute(
            "INSERT INTO runtime_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (f"auth_version_{username}", str(new_version), now)
        )
        cur.execute(
            "INSERT INTO audit_events (timestamp, admin_identity, action, entity_id, sanitized_reason) "
            "VALUES (?, ?, 'AUTH_REVOCATION', ?, 'password change or manual revocation')",
            (now, username, str(new_version))
        )
        conn.commit()
        if engine.is_postgres():
            try:
                from database.cache import get_fast_cache
                get_fast_cache().set_setting(f"_auth_version_{username}", new_version, ttl=60.0)
            except Exception:
                pass
        return new_version
    finally:
        if engine.is_postgres():
            conn.close()
