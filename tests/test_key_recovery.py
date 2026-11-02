"""Regression tests use only synthetic keys and an isolated database."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import runtime_env
from database import db_manager
from secret_store import SecretConfigurationError, set_secret


@pytest.fixture
def recovery_state(tmp_path, monkeypatch):
    env = tmp_path / "private" / ".env"
    monkeypatch.setenv("DEAL_HUNTER_ENV_FILE", str(env))
    monkeypatch.setenv("DEAL_HUNTER_DATA_DIR", str(tmp_path / "data"))
    # Recovery tests own a synthetic installation; a live bot in the real
    # checkout must not interfere with their process-safety checks.
    monkeypatch.setattr(runtime_env, "BASE_DIR", tmp_path / "source")
    monkeypatch.setattr(runtime_env, "LEGACY_ENV_PATH", tmp_path / "missing.env")
    for name in ("ENCRYPTION_KEY", "FLASK_SECRET_KEY", "ENCRYPTION_KEY_FILE", "FLASK_SECRET_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(db_manager, "DB_PATH", str(tmp_path / "state.db"))
    db_manager.init_db()
    return env


def store_existing(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", "k" * 64)
    set_secret("API_ID", "12345")
    set_secret("BOT_TOKEN", "dummy-token")
    monkeypatch.delenv("ENCRYPTION_KEY")


def test_setup_does_not_create_key_over_encrypted_database(recovery_state, monkeypatch):
    from scripts import secure_local_secrets
    store_existing(monkeypatch)
    before = db_manager.get_setting("API_ID")
    monkeypatch.setattr(secure_local_secrets, "ENV_PATH", recovery_state)
    with pytest.raises(SecretConfigurationError, match="original"):
        secure_local_secrets.main()
    assert not recovery_state.exists()
    assert db_manager.get_setting("API_ID") == before


def test_status_distinguishes_missing_wrong_and_valid_key(recovery_state, monkeypatch):
    from credential_recovery import key_status
    store_existing(monkeypatch)
    assert key_status()["state"] == "missing_key"
    monkeypatch.setenv("ENCRYPTION_KEY", "w" * 64)
    assert key_status()["state"] == "wrong_key"
    monkeypatch.setenv("ENCRYPTION_KEY", "k" * 64)
    assert key_status()["state"] == "ready"
    assert "dummy-token" not in str(key_status())


def test_wrong_key_cannot_overwrite_one_credential(recovery_state, monkeypatch):
    from credential_validation import save_credentials_atomic
    store_existing(monkeypatch)
    before = db_manager.get_setting("BOT_TOKEN")
    monkeypatch.setenv("ENCRYPTION_KEY", "w" * 64)
    with pytest.raises(SecretConfigurationError):
        save_credentials_atomic({"BOT_TOKEN": "replacement"})
    assert db_manager.get_setting("BOT_TOKEN") == before


def test_secret_file_mount_and_missing_mount_fail_closed(recovery_state, monkeypatch, tmp_path):
    keyfile = tmp_path / "encryption.secret"
    keyfile.write_text("k" * 64 + "\n")
    monkeypatch.setenv("ENCRYPTION_KEY_FILE", str(keyfile))
    assert runtime_env.master_secret("ENCRYPTION_KEY") == "k" * 64
    keyfile.unlink()
    monkeypatch.setenv("ENCRYPTION_KEY", "w" * 64)
    with pytest.raises(RuntimeError, match="secret file"):
        runtime_env.master_secret("ENCRYPTION_KEY")


def test_restore_checks_all_credentials_before_writing(recovery_state, monkeypatch, tmp_path):
    from credential_recovery import restore_env
    store_existing(monkeypatch)
    backup = tmp_path / "backup.env"
    backup.write_text("ENCRYPTION_KEY=" + "w" * 64 + "\n")
    with pytest.raises(SecretConfigurationError):
        restore_env(backup)
    assert not recovery_state.exists()
    backup.write_text("ENCRYPTION_KEY=" + "k" * 64 + "\n")
    restore_env(backup)
    assert recovery_state.exists()
    from secret_store import get_secret
    assert get_secret("BOT_TOKEN") == "dummy-token"
    assert len(runtime_env.master_secret("FLASK_SECRET_KEY")) >= 32


def test_restore_refuses_existing_target(recovery_state, monkeypatch, tmp_path):
    from credential_recovery import restore_env
    recovery_state.parent.mkdir()
    recovery_state.write_text("ENCRYPTION_KEY=leave-me-alone\n")
    backup = tmp_path / "backup.env"
    backup.write_text("ENCRYPTION_KEY=" + "k" * 64 + "\n")
    with pytest.raises(SecretConfigurationError, match="exists"):
        restore_env(backup)
    assert recovery_state.read_text() == "ENCRYPTION_KEY=leave-me-alone\n"


def test_initialize_empty_install_is_idempotent(recovery_state):
    from credential_recovery import initialize_keys
    initialize_keys()
    before = recovery_state.read_bytes()
    initialize_keys()
    assert recovery_state.read_bytes() == before


def test_saved_credentials_survive_new_process(recovery_state, monkeypatch):
    from credential_recovery import initialize_keys
    target = runtime_env.database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db_manager, "DB_PATH", str(target))
    db_manager.init_db()
    initialize_keys()
    set_secret("BOT_TOKEN", "synthetic-persistence-test")
    check = "from secret_store import get_secret; assert get_secret('BOT_TOKEN') == 'synthetic-persistence-test'; print('restart-ok')"
    result = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "restart-ok"


def test_db_managed_mode_ignores_legacy_credentials(recovery_state, monkeypatch):
    from secret_store import get_secret, secret_is_configured
    monkeypatch.setenv("CREDENTIAL_STORAGE", "db")
    monkeypatch.setenv("BOT_TOKEN", "old-env-token")
    assert get_secret("BOT_TOKEN") == ""
    assert not secret_is_configured("BOT_TOKEN")


def test_config_import_does_not_decrypt_before_recovery(recovery_state, monkeypatch):
    store_existing(monkeypatch)
    env = os.environ.copy()
    # A subprocess uses runtime_env's configured path rather than monkeypatched DB_PATH.
    target = Path(env["DEAL_HUNTER_DATA_DIR"]) / "bot_data.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_manager.DB_PATH) as source, sqlite3.connect(target) as dest:
        source.backup(dest)
    result = subprocess.run([sys.executable, "-c", "import config; print('import-ready')"],
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "import-ready" in result.stdout


def test_reset_requires_confirmation_and_preserves_data(recovery_state, monkeypatch, tmp_path):
    from credential_recovery import reset_saved_data
    store_existing(monkeypatch)
    before = db_manager.get_setting("API_ID")
    with pytest.raises(SecretConfigurationError, match="authorize"):
        reset_saved_data(confirmation="yes", recovery_root=tmp_path / "recovery")
    assert db_manager.get_setting("API_ID") == before


def test_reset_archives_originals_then_starts_paused(recovery_state, monkeypatch, tmp_path):
    import io
    import zipfile
    from cryptography.fernet import Fernet
    from credential_recovery import reset_saved_data, key_status
    store_existing(monkeypatch)
    original = db_manager.get_setting("API_ID")
    db_manager.add_channel("@old_channel", "Old")
    session_dir = runtime_env.sessions_dir()
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "extrape.session").write_bytes(b"dummy-session")
    archive = reset_saved_data(confirmation="RESET SAVED BOT DATA", recovery_root=tmp_path / "recovery")
    assert db_manager.get_setting("API_ID", "") == ""
    assert db_manager.get_all_channels() == []
    assert db_manager.get_setting("bot_status") == "OFF"
    assert key_status()["state"] == "ready"
    assert not (session_dir / "extrape.session").exists()
    plain = Fernet((archive / "recovery.key").read_bytes()).decrypt((archive / "recovery.zip.enc").read_bytes())
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        old_db = tmp_path / "old.db"
        old_db.write_bytes(z.read("bot_data.db"))
        assert z.read("sessions/extrape.session") == b"dummy-session"
    with sqlite3.connect(old_db) as conn:
        assert conn.execute("select value from settings where key='API_ID'").fetchone()[0] == original


def test_reset_interruption_leaves_fail_closed_marker(recovery_state, monkeypatch, tmp_path):
    import credential_recovery as recovery
    store_existing(monkeypatch)
    write = recovery.write_private_file
    def fail_key_write(path, content, **kw):
        if Path(path) == recovery_state:
            raise OSError("simulated disk failure")
        return write(path, content, **kw)
    monkeypatch.setattr(recovery, "write_private_file", fail_key_write)
    with pytest.raises(OSError):
        recovery.reset_saved_data(confirmation="RESET SAVED BOT DATA", recovery_root=tmp_path / "recovery")
    assert recovery.key_status()["state"] == "reset_interrupted"
    monkeypatch.setattr(recovery, "write_private_file", write)
    recovery.reset_saved_data(confirmation="RESET SAVED BOT DATA", recovery_root=tmp_path / "recovery")
    assert recovery.key_status()["state"] == "ready"


def test_reset_refuses_active_worker(recovery_state, tmp_path):
    from credential_recovery import reset_saved_data
    from runtime_lock import WorkerLock, WorkerAlreadyRunningError
    with WorkerLock():
        with pytest.raises(WorkerAlreadyRunningError):
            reset_saved_data(confirmation="RESET SAVED BOT DATA", recovery_root=tmp_path / "recovery")


def test_settings_show_recovery_without_secret_values(recovery_state, monkeypatch):
    from dashboard.app import app
    store_existing(monkeypatch)
    app.config.update(TESTING=True)
    client = app.test_client()
    from credential_validation import get_user_auth_version
    with client.session_transaction() as sess:
        sess.update(logged_in=True, username="admin", auth_version=get_user_auth_version("admin"))
    response = client.get('/settings')
    assert response.status_code == 200
    assert b'Credential recovery required' in response.data
    assert b'dummy-token' not in response.data
