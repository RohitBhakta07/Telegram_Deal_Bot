"""Encrypted storage helpers for runtime credentials kept in SQLite."""

import base64
import hashlib
import os
import sqlite3

from cryptography.fernet import Fernet, InvalidToken


ENCRYPTED_PREFIX = "enc:v1:"
SENSITIVE_SETTING_KEYS = frozenset({
    "API_ID",
    "API_HASH",
    "BOT_TOKEN",
    "EXTRAPE_AFFID",
    "EXTRAPE_PARAM1",
})


class SecretConfigurationError(RuntimeError):
    """Raised when credentials cannot be stored or decrypted safely."""


def _raw_encryption_key():
    from runtime_env import master_secret

    from runtime_env import private_data_dir
    if (private_data_dir() / "credential-reset.pending").exists():
        raise SecretConfigurationError("Credential reset was interrupted. Stop the bot and finish recovery with scripts/credential_setup.py.")
    try:
        value = master_secret("ENCRYPTION_KEY")
    except (RuntimeError, OSError, UnicodeError) as exc:
        raise SecretConfigurationError("Encryption secret source is unreadable. Restore the configured file or secret mount.") from exc
    from credential_recovery import valid_key
    if not valid_key(value):
        raise SecretConfigurationError(
            "ENCRYPTION_KEY is missing, weak, or a placeholder. "
            "Run: python scripts/credential_setup.py status. Restore the original key for existing data; do not generate a replacement."
        )
    return value


def has_master_key() -> bool:
    """Return True if a valid ENCRYPTION_KEY is available."""
    try:
        _raw_encryption_key()
        return True
    except Exception:
        return False


def _cipher():
    digest = hashlib.sha256(_raw_encryption_key().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _legacy_cipher():
    raw = _raw_encryption_key().encode("utf-8")[:32].ljust(32, b"0")
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_secret(value):
    """Encrypt a non-empty value using the configured local master key."""
    if value is None or str(value) == "":
        return ""
    token = _cipher().encrypt(str(value).encode("utf-8")).decode("ascii")
    return ENCRYPTED_PREFIX + token


def decrypt_secret(value):
    """Decrypt current and pre-v1 Fernet values; reject invalid ciphertext."""
    stored = str(value or "")
    if not stored:
        return ""
    try:
        if stored.startswith(ENCRYPTED_PREFIX):
            token = stored[len(ENCRYPTED_PREFIX):]
            return _cipher().decrypt(token.encode("ascii")).decode("utf-8")
        if stored.startswith("gAAAA"):
            return _legacy_cipher().decrypt(stored.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise SecretConfigurationError(
            "A stored credential cannot be decrypted with ENCRYPTION_KEY."
        ) from exc
    raise SecretConfigurationError("Credential is not encrypted.")


# Aliases for Task 6 and cloud sync
encrypt_credential = encrypt_secret
decrypt_credential = decrypt_secret


def set_secret(key, value):
    """Encrypt and persist one approved credential; plaintext is never stored."""
    if key not in SENSITIVE_SETTING_KEYS:
        raise ValueError(f"Unsupported sensitive setting: {key}")
    from database import db_manager

    from credential_recovery import require_usable_key
    require_usable_key()
    db_manager.update_setting(key, encrypt_secret(value))


def get_secret(key, default=""):
    """Decrypt DB value, falling back to legacy environment only if DB is unconfigured."""
    if key not in SENSITIVE_SETTING_KEYS:
        raise ValueError(f"Unsupported sensitive setting: {key}")

    from database import db_manager

    try:
        stored = db_manager.get_setting(key, "")
    except sqlite3.OperationalError as exc:
        # config is imported before init_db on the first application start.
        if str(exc) == 'no such table: settings':
            return default if os.environ.get('CREDENTIAL_STORAGE') == 'db' else os.environ.get(key, default)
        raise

    if stored:
        if stored.startswith(ENCRYPTED_PREFIX):
            return decrypt_secret(stored)

        # A configured master key authorizes a one-time migration of old values.
        if stored.startswith("gAAAA"):
            plaintext = decrypt_secret(stored)
        else:
            _raw_encryption_key()  # Fail closed instead of consuming DB plaintext.
            plaintext = stored
        set_secret(key, plaintext)
        return plaintext

    env_value = None if os.environ.get('CREDENTIAL_STORAGE') == 'db' else os.environ.get(key)
    if env_value:
        return env_value

    return default


def secret_is_configured(key):
    """Return configuration status without returning the credential itself."""
    from database import db_manager

    try:
        if db_manager.get_setting(key, ""):
            return True
    except sqlite3.OperationalError:
        pass
    return os.environ.get('CREDENTIAL_STORAGE') != 'db' and bool(os.environ.get(key))


def migrate_plaintext_settings():
    """Migrate every existing sensitive DB value in one transaction."""
    _raw_encryption_key()
    from database import db_manager

    conn = db_manager._get_connection()
    try:
        cursor = conn.cursor()
        placeholders = ",".join("?" for _ in SENSITIVE_SETTING_KEYS)
        cursor.execute(
            f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
            tuple(SENSITIVE_SETTING_KEYS),
        )
        migrated = 0
        for key, stored in cursor.fetchall():
            if not stored:
                continue
            if stored.startswith(ENCRYPTED_PREFIX):
                decrypt_secret(stored)  # Verify the configured master key.
                continue
            plaintext = decrypt_secret(stored) if stored.startswith("gAAAA") else stored
            cursor.execute(
                "UPDATE settings SET value=? WHERE key=?",
                (encrypt_secret(plaintext), key),
            )
            migrated += 1
        conn.commit()
        return migrated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
