"""Load private runtime configuration from an OS-local path outside the repo."""

import os
from pathlib import Path

from dotenv import dotenv_values


BASE_DIR = Path(__file__).resolve().parent
LEGACY_ENV_PATH = BASE_DIR / ".env"


def private_env_path():
    override = os.environ.get("DEAL_HUNTER_ENV_FILE")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "DealHunterBot" / ".env"
    config_root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_root / "deal-hunter-bot" / ".env"


def private_data_dir():
    """Directory for persistent runtime state, database, sessions, and artifacts."""
    override = os.environ.get("DEAL_HUNTER_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return private_env_path().parent


def get_data_dir() -> str:
    """Return string path to data directory."""
    return str(private_data_dir())


def database_path():
    """Return the centralized database path."""
    override_data = os.environ.get("DEAL_HUNTER_DATA_DIR")
    if override_data:
        return Path(override_data).expanduser().resolve() / "bot_data.db"
    repo_db = BASE_DIR / "database" / "bot_data.db"
    if repo_db.exists():
        return repo_db
    return private_data_dir() / "bot_data.db"


def get_database_path() -> str:
    """Return string path to database."""
    return str(database_path())


def sessions_dir():
    """Directory for Telethon sessions."""
    return private_data_dir() / "sessions"


def jobs_dir():
    """Directory for temporary media and job artifacts."""
    return private_data_dir() / "jobs"


def master_secret(name):
    """Read a local master key even if the process environment was not populated."""
    if name not in {"ENCRYPTION_KEY", "FLASK_SECRET_KEY"}:
        raise ValueError("Unsupported master secret")
    values = dotenv_values(private_env_path(), encoding="utf-8-sig", interpolate=False)
    secret_file = os.environ.get(name + "_FILE") or values.get(name + "_FILE")
    if secret_file:
        try:
            return Path(secret_file).expanduser().read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError) as exc:
            raise RuntimeError(f"Configured {name} secret file is unreadable; restore its mount.") from exc
    private_value = values.get(name)
    if private_value is not None:
        return private_value.strip()
    process_value = os.environ.get(name)
    if process_value is not None:
        return process_value.strip()
    return (dotenv_values(LEGACY_ENV_PATH, encoding="utf-8-sig", interpolate=False).get(name) or "").strip()


def load_runtime_env():
    """Use the private file as the local source of truth, with repo .env as fallback."""
    private_path = private_env_path()
    for key, value in dotenv_values(private_path, encoding="utf-8-sig", interpolate=False).items():
        if value is not None:
            os.environ[key] = value
    for key, value in dotenv_values(LEGACY_ENV_PATH, encoding="utf-8-sig", interpolate=False).items():
        if value is not None and key not in os.environ:
            os.environ[key] = value
    return private_path
