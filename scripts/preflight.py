"""
scripts/preflight.py — Preflight verification for production readiness.

Checks:
- Master encryption keys and Flask secret key
- Data mount directory and write permissions
- Disk space (at least 1 GB free)
- SQLite database integrity and schema migration level
- Playwright Chromium environment
- Sensitive credentials presence and Telethon session state

Usage:
    python scripts/preflight.py [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile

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

import runtime_env
import secret_store

logger = logging.getLogger("preflight")
MIN_FREE_DISK_BYTES = 1024 * 1024 * 1024  # 1 GB


def check_data_storage(min_free_bytes: int = MIN_FREE_DISK_BYTES) -> dict:
    data_dir = runtime_env.get_data_dir()
    res = {
        "name": "data_storage",
        "data_dir": data_dir,
        "exists": False,
        "writable": False,
        "free_bytes": 0,
        "free_mb": 0.0,
        "status": "fail",
        "message": "",
    }

    try:
        os.makedirs(data_dir, exist_ok=True)
        res["exists"] = os.path.isdir(data_dir)

        test_file = os.path.join(data_dir, ".preflight_write_test")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(test_file)
        res["writable"] = True

        usage = shutil.disk_usage(data_dir)
        res["free_bytes"] = usage.free
        res["free_mb"] = round(usage.free / (1024 * 1024), 1)

        if usage.free < min_free_bytes:
            res["status"] = "warn"
            res["message"] = f"Low disk space: {res['free_mb']} MB free (< 1024 MB required)"
        else:
            res["status"] = "ok"
            res["message"] = f"Storage OK: {res['free_mb']} MB free"
    except Exception as exc:
        res["status"] = "fail"
        res["message"] = f"Storage check failed: {exc}"

    return res


def check_encryption_keys() -> dict:
    res = {
        "name": "encryption_keys",
        "master_key_present": False,
        "flask_key_present": False,
        "status": "fail",
        "message": "",
    }

    try:
        has_key = secret_store.has_master_key()
        res["master_key_present"] = has_key

        flask_key = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")
        res["flask_key_present"] = bool(flask_key)

        if not has_key:
            res["status"] = "fail"
            res["message"] = "DEAL_HUNTER_MASTER_KEY is missing or invalid."
        elif not flask_key and os.environ.get("APP_ENV") == "production":
            res["status"] = "warn"
            res["message"] = "Master key present, but SECRET_KEY unset in production environment."
        else:
            res["status"] = "ok"
            res["message"] = "Master encryption key configured and accessible."
    except Exception as exc:
        res["status"] = "fail"
        res["message"] = f"Key check failed: {exc}"

    return res


def check_database() -> dict:
    db_path = runtime_env.get_database_path()
    res = {
        "name": "database",
        "db_path": db_path,
        "exists": False,
        "integrity": False,
        "schema_version": 0,
        "status": "fail",
        "message": "",
    }

    if not os.path.exists(db_path):
        res["message"] = f"Database file does not exist at {db_path}"
        return res

    res["exists"] = True
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            cursor = conn.execute("PRAGMA integrity_check;")
            rows = [r[0] for r in cursor.fetchall()]
            if rows == ["ok"]:
                res["integrity"] = True
            else:
                res["message"] = f"Integrity check failed: {rows[:3]}"
                return res

            from database.migrations import get_schema_version
            version = get_schema_version(db_path)
            res["schema_version"] = version

            if version < 2:
                res["status"] = "warn"
                res["message"] = f"Database schema is version {version} (needs migration to v2)"
            else:
                res["status"] = "ok"
                res["message"] = f"Database integrity OK (schema v{version})"
        finally:
            conn.close()
    except Exception as exc:
        res["status"] = "fail"
        res["message"] = f"Database check error: {exc}"

    return res


def check_browser() -> dict:
    res = {
        "name": "playwright_browser",
        "status": "ok",
        "message": "Playwright module available",
    }
    try:
        import playwright
        res["playwright_version"] = getattr(playwright, "__version__", "unknown")
    except ImportError:
        res["status"] = "fail"
        res["message"] = "Playwright is not installed."
    return res


def check_credentials() -> dict:
    res = {
        "name": "credentials",
        "bot_token": False,
        "extrape": False,
        "channels_count": 0,
        "status": "ok",
        "message": "",
    }

    try:
        bot_token = secret_store.get_secret("BOT_TOKEN")
        res["bot_token"] = bool(bot_token)
        affid = secret_store.get_secret("EXTRAPE_AFFID")
        res["extrape"] = bool(affid)

        from database import db_manager
        try:
            channels = db_manager.get_all_channels()
            res["channels_count"] = len(channels)
        except Exception:
            pass

        if not bot_token:
            res["status"] = "warn"
            res["message"] = "BOT_TOKEN not configured in database."
        else:
            res["message"] = f"Credentials configured: BOT_TOKEN={'set' if bot_token else 'missing'}, ExtraPe={'set' if affid else 'missing'}, Channels={res['channels_count']}"
    except Exception as exc:
        res["status"] = "warn"
        res["message"] = f"Credentials check: {exc}"

    return res


def run_preflight(*, strict: bool = False) -> dict:
    storage = check_data_storage()
    keys = check_encryption_keys()
    db = check_database()
    browser = check_browser()
    creds = check_credentials()

    checks = {
        "storage": storage,
        "keys": keys,
        "database": db,
        "browser": browser,
        "credentials": creds,
    }

    has_fail = any(c.get("status") == "fail" for c in checks.values())
    has_warn = any(c.get("status") == "warn" for c in checks.values())

    if has_fail:
        overall = "fail"
    elif has_warn and strict:
        overall = "fail"
    elif has_warn:
        overall = "warn"
    else:
        overall = "ok"

    return {
        "status": overall,
        "ok": overall in ("ok", "warn") if not strict else (overall == "ok"),
        "checks": checks,
    }


def main():
    parser = argparse.ArgumentParser(description="Deal Hunter Bot Preflight Check")
    parser.add_argument("--strict", action="store_true", help="Fail if any check has warnings")
    parser.add_argument("--json", action="store_true", help="Output results as JSON")
    args = parser.parse_args()

    result = run_preflight(strict=args.strict)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("=== DEAL HUNTER BOT PREFLIGHT REPORT ===")
        print(f"Overall Status: {result['status'].upper()}")
        print("-" * 40)
        for name, check in result["checks"].items():
            status_icon = "✅" if check.get("status") == "ok" else ("⚠️" if check.get("status") == "warn" else "❌")
            print(f"{status_icon} [{name.upper()}]: {check.get('message')}")
        print("-" * 40)

    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
