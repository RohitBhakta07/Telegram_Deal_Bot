"""Session-wide pytest configuration ensuring strict isolation from live data and secrets."""

import os
import sys
import tempfile
from pathlib import Path

# Ensure repository root is on sys.path across all platforms/CI
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Prevent charmap UnicodeEncodeError on Windows redirected stdout
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
if hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

_test_path = Path(tempfile.mkdtemp(prefix="deal_hunter_test_"))

# Ensure synthetic keys are set before any module loads
os.environ["ENCRYPTION_KEY"] = "t" * 64
os.environ["FLASK_SECRET_KEY"] = "f" * 64
os.environ["DEAL_HUNTER_ENV_FILE"] = str(_test_path / ".env")
os.environ["DEAL_HUNTER_DATA_DIR"] = str(_test_path / "data")
os.environ.pop("SUPABASE_DB_URL", None)
os.environ.pop("DATABASE_URL", None)

import runtime_env
runtime_env.LEGACY_ENV_PATH = _test_path / ".legacy_missing.env"

# Create isolated test environment file
(_test_path / ".env").write_text(
    f"ENCRYPTION_KEY={'t'*64}\nFLASK_SECRET_KEY={'f'*64}\n", encoding="utf-8"
)

from database import db_manager

# Ensure db_manager uses the isolated test database by default
db_manager.DB_PATH = str(_test_path / "test_bot_data.db")
db_manager.init_db()

import pytest


@pytest.fixture(autouse=True)
def clean_postgres_test_env(monkeypatch):
    """Ensure automated tests run against local SQLite fallback without live remote PostgreSQL."""
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)


class SecretDbHelper:
    def __init__(self, path: Path):
        self._path = path

    def set_secret(self, key, value):
        from secret_store import set_secret
        set_secret(key, value)

    def get_secret(self, key, default=""):
        from secret_store import get_secret
        return get_secret(key, default)

    def __fspath__(self):
        return str(self._path)

    def __str__(self):
        return str(self._path)


@pytest.fixture
def secret_db(tmp_path, monkeypatch):
    test_db = tmp_path / "secrets.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(test_db))
    monkeypatch.setenv("DEAL_HUNTER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.setattr("runtime_env.LEGACY_ENV_PATH", tmp_path / "missing-legacy.env")
    monkeypatch.setenv("ENCRYPTION_KEY", "a" * 64)
    db_manager.init_db()
    from database.migrations import run_migrations
    run_migrations(test_db)
    return SecretDbHelper(test_db)
