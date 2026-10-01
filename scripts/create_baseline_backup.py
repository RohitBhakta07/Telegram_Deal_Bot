"""Create an encrypted offline baseline recovery backup of the SQLite database.

Saves recovery materials outside the repository and cloud sync folders.
Never prints raw keys or sensitive data.
"""

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
LIVE_DB_PATH = ROOT / "database" / "bot_data.db"
RECOVERY_DIR = Path.home() / ".deal_hunter_recovery"


def create_baseline_backup():
    if not LIVE_DB_PATH.exists():
        raise FileNotFoundError(f"Database not found at {LIVE_DB_PATH}")

    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    temp_raw_backup = RECOVERY_DIR / "temp_backup.db"

    # Step 1: Use SQLite online backup API to copy database cleanly (including WAL)
    src_conn = sqlite3.connect(f"file:{LIVE_DB_PATH.as_posix()}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(temp_raw_backup))
    with dst_conn:
        src_conn.backup(dst_conn)
    src_conn.close()

    # Step 2: Verify integrity check on raw backup copy
    cur = dst_conn.cursor()
    cur.execute("PRAGMA integrity_check")
    integrity = cur.fetchone()[0]
    dst_conn.close()

    if integrity != "ok":
        temp_raw_backup.unlink(missing_ok=True)
        raise RuntimeError(f"Database integrity check failed: {integrity}")

    raw_data = temp_raw_backup.read_bytes()
    raw_sha256 = hashlib.sha256(raw_data).hexdigest()
    raw_size = len(raw_data)

    # Step 3: Generate dedicated backup recovery key and encrypt
    backup_key = Fernet.generate_key()
    cipher = Fernet(backup_key)
    encrypted_data = cipher.encrypt(raw_data)
    enc_sha256 = hashlib.sha256(encrypted_data).hexdigest()

    enc_backup_path = RECOVERY_DIR / "baseline_backup_20261001.db.enc"
    enc_backup_path.write_bytes(encrypted_data)

    # Clean up raw temp file
    temp_raw_backup.unlink(missing_ok=True)

    # Step 4: Save recovery key separately with restricted permissions
    key_path = RECOVERY_DIR / "recovery_key.txt"
    key_path.write_bytes(backup_key)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass

    # Step 5: Verify decryption round-trip
    decrypted_check = cipher.decrypt(enc_backup_path.read_bytes())
    if hashlib.sha256(decrypted_check).hexdigest() != raw_sha256:
        raise RuntimeError("Decryption verification failed: checksum mismatch")

    manifest = {
        "timestamp": "2026-10-01T23:59:00Z",
        "live_db_path": str(LIVE_DB_PATH),
        "backup_path": str(enc_backup_path),
        "recovery_key_path": str(key_path),
        "raw_size_bytes": raw_size,
        "raw_sha256": raw_sha256,
        "encrypted_size_bytes": len(encrypted_data),
        "encrypted_sha256": enc_sha256,
        "integrity_check": integrity,
        "verified_decryptable": True,
    }

    manifest_path = RECOVERY_DIR / "baseline_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return manifest


def main():
    manifest = create_baseline_backup()
    print("Baseline recovery backup completed successfully:")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
