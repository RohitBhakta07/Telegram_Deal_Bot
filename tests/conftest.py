"""Session-wide pytest configuration ensuring strict isolation from live data and secrets."""

import os
import tempfile
from pathlib import Path

_test_tmp = tempfile.TemporaryDirectory(prefix="deal_hunter_test_")
_test_path = Path(_test_tmp.name)

# Ensure synthetic keys are set before any module loads
os.environ["ENCRYPTION_KEY"] = "t" * 64
os.environ["FLASK_SECRET_KEY"] = "f" * 64
os.environ["DEAL_HUNTER_ENV_FILE"] = str(_test_path / ".env")
os.environ["DEAL_HUNTER_DATA_DIR"] = str(_test_path / "data")

# Create isolated test environment file
(_test_path / ".env").write_text(
    f"ENCRYPTION_KEY={'t'*64}\nFLASK_SECRET_KEY={'f'*64}\n", encoding="utf-8"
)

from database import db_manager

# Ensure db_manager uses the isolated test database by default
db_manager.DB_PATH = str(_test_path / "test_bot_data.db")
db_manager.init_db()
