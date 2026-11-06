"""Tests for encrypted Telethon StringSession cloud sync."""

import pytest
from unittest.mock import MagicMock
from userbot.extrape_agent import load_string_session, save_string_session


def test_save_and_load_encrypted_string_session(monkeypatch):
    storage = {}
    monkeypatch.setattr("database.db_manager.get_setting", lambda k, d=None: storage.get(k, d))
    monkeypatch.setattr("database.db_manager.update_setting", lambda k, v: storage.update({k: v}))
    monkeypatch.setattr("secret_store.encrypt_credential", lambda v: f"enc_{v}")
    monkeypatch.setattr("secret_store.decrypt_credential", lambda v: v.replace("enc_", ""))

    save_string_session("session_token_xyz")
    assert storage["telethon_string_session"] == "enc_session_token_xyz"
    assert load_string_session() == "session_token_xyz"


def test_load_string_session_missing_returns_none(monkeypatch):
    monkeypatch.setattr("database.db_manager.get_setting", lambda k, d=None: None)
    assert load_string_session() is None


def test_load_string_session_decryption_error_returns_none_gracefully(monkeypatch):
    monkeypatch.setattr("database.db_manager.get_setting", lambda k, d=None: "corrupted_token")
    def fail_decrypt(v):
        raise ValueError("Invalid decryption token or key mismatch")
    monkeypatch.setattr("secret_store.decrypt_credential", fail_decrypt)
    assert load_string_session() is None

