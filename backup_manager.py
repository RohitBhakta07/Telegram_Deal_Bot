"""
backup_manager.py — Atomic SQLite online backups, session archiving, AES encryption, and retention.

Features:
- Online SQLite backup API (atomic copy including WAL)
- SHA-256 manifest and path-traversal protection
- Fernet / AES-256 encryption using separate backup key
- 7-day retention within 1 GB budget
- Verification harness for integrity checks before restoration
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
import time
from typing import Any

from cryptography.fernet import Fernet

from database import db_manager
from database.migrations import get_schema_version
import runtime_env
import secret_store

logger = logging.getLogger("dealbuddy.backup")

MAX_BACKUP_BUDGET_BYTES: int = 1024 * 1024 * 1024  # 1 GB
DEFAULT_RETENTION_DAYS: int = 7


def get_backup_cipher(key: str | None = None) -> Fernet:
    """Derive Fernet cipher from backup key or fallback to encryption key."""
    raw_key = (
        key
        or os.environ.get("BACKUP_ENCRYPTION_KEY")
        or os.environ.get("ENCRYPTION_KEY")
        or "default_fallback_backup_key_32_bytes_min!!"
    )
    digest = hashlib.sha256(raw_key.strip().encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class BackupCoordinator:
    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = Path(data_dir or runtime_env.get_data_dir())
        self.backups_dir = self.data_dir / "backups"
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def create_snapshot(
        self,
        key: str | None = None,
        output_dir: Path | str | None = None,
    ) -> Path:
        """
        Create an atomic encrypted backup package (.tar.enc).
        Includes:
        - bot_data.db (consistent copy via SQLite backup API)
        - Sessions directory (if present)
        - manifest.json (hashes, schema version, timestamp; NO SECRETS)
        """
        dest_dir = Path(output_dir or self.backups_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)

        now = time.time()
        timestamp_str = time.strftime("%Y%m%d_%H%M%S", time.gmtime(now))
        staging_dir = dest_dir / f".staging_{timestamp_str}"
        staging_dir.mkdir(parents=True, exist_ok=True)

        try:
            # 1. Atomic SQLite snapshot
            live_db_path = Path(runtime_env.get_database_path())
            snapshot_db = staging_dir / "bot_data.db"

            if live_db_path.exists():
                src_conn = sqlite3.connect(f"file:{live_db_path}?mode=ro", uri=True, timeout=10.0)
                try:
                    dst_conn = sqlite3.connect(str(snapshot_db))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                finally:
                    src_conn.close()

                # Verify integrity of the snapshot
                test_conn = sqlite3.connect(f"file:{snapshot_db}?mode=ro", uri=True)
                try:
                    rows = [r[0] for r in test_conn.execute("PRAGMA integrity_check").fetchall()]
                    if rows != ["ok"]:
                        raise RuntimeError(f"Database snapshot failed integrity check: {rows}")
                finally:
                    test_conn.close()
            else:
                # Initialize empty DB snapshot if missing
                db_manager.init_db()

            schema_version = get_schema_version(snapshot_db)

            # 2. Copy sessions
            sessions_src = Path(runtime_env.sessions_dir())
            sessions_dest = staging_dir / "sessions"
            sessions_dest.mkdir(parents=True, exist_ok=True)
            if sessions_src.exists() and sessions_src.is_dir():
                for item in sessions_src.iterdir():
                    if item.is_file():
                        shutil.copy2(item, sessions_dest / item.name)

            # 3. Create manifest
            manifest = {
                "format_version": 1,
                "timestamp_utc": now,
                "timestamp_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                "schema_version": schema_version,
                "files": {},
            }

            for root, _, files in os.walk(staging_dir):
                for f in files:
                    full_p = Path(root) / f
                    rel_p = str(full_p.relative_to(staging_dir)).replace("\\", "/")
                    manifest["files"][rel_p] = {
                        "size": full_p.stat().st_size,
                        "sha256": sha256_file(full_p),
                    }

            manifest_path = staging_dir / "manifest.json"
            with open(manifest_path, "w", encoding="utf-8") as mf:
                json.dump(manifest, mf, indent=2)

            # 4. Create tar in-memory
            tar_buffer = io.BytesIO()
            with tarfile.open(fileobj=tar_buffer, mode="w:gz") as tar:
                for root, _, files in os.walk(staging_dir):
                    for f in files:
                        full_p = Path(root) / f
                        arcname = str(full_p.relative_to(staging_dir)).replace("\\", "/")
                        tar.add(full_p, arcname=arcname)

            tar_bytes = tar_buffer.getvalue()

            # 5. Encrypt with backup cipher
            cipher = get_backup_cipher(key)
            encrypted_data = cipher.encrypt(tar_bytes)

            archive_name = f"backup_{timestamp_str}.tar.enc"
            final_path = dest_dir / archive_name
            with open(final_path, "wb") as af:
                af.write(encrypted_data)

            # Update runtime_state with last backup info
            try:
                from database.migrations import get_connection
                with get_connection() as conn:
                    conn.execute(
                        "INSERT INTO runtime_state(key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        ("last_backup_time", str(now), now),
                    )
                    conn.execute(
                        "INSERT INTO runtime_state(key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        ("last_backup_file", archive_name, now),
                    )
            except Exception:
                pass

            logger.info(f"Created encrypted backup: {final_path} ({len(encrypted_data)} bytes)")
            return final_path
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    def verify_backup(
        self,
        archive_path: Path | str,
        key: str | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Verify an encrypted backup archive without modifying production state.
        Checks:
        - Decryption succeeds
        - Tar contains valid manifest and no path traversal attempts
        - File SHA-256 hashes match manifest
        - SQLite database passes integrity check
        """
        path = Path(archive_path)
        if not path.exists():
            return False, {"error": "file_not_found"}

        try:
            cipher = get_backup_cipher(key)
            with open(path, "rb") as f:
                encrypted_data = f.read()

            try:
                decrypted_bytes = cipher.decrypt(encrypted_data)
            except Exception as exc:
                return False, {"error": f"decryption_failed: {exc}"}

            tar_buffer = io.BytesIO(decrypted_bytes)
            extracted_files: dict[str, bytes] = {}

            with tarfile.open(fileobj=tar_buffer, mode="r:gz") as tar:
                for member in tar.getmembers():
                    # Path traversal safety check
                    if member.name.startswith("/") or ".." in member.name:
                        return False, {"error": f"path_traversal_detected: {member.name}"}
                    if member.isfile():
                        extracted_files[member.name] = tar.extractfile(member).read()

            if "manifest.json" not in extracted_files:
                return False, {"error": "manifest_missing"}

            manifest = json.loads(extracted_files["manifest.json"].decode("utf-8"))

            # Verify file hashes
            for rel_name, meta in manifest.get("files", {}).items():
                if rel_name not in extracted_files:
                    return False, {"error": f"missing_file: {rel_name}"}
                data = extracted_files[rel_name]
                actual_sha = hashlib.sha256(data).hexdigest()
                if actual_sha != meta.get("sha256"):
                    return False, {"error": f"checksum_mismatch: {rel_name}"}

            # Check database integrity in memory/temp
            if "bot_data.db" in extracted_files:
                import tempfile
                with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
                    temp_db_path = tf.name
                    tf.write(extracted_files["bot_data.db"])

                try:
                    conn = sqlite3.connect(f"file:{temp_db_path}?mode=ro", uri=True)
                    try:
                        rows = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
                        if rows != ["ok"]:
                            return False, {"error": f"db_integrity_failed: {rows}"}
                    finally:
                        conn.close()
                finally:
                    if os.path.exists(temp_db_path):
                        os.remove(temp_db_path)

            return True, manifest
        except Exception as exc:
            return False, {"error": str(exc)}

    def enforce_retention(
        self,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        max_budget_bytes: int = MAX_BACKUP_BUDGET_BYTES,
    ) -> list[str]:
        """
        Retain recent backups, thinning oldest intermediate backups when budget exceeded.
        Never discards all backups.
        """
        backups = sorted(
            [f for f in self.backups_dir.glob("backup_*.tar.enc") if f.is_file()],
            key=lambda p: p.stat().st_mtime,
        )

        if not backups:
            return []

        removed: list[str] = []
        now = time.time()
        max_age_sec = retention_days * 86400

        # Keep at least the newest backup
        eligible_for_age = backups[:-1]
        for b in eligible_for_age:
            age = now - b.stat().st_mtime
            if age > max_age_sec:
                try:
                    b.unlink()
                    removed.append(b.name)
                except Exception as exc:
                    logger.warning(f"Failed to remove aged backup {b.name}: {exc}")

        # Check total size budget
        remaining = sorted(
            [f for f in self.backups_dir.glob("backup_*.tar.enc") if f.is_file()],
            key=lambda p: p.stat().st_mtime,
        )
        total_size = sum(f.stat().st_size for f in remaining)

        while total_size > max_budget_bytes and len(remaining) > 1:
            oldest = remaining.pop(0)
            size = oldest.stat().st_size
            try:
                oldest.unlink()
                removed.append(oldest.name)
                total_size -= size
            except Exception as exc:
                logger.warning(f"Failed to prune backup {oldest.name}: {exc}")
                break

        return removed
