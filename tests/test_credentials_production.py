"""Tests for Task 2: Credential persistence, atomic updates, and validation."""

import os
import sqlite3
import pytest
from unittest.mock import Mock, patch

from database import db_manager
from secret_store import (
    ENCRYPTED_PREFIX,
    SecretConfigurationError,
    decrypt_secret,
    encrypt_secret,
    get_secret,
    set_secret,
)


@pytest.fixture
def clean_secret_env(tmp_path, monkeypatch):
    """Provide an isolated environment with synthetic keys and empty database."""
    db_file = tmp_path / "credentials_test.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    monkeypatch.setenv("ENCRYPTION_KEY", "k" * 64)
    monkeypatch.setenv("FLASK_SECRET_KEY", "f" * 64)
    db_manager.init_db()
    return db_file


def test_saved_db_secret_wins_over_legacy_environment(clean_secret_env, monkeypatch):
    """Database setting takes precedence over legacy environment variable."""
    monkeypatch.setenv("BOT_TOKEN", "old-env-token")
    set_secret("BOT_TOKEN", "new-db-token")
    assert get_secret("BOT_TOKEN") == "new-db-token"


def test_fallback_to_environment_if_db_empty(clean_secret_env, monkeypatch):
    """If DB has no value, fallback to environment variable."""
    monkeypatch.setenv("BOT_TOKEN", "fallback-env-token")
    assert get_secret("BOT_TOKEN") == "fallback-env-token"


def test_blank_value_preserves_existing_secret(clean_secret_env):
    """Saving empty string must preserve existing secret when using atomic save."""
    from credential_validation import save_credentials_atomic

    set_secret("BOT_TOKEN", "preserve-this-token")
    # Submitting empty value should keep preserved value
    save_credentials_atomic({"BOT_TOKEN": ""})
    assert get_secret("BOT_TOKEN") == "preserve-this-token"


def test_explicit_clear_removes_secret(clean_secret_env):
    """Explicit clear removes credential and marks check not_configured."""
    from credential_validation import clear_secret_atomic

    set_secret("BOT_TOKEN", "to-be-deleted")
    assert get_secret("BOT_TOKEN") == "to-be-deleted"
    clear_secret_atomic("BOT_TOKEN")
    assert get_secret("BOT_TOKEN") == ""


def test_atomic_save_rolls_back_on_error(clean_secret_env, monkeypatch):
    """If any secret fails encryption or validation, no secrets are updated."""
    from credential_validation import save_credentials_atomic

    set_secret("API_ID", "initial-id")
    set_secret("BOT_TOKEN", "initial-token")

    # Force a failure during batch
    with pytest.raises(Exception):
        save_credentials_atomic({
            "API_ID": "updated-id",
            "INVALID_KEY": "bad-value",  # Should cause failure
        })

    # Values must remain untouched
    assert get_secret("API_ID") == "initial-id"
    assert get_secret("BOT_TOKEN") == "initial-token"


def test_credential_change_invalidates_check_version(clean_secret_env):
    """Updating a credential bumps check version and resets validation status."""
    from credential_validation import (
        get_credential_status,
        record_credential_check,
        save_credentials_atomic,
    )

    save_credentials_atomic({"BOT_TOKEN": "token-1"})
    record_credential_check("BOT_TOKEN", "validated", "200_OK")
    st1 = get_credential_status("BOT_TOKEN")
    assert st1["state"] == "validated"
    ver1 = st1["version"]

    # Now change token
    save_credentials_atomic({"BOT_TOKEN": "token-2"})
    st2 = get_credential_status("BOT_TOKEN")
    assert st2["version"] > ver1
    assert st2["state"] == "stored"  # Reverted to stored pending re-validation


def test_validation_distinguishes_401_and_unavailable():
    """Bot token validation identifies 401 as invalid, connection error as unavailable."""
    import requests
    from credential_validation import validate_bot_token

    # Mock 401 response
    mock_401 = Mock()
    mock_401.status_code = 401
    mock_401.json.return_value = {"ok": False, "description": "Unauthorized"}

    with patch("requests.get", return_value=mock_401):
        status, msg = validate_bot_token("dummy:token")
        assert status == "invalid"
        assert "401" in msg

    # Mock ConnectionError
    with patch("requests.get", side_effect=requests.exceptions.ConnectionError("Network down")):
        status, msg = validate_bot_token("dummy:token")
        assert status == "unavailable"
        assert "Connection" in msg or "Network" in msg


def test_password_change_invalidates_active_dashboard_sessions(clean_secret_env):
    """Changing password bumps auth version, invalidating prior session versions."""
    from credential_validation import (
        get_user_auth_version,
        invalidate_user_sessions,
    )

    v1 = get_user_auth_version("admin")
    invalidate_user_sessions("admin")
    v2 = get_user_auth_version("admin")
    assert v2 > v1
