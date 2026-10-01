"""Read-only audit of runtime readiness, database integrity, and secret state.

This script never prints raw secrets or modifies state.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime_env import LEGACY_ENV_PATH, private_data_dir, private_env_path
from dotenv import dotenv_values


def audit_git():
    import subprocess
    try:
        branch = subprocess.check_output(
            ["git", "branch", "--show-current"], cwd=ROOT, text=True
        ).strip()
        head = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
        ).strip()
        dirty = bool(subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=ROOT, text=True
        ).strip())
        return {"branch": branch, "commit": head, "dirty": dirty}
    except Exception as e:
        return {"error": str(e)}


def audit_tools():
    return {
        "python_version": sys.version.split()[0],
        "python_executable": sys.executable,
        "has_uv": bool(shutil.which("uv")),
        "has_docker": bool(shutil.which("docker")),
        "has_ssh": bool(shutil.which("ssh")),
        "has_git": bool(shutil.which("git")),
        "has_oci": bool(shutil.which("oci")),
    }


def audit_database(db_path: Path):
    if not db_path.exists():
        return {"exists": False, "path": str(db_path)}

    info = {"exists": True, "path": str(db_path), "size_bytes": db_path.stat().st_size}
    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check")
        row = cur.fetchone()
        info["integrity_check"] = row[0] if row else "unknown"

        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [r[0] for r in cur.fetchall()]
        info["tables"] = tables

        counts = {}
        for tbl in ["channels", "categories", "sent_deals", "admin_users", "channel_deliveries", "jobs"]:
            if tbl in tables:
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")
                counts[tbl] = cur.fetchone()[0]
        info["counts"] = counts

        # Inspect settings keys and whether sensitive settings are encrypted
        sensitive_keys = {"API_ID", "API_HASH", "BOT_TOKEN", "EXTRAPE_AFFID", "EXTRAPE_PARAM1"}
        settings_info = {}
        if "settings" in tables:
            cur.execute("SELECT key, value FROM settings")
            for k, v in cur.fetchall():
                val_str = str(v or "")
                is_enc = val_str.startswith("enc:v1:")
                if k in sensitive_keys:
                    settings_info[k] = {
                        "configured": bool(val_str),
                        "encrypted": is_enc,
                        "ciphertext_length": len(val_str) if is_enc else None,
                    }
        info["sensitive_settings"] = settings_info
        conn.close()
    except Exception as e:
        info["error"] = str(e)
    return info


def audit_keys_and_session():
    priv_env = private_env_path()
    has_priv_env = priv_env.exists()
    has_legacy_env = LEGACY_ENV_PATH.exists()

    env_sources = []
    if has_priv_env:
        env_sources.append(str(priv_env))
    if has_legacy_env:
        env_sources.append(str(LEGACY_ENV_PATH))
    if os.environ.get("DEAL_HUNTER_ENV_FILE"):
        env_sources.append(f"env_override:{os.environ['DEAL_HUNTER_ENV_FILE']}")

    priv_values = dotenv_values(priv_env) if has_priv_env else {}
    legacy_values = dotenv_values(LEGACY_ENV_PATH) if has_legacy_env else {}

    def key_status(name):
        src = None
        present = False
        length_ok = False
        val = priv_values.get(name) or os.environ.get(name) or legacy_values.get(name) or ""
        val = val.strip()
        if val:
            present = True
            length_ok = len(val) >= 32 and val != "generate_at_least_32_random_characters"
            if name in priv_values:
                src = "private_env"
            elif name in os.environ:
                src = "environment"
            elif name in legacy_values:
                src = "legacy_env"
        return {"configured": present, "valid_length": length_ok, "source": src}

    session_candidates = [
        private_data_dir() / "sessions" / "extrape.session",
        ROOT / "userbot" / "sessions" / "extrape.session",
        ROOT / "userbot" / "extrape_session" / "extrape.session",
        ROOT / "userbot" / "extrape_session.session",
    ]
    existing_sessions = [str(p) for p in session_candidates if p.is_file()]

    return {
        "master_keys": {
            "ENCRYPTION_KEY": key_status("ENCRYPTION_KEY"),
            "FLASK_SECRET_KEY": key_status("FLASK_SECRET_KEY"),
        },
        "session_present": bool(existing_sessions),
        "session_paths": existing_sessions,
        "env_sources": env_sources,
    }


def run_audit():
    db_path = ROOT / "database" / "bot_data.db"
    report = {
        "git": audit_git(),
        "tools": audit_tools(),
        "database": audit_database(db_path),
        "keys_and_session": audit_keys_and_session(),
    }
    return report


def main():
    report = run_audit()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
