"""
tests/test_backup_restore.py — Comprehensive tests for backup, restore, and key rotation.
"""
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
import time

import pytest

from backup_manager import BackupCoordinator, get_backup_cipher, sha256_file
from database import db_manager
from database.migrations import run_migrations
from runtime_lock import WorkerAlreadyRunningError, WorkerLock
from scripts.restore_state import restore_archive
from scripts.rotate_master_key import rotate_master_key
from secret_store import ENCRYPTED_PREFIX, set_secret, get_secret


@pytest.fixture
def backup_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "bot_data.db"

    monkeypatch.setattr("runtime_env.get_data_dir", lambda: str(data_dir))
    monkeypatch.setattr("runtime_env.get_database_path", lambda: str(db_path))
    monkeypatch.setattr("runtime_env.sessions_dir", lambda: data_dir / "sessions")
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_path))

    # Initialize DB with WAL mode
    db_manager.init_db()
    run_migrations(db_path)

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("INSERT INTO settings (key, value) VALUES ('test_key', 'test_val')")
    conn.commit()
    conn.close()

    key = "b" * 64
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", key)
    monkeypatch.setenv("ENCRYPTION_KEY", key)

    return {
        "data_dir": data_dir,
        "db_path": db_path,
        "key": key,
    }


def test_backup_live_wal_snapshot(backup_env):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    assert archive_path.exists()
    assert archive_path.name.startswith("backup_")
    assert archive_path.name.endswith(".tar.enc")


def test_backup_encryption_and_manifest(backup_env):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    # Raw file should NOT contain plain SQLite header string
    raw_content = archive_path.read_bytes()
    assert b"SQLite format 3" not in raw_content

    # Verification must succeed
    ok, manifest = coordinator.verify_backup(archive_path, key=backup_env["key"])
    assert ok is True
    assert "bot_data.db" in manifest["files"]
    assert manifest["schema_version"] >= 2
    # Ensure no secret strings in manifest
    assert "test_val" not in str(manifest)


def test_backup_verification_wrong_key(backup_env):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    wrong_key = "w" * 64
    ok, manifest = coordinator.verify_backup(archive_path, key=wrong_key)
    assert ok is False
    assert "decryption_failed" in manifest.get("error", "")


def test_backup_corrupted_archive(backup_env):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    # Truncate archive
    archive_path.write_bytes(archive_path.read_bytes()[:100])

    ok, manifest = coordinator.verify_backup(archive_path, key=backup_env["key"])
    assert ok is False


def test_backup_path_traversal_protection(backup_env, tmp_path):
    # Construct an encrypted tar containing a malicious path
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w:gz") as tar:
        fake_data = b"malicious content"
        tarinfo = tarfile.TarInfo(name="../outside.txt")
        tarinfo.size = len(fake_data)
        tar.addfile(tarinfo, io.BytesIO(fake_data))

    cipher = get_backup_cipher(backup_env["key"])
    malicious_archive = tmp_path / "malicious.tar.enc"
    malicious_archive.write_bytes(cipher.encrypt(tar_buffer.getvalue()))

    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    ok, manifest = coordinator.verify_backup(malicious_archive, key=backup_env["key"])
    assert ok is False
    assert "path_traversal" in manifest.get("error", "")


def test_retention_policy_enforcement(backup_env):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    backups_dir = coordinator.backups_dir

    # Create 5 fake backup files with different timestamps
    now = time.time()
    old_time = now - (10 * 86400)  # 10 days ago (older than 7 days)
    recent_time = now - 3600       # 1 hour ago

    old_file = backups_dir / "backup_20260101_000000.tar.enc"
    old_file.write_bytes(b"old backup content" * 10)
    os.utime(old_file, (old_time, old_time))

    new_file = backups_dir / "backup_20261001_000000.tar.enc"
    new_file.write_bytes(b"new backup content" * 10)
    os.utime(new_file, (recent_time, recent_time))

    removed = coordinator.enforce_retention(retention_days=7)
    assert old_file.name in removed
    assert not old_file.exists()
    assert new_file.exists()


