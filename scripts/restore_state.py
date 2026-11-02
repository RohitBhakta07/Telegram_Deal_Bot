"""
scripts/restore_state.py — Restore an encrypted backup archive safely.

Safety guarantees:
- Worker must be stopped/fenced (checks WorkerLock)
- Archive decrypted and verified in staging before touching live files
- Restored database has bot_status forced to 'OFF' (always paused)
- Pre-restore live files are preserved in a fallback directory before replacement
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tarfile
import time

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

from backup_manager import BackupCoordinator, get_backup_cipher
from database.migrations import get_schema_version
import runtime_env
from runtime_lock import WorkerAlreadyRunningError, WorkerLock

logger = logging.getLogger("restore")


def restore_archive(
    archive_path: Path | str,
    key: str | None = None,
    target_data_dir: Path | str | None = None,
    skip_lock: bool = False,
) -> bool:
    path = Path(archive_path)
    if not path.exists():
        print(f"❌ Archive not found: {path}", file=sys.stderr)
        return False

    # 1. Enforce worker exclusivity fence
    worker_lock = None
    if not skip_lock:
        worker_lock = WorkerLock()
        try:
            worker_lock.acquire()
        except WorkerAlreadyRunningError:
            print("❌ CANNOT RESTORE: Worker process is currently running!", file=sys.stderr)
            print("Stop the worker and ensure the instance is fenced before restoring.", file=sys.stderr)
            return False

    data_dir = Path(target_data_dir or runtime_env.get_data_dir())
    staging_dir = data_dir / f".restore_staging_{int(time.time())}"
    fallback_dir = data_dir / f".pre_restore_backup_{int(time.time())}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 2. Decrypt and verify in staging
        coordinator = BackupCoordinator(data_dir=data_dir)
        ok, manifest = coordinator.verify_backup(path, key=key)
        if not ok:
            print(f"❌ Backup verification failed: {manifest.get('error')}", file=sys.stderr)
            return False

        cipher = get_backup_cipher(key)
        with open(path, "rb") as f:
            encrypted_data = f.read()

        decrypted = cipher.decrypt(encrypted_data)
        tar_buffer = io.BytesIO(decrypted)

        with tarfile.open(fileobj=tar_buffer, mode="r:gz") as tar:
            for member in tar.getmembers():
                if member.name.startswith("/") or ".." in member.name:
                    print(f"❌ Refusing to extract unsafe archive entry: {member.name}", file=sys.stderr)
                    return False
            tar.extractall(path=staging_dir)

        staged_db = staging_dir / "bot_data.db"
        if not staged_db.exists():
            print("❌ bot_data.db missing from extracted archive", file=sys.stderr)
            return False

        # 3. Enforce paused state on restored database
        conn = sqlite3.connect(str(staged_db))
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('bot_status', 'OFF') "
                "ON CONFLICT(key) DO UPDATE SET value = 'OFF'"
            )
            conn.commit()
        finally:
            conn.close()

        # 4. Create pre-restore safety fallback
        fallback_dir.mkdir(parents=True, exist_ok=True)
        live_db = Path(runtime_env.get_database_path())
        if live_db.exists():
            shutil.copy2(live_db, fallback_dir / live_db.name)

        live_sessions = Path(runtime_env.sessions_dir())
        if live_sessions.exists() and live_sessions.is_dir():
            shutil.copytree(live_sessions, fallback_dir / "sessions", dirs_exist_ok=True)

        # 5. Swap staged files into live production paths
        live_db.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staged_db, live_db)

        staged_sessions = staging_dir / "sessions"
        if staged_sessions.exists() and staged_sessions.is_dir():
            live_sessions.mkdir(parents=True, exist_ok=True)
            for s_file in staged_sessions.iterdir():
                if s_file.is_file():
                    shutil.copy2(s_file, live_sessions / s_file.name)

        schema_ver = get_schema_version(live_db)

        print("=== RESTORE SUCCESSFUL ===")
        print(f"Archive:       {path.name}")
        print(f"Restored to:   {data_dir}")
        print(f"Schema:        v{schema_ver}")
        print("Bot Status:    PAUSED (bot_status = 'OFF')")
        print("Safety Notice: Reconcile recent delivery history with channels before re-enabling bot.")
        print(f"Fallback copy: {fallback_dir.name}")
        print("=" * 26)
        return True

    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
        if worker_lock:
            worker_lock.release()


def main():
    parser = argparse.ArgumentParser(description="Deal Hunter Bot Safe Restore")
    parser.add_argument("archive", help="Path to .tar.enc backup archive")
    parser.add_argument("--key", default=None, help="Backup encryption key")
    parser.add_argument("--target-dir", default=None, help="Target data directory")
    parser.add_argument("--force-no-lock", action="store_true", help="Skip worker lock check (test only)")
    args = parser.parse_args()

    success = restore_archive(
        args.archive,
        key=args.key,
        target_data_dir=args.target_dir,
        skip_lock=args.force_no_lock,
    )
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
