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


API_ID = _load_secret('API_ID')
API_HASH = _load_secret('API_HASH')
BOT_TOKEN = _load_secret('BOT_TOKEN')
EXTRAPE_AFFID = _load_secret('EXTRAPE_AFFID')
EXTRAPE_PARAM1 = _load_secret('EXTRAPE_PARAM1')

DB_PATH = str(database_path())
SESSION_PATH = str(sessions_dir())

if not BOT_TOKEN or not API_ID:
    print("Warning: Dashboard mein API keys save nahi hain!")
