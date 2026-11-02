import os
import sys
from secret_store import SecretConfigurationError, get_secret
from runtime_env import database_path, load_runtime_env, private_data_dir, sessions_dir

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)

load_runtime_env()

def _load_secret(key):
    try:
        return get_secret(key)
    except SecretConfigurationError as exc:
        raise SystemExit(f"SECURITY CONFIG ERROR ({key}): {exc}") from exc


def __getattr__(name):
    # Importing config must not prevent the repair dashboard from starting.
    # Actual credential consumers still fail closed when a key is unavailable.
    from secret_store import SENSITIVE_SETTING_KEYS
    if name in SENSITIVE_SETTING_KEYS:
        return _load_secret(name)
    raise AttributeError(name)

DB_PATH = str(database_path())
SESSION_PATH = str(sessions_dir())