def test_restore_refuses_when_worker_running(backup_env, monkeypatch):
    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    # Simulate worker lock being held
    lock = WorkerLock()
    lock.acquire()
    try:
        success = restore_archive(
            archive_path,
            key=backup_env["key"],
            target_data_dir=backup_env["data_dir"],
            skip_lock=False,
        )
        assert success is False
    finally:
        lock.release()


def test_restore_into_target_sets_paused(backup_env):
    # Set bot_status to ON before backup
    conn = sqlite3.connect(str(backup_env["db_path"]))
    conn.execute("UPDATE settings SET value = 'ON' WHERE key = 'bot_status'")
    conn.commit()
    conn.close()

    coordinator = BackupCoordinator(data_dir=backup_env["data_dir"])
    archive_path = coordinator.create_snapshot(key=backup_env["key"])

    # Restore archive
    success = restore_archive(
        archive_path,
        key=backup_env["key"],
        target_data_dir=backup_env["data_dir"],
        skip_lock=True,
    )
    assert success is True

    # Assert restored database has bot_status = 'OFF'
    conn = sqlite3.connect(str(backup_env["db_path"]))
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'bot_status'")
    row = cur.fetchone()
    conn.close()

    assert row is not None
    assert row[0] == "OFF"


def test_restore_rollback_on_corrupt_archive(backup_env, tmp_path):
    corrupt_archive = tmp_path / "corrupt.tar.enc"
    corrupt_archive.write_bytes(b"garbage bytes")

    # Modify live DB
    conn = sqlite3.connect(str(backup_env["db_path"]))
    conn.execute("INSERT INTO settings (key, value) VALUES ('live_canary', 'present')")
    conn.commit()
    conn.close()

    success = restore_archive(
        corrupt_archive,
        key=backup_env["key"],
        target_data_dir=backup_env["data_dir"],
        skip_lock=True,
    )
    assert success is False

    # Live canary should still be present!
    conn = sqlite3.connect(str(backup_env["db_path"]))
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'live_canary'")
    assert cur.fetchone()[0] == "present"
    conn.close()


def test_key_rotation_atomic_success(backup_env):
    old_key = "o" * 64
    new_key = "n" * 64

    # Save credentials under old key
    import secret_store
    from cryptography.fernet import Fernet
    import base64
    import hashlib

    old_cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(old_key.encode()).digest()))
    encrypted_token = ENCRYPTED_PREFIX + old_cipher.encrypt(b"token_val_12345").decode()

    conn = sqlite3.connect(str(backup_env["db_path"]))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('BOT_TOKEN', ?)", (encrypted_token,))
    conn.commit()
    conn.close()

    success = rotate_master_key(
        old_key,
        new_key,
        db_path=backup_env["db_path"],
        skip_lock=True,
    )
    assert success is True

    # Verify that new key decrypts BOT_TOKEN
    new_cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(new_key.encode()).digest()))
    conn = sqlite3.connect(str(backup_env["db_path"]))
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'BOT_TOKEN'")
    val = cur.fetchone()[0]
    conn.close()

    assert val.startswith(ENCRYPTED_PREFIX)
    plain = new_cipher.decrypt(val[len(ENCRYPTED_PREFIX):].encode()).decode()
    assert plain == "token_val_12345"


def test_key_rotation_rollback_on_failure(backup_env):
    old_key = "o" * 64
    new_key = "n" * 64

    import base64, hashlib
    from cryptography.fernet import Fernet

    old_cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(old_key.encode()).digest()))
    orig_token = ENCRYPTED_PREFIX + old_cipher.encrypt(b"unbroken_token").decode()

    conn = sqlite3.connect(str(backup_env["db_path"]))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('BOT_TOKEN', ?)", (orig_token,))
    conn.commit()
    conn.close()

    # Trigger failure during rotation
    success = rotate_master_key(
        old_key,
        new_key,
        db_path=backup_env["db_path"],
        skip_lock=True,
        fail_at_step="before_db_commit",
    )
    assert success is False

    # Original ciphertext must be intact
    conn = sqlite3.connect(str(backup_env["db_path"]))
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'BOT_TOKEN'")
    val = cur.fetchone()[0]
    conn.close()

    assert val == orig_token
    plain = old_cipher.decrypt(val[len(ENCRYPTED_PREFIX):].encode()).decode()
    assert plain == "unbroken_token"
