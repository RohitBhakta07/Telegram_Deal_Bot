"""Safe local recovery: status, initialize, restore, or explicitly reset saved data."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from credential_recovery import initialize_keys, key_status, reset_saved_data, restore_env
from runtime_env import private_env_path
from secret_store import SecretConfigurationError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Read-only diagnosis; never prints keys")
    sub.add_parser("initialize", help="Create keys only for fresh/unlocked installations")
    restore = sub.add_parser("restore", help="Verify original .env backup before installing it")
    restore.add_argument("--env-file", required=True)
    reset = sub.add_parser("reset", help="Backup and clear bot DB credentials/settings/channels/history/session")
    reset.add_argument("--confirm", help="Explicitly supply RESET SAVED BOT DATA, or type interactively")
    args = parser.parse_args()
    try:
        if args.command == "status":
            report = key_status()
            report.update(config_file=str(private_env_path()), config_exists=private_env_path().is_file())
            print(json.dumps(report, indent=2))
            return 0 if report["state"] == "ready" else 2
        if args.command == "initialize":
            initialize_keys()
        elif args.command == "restore":
            restore_env(args.env_file)
        elif args.command == "reset":
            confirmation = args.confirm or input("This clears saved bot data after a protected backup. Type RESET SAVED BOT DATA: ")
            archive = reset_saved_data(confirmation=confirmation)
            print(f"Protected recovery archive: {archive}")
            print("Bot data reset. Publishing is OFF. Run python reset_dashboard_login.py, then start the dashboard and enter new credentials.")
        print("Key setup completed. Secret values were not printed. Restart the dashboard after setup.")
        return 0
    except SecretConfigurationError as exc:
        print(f"Recovery stopped: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Recovery stopped ({type(exc).__name__}). No secret values were printed. Check file access and run status.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
