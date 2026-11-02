"""
scripts/backup_state.py — Create and verify an atomic encrypted backup.

Usage:
    python scripts/backup_state.py [--key <key>] [--output-dir <dir>]
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys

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

from backup_manager import BackupCoordinator, sha256_file


def main():
    parser = argparse.ArgumentParser(description="Deal Hunter Bot Backup Coordinator")
    parser.add_argument("--key", default=None, help="Separate backup encryption key (or uses env)")
    parser.add_argument("--output-dir", default=None, help="Directory to save the encrypted archive")
    args = parser.parse_args()

    coordinator = BackupCoordinator()
    print("Initiating atomic database snapshot and session archive...")
    archive_path = coordinator.create_snapshot(key=args.key, output_dir=args.output_dir)

    # Verify the created backup
    ok, manifest = coordinator.verify_backup(archive_path, key=args.key)
    if not ok:
        print(f"❌ Backup verification failed: {manifest.get('error')}", file=sys.stderr)
        sys.exit(1)

    # Enforce retention
    pruned = coordinator.enforce_retention()

    size_kb = round(archive_path.stat().st_size / 1024, 1)
    checksum = sha256_file(archive_path)

    print("=== BACKUP SUCCESSFUL ===")
    print(f"Archive:  {archive_path.name} ({size_kb} KB)")
    print(f"SHA-256:  {checksum}")
    print(f"Schema:   v{manifest.get('schema_version', 0)}")
    print(f"Files:    {list(manifest.get('files', {}).keys())}")
    if pruned:
        print(f"Pruned:   {len(pruned)} older backups according to retention policy")
    print("=" * 26)


if __name__ == "__main__":
    main()
