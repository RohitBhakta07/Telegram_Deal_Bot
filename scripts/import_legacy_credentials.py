"""Explicit import tool for migrating credentials from legacy .env or environment into SQLite.

Previews source locations and commits all selected credentials atomically.
Never prints raw credentials or keys.
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values
from runtime_env import LEGACY_ENV_PATH, private_env_path
from secret_store import SENSITIVE_SETTING_KEYS, get_secret, secret_is_configured
from credential_validation import save_credentials_atomic


def discover_credentials():
    priv_env = private_env_path()
    priv_vals = dotenv_values(priv_env) if priv_env.exists() else {}
    legacy_vals = dotenv_values(LEGACY_ENV_PATH) if LEGACY_ENV_PATH.exists() else {}

    discovered = {}
    for key in sorted(SENSITIVE_SETTING_KEYS):
        sources = []
        val = None

        if key in priv_vals and priv_vals[key]:
            sources.append(f"private_env ({priv_env.name})")
            val = val or priv_vals[key].strip()
        if key in legacy_vals and legacy_vals[key]:
            sources.append(f"legacy_env ({LEGACY_ENV_PATH.name})")
            val = val or legacy_vals[key].strip()
        if os.environ.get(key):
            sources.append("process_env")
            val = val or os.environ[key].strip()

        db_configured = secret_is_configured(key)
        discovered[key] = {
            "sources": sources,
            "has_candidate": bool(val),
            "candidate_len": len(val) if val else 0,
            "db_already_configured": db_configured,
            "candidate_value": val,
        }
    return discovered


def main():
    parser = argparse.ArgumentParser(description="Preview and import legacy credentials into encrypted SQLite.")
    parser.add_argument("--commit", action="store_true", help="Atomically commit discovered credentials to database.")
    args = parser.parse_args()

    discovered = discover_credentials()
    print("=== Credential Discovery Preview ===")
    to_commit = {}
    for key, info in discovered.items():
        src_str = ", ".join(info["sources"]) if info["sources"] else "none"
        db_str = "STORED" if info["db_already_configured"] else "EMPTY"
        print(f"  {key:<16}: DB={db_str:<7} Sources=[{src_str}] (len={info['candidate_len']})")
        if info["has_candidate"] and not info["db_already_configured"]:
            to_commit[key] = info["candidate_value"]

    if not to_commit:
        print("\nNo unmigrated credentials found to import.")
        return

    print(f"\nCandidates ready for atomic migration: {list(to_commit.keys())}")
    if args.commit:
        from database import db_manager
        db_manager.init_db()
        count = save_credentials_atomic(to_commit, actor="cli_import")
        print(f"SUCCESS: Successfully encrypted and committed {count} credentials to SQLite.")
    else:
        print("Dry run complete. Use --commit to apply these credentials atomically to the database.")


if __name__ == "__main__":
    main()
