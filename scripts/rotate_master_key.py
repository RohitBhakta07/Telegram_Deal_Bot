"""
scripts/rotate_master_key.py — Rotate master encryption key transactionally with journaled rollback.

Workflow:
1. Ensure worker is not running (WorkerLock)
2. Create pre-rotation database backup
3. Read all encrypted credentials using old key
4. Re-encrypt all credentials using new key
5. Transactionally update SQLite database
6. Verify round-trip decryption with new key
7. Update local configuration (.env) with new key
8. In case of failure at any step, rolls back to original state
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys

from cryptography.fernet import Fernet

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from database import db_manager
import runtime_env
from runtime_lock import WorkerAlreadyRunningError, WorkerLock
from secret_store import ENCRYPTED_PREFIX, SENSITIVE_SETTING_KEYS

logger = logging.getLogger("key_rotation")


def _cipher_from_key(key: str) -> Fernet:
    digest = hashlib.sha256(key.strip().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _legacy_cipher_from_key(key: str) -> Fernet:
    raw = key.strip().encode("utf-8")[:32].ljust(32, b"0")
    return Fernet(base64.urlsafe_b64encode(raw))


def rotate_master_key(
    old_key: str,
    new_key: str,
    db_path: Path | str | None = None,
    skip_lock: bool = False,
    fail_at_step: str | None = None,
) -> bool:
    """
    Rotate master encryption key transactionally.
    fail_at_step: Used for testing rollback at specific stages.
    """
    if len(new_key.strip()) < 32:
        print("❌ New key must be at least 32 characters long.", file=sys.stderr)
        return False

    if old_key.strip() == new_key.strip():
        print("❌ New key must be different from old key.", file=sys.stderr)
        return False

    worker_lock = None
    if not skip_lock:
        worker_lock = WorkerLock()
        try:
            worker_lock.acquire()
        except WorkerAlreadyRunningError:
            print("❌ Cannot rotate key while worker is running!", file=sys.stderr)
            return False

    target_db = Path(db_path or runtime_env.get_database_path())
    if not target_db.exists():
        print(f"❌ Database not found at {target_db}", file=sys.stderr)
        if worker_lock:
            worker_lock.release()
        return False

    backup_path = target_db.with_suffix(".db.pre_rotation_bak")
    journal_path = target_db.with_suffix(".rotation_journal.json")

    # Step 1: Backup database
    shutil.copy2(target_db, backup_path)
    journal = {
        "step": "backup_created",
        "old_key_hash": hashlib.sha256(old_key.encode()).hexdigest(),
        "new_key_hash": hashlib.sha256(new_key.encode()).hexdigest(),
    }
    with open(journal_path, "w", encoding="utf-8") as jf:
        json.dump(journal, jf)

    if fail_at_step == "after_backup":
        shutil.copy2(backup_path, target_db)
        if backup_path.exists():
            backup_path.unlink()
        if journal_path.exists():
            journal_path.unlink()
        if worker_lock:
            worker_lock.release()
        raise RuntimeError("Simulated crash after backup")

    old_cipher = _cipher_from_key(old_key)
    old_legacy_cipher = _legacy_cipher_from_key(old_key)
    new_cipher = _cipher_from_key(new_key)

    conn = sqlite3.connect(str(target_db), timeout=10.0)
    try:
        # Step 2: Decrypt with old cipher and re-encrypt with new cipher
        cur = conn.cursor()
        cur.execute("SELECT key, value FROM settings")
        rows = cur.fetchall()

        re_encrypted: dict[str, str] = {}
        for key, val in rows:
            if key in SENSITIVE_SETTING_KEYS and val and val.startswith(ENCRYPTED_PREFIX):
                ciphertext = val[len(ENCRYPTED_PREFIX):].encode("utf-8")
                plaintext = None
                try:
                    plaintext = old_cipher.decrypt(ciphertext).decode("utf-8")
                except Exception:
                    try:
                        plaintext = old_legacy_cipher.decrypt(ciphertext).decode("utf-8")
                    except Exception as exc:
                        raise RuntimeError(f"Failed to decrypt credential '{key}' with old key: {exc}")

                new_ciphertext = ENCRYPTED_PREFIX + new_cipher.encrypt(plaintext.encode("utf-8")).decode("utf-8")
                re_encrypted[key] = new_ciphertext

        if fail_at_step == "before_db_commit":
            raise RuntimeError("Simulated crash before DB commit")

        # Step 3: Transactionally update DB
        for key, new_val in re_encrypted.items():
            cur.execute("UPDATE settings SET value = ? WHERE key = ?", (new_val, key))
        conn.commit()

        # Step 4: Verify all re-encrypted credentials can be decrypted with new key
        for key, new_val in re_encrypted.items():
            ct = new_val[len(ENCRYPTED_PREFIX):].encode("utf-8")
            verified_plain = new_cipher.decrypt(ct).decode("utf-8")
            if not verified_plain:
                raise RuntimeError(f"Verification decryption empty for '{key}'")

        journal["step"] = "db_reencrypted"
        with open(journal_path, "w", encoding="utf-8") as jf:
            json.dump(journal, jf)

        if fail_at_step == "after_db_commit":
            raise RuntimeError("Simulated crash after DB commit")

        # Step 5: Update private .env if it exists
        env_path = runtime_env.private_env_path()
        if env_path.exists():
            content = env_path.read_text(encoding="utf-8")
            lines = content.splitlines()
            new_lines = []
            found = False
            for line in lines:
                if line.startswith("ENCRYPTION_KEY="):
                    new_lines.append(f"ENCRYPTION_KEY={new_key}")
                    found = True
                else:
                    new_lines.append(line)
            if not found:
                new_lines.append(f"ENCRYPTION_KEY={new_key}")
            env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

        # Clean up journal and pre-rotation backup
        if backup_path.exists():
            backup_path.unlink()
        if journal_path.exists():
            journal_path.unlink()

        print("=== KEY ROTATION SUCCESSFUL ===")
        print(f"Database:     {target_db.name}")
        print(f"Credentials:  {len(re_encrypted)} sensitive settings re-encrypted and verified")
        print("=" * 31)
        return True

    except Exception as exc:
        conn.rollback()
        conn.close()
        # Roll back database to pre-rotation backup
        if backup_path.exists():
            shutil.copy2(backup_path, target_db)
            backup_path.unlink()
        if journal_path.exists():
            journal_path.unlink()
        print(f"❌ Key rotation failed and was rolled back cleanly: {exc}", file=sys.stderr)
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass
        if worker_lock:
            worker_lock.release()


def main():
    parser = argparse.ArgumentParser(description="Deal Hunter Bot Master Key Rotation")
    parser.add_argument("--old-key", required=True, help="Current master encryption key")
    parser.add_argument("--new-key", required=True, help="New master encryption key (min 32 chars)")
    parser.add_argument("--db-path", default=None, help="Path to bot_data.db")
    args = parser.parse_args()

    success = rotate_master_key(args.old_key, args.new_key, db_path=args.db_path)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
