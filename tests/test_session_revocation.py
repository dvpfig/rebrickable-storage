"""Password/e-mail changes revoke previously issued login cookies."""
from datetime import datetime, timedelta

import jwt
import pytest

from core.auth.auth import AuthManager

KEY = "test-cookie-key-at-least-32-characters-long"


@pytest.fixture()
def manager(tmp_path, monkeypatch):
    monkeypatch.setenv("COOKIE_SECRET_KEY", KEY)
    monkeypatch.delenv("APP_ENV", raising=False)
    mgr = AuthManager(tmp_path / "auth_config.yaml")
    mgr.config["credentials"]["usernames"]["alice@example.com"] = {
        "email": "alice@example.com", "name": "Alice", "password": "x",
        "failed_login_attempts": 0, "locked_until": None,
    }
    return mgr


def _cookie(username, issued_days_ago, expiry_days=30):
    exp = (datetime.now() + timedelta(days=expiry_days - issued_days_ago)).timestamp()
    return jwt.encode({"username": username, "exp_date": exp}, KEY,
                      algorithm="HS256")


def test_no_revocation_recorded_means_valid(manager):
    assert not manager.session_revoked(
        "alice@example.com", _cookie("alice@example.com", 10))


def test_old_cookie_revoked_new_cookie_valid(manager):
    manager.config["credentials"]["usernames"]["alice@example.com"][
        "sessions_valid_after"] = datetime.now().isoformat()
    assert manager.session_revoked(
        "alice@example.com", _cookie("alice@example.com", 10))
    assert not manager.session_revoked(
        "alice@example.com", _cookie("alice@example.com", -0.01))


def test_unknown_user_and_bad_token_revoked(manager):
    assert manager.session_revoked("ghost@example.com", _cookie("ghost@example.com", 0))
    manager.config["credentials"]["usernames"]["alice@example.com"][
        "sessions_valid_after"] = datetime.now().isoformat()
    assert manager.session_revoked("alice@example.com", "not-a-jwt")


def test_fresh_form_login_without_cookie_not_revoked(manager):
    manager.config["credentials"]["usernames"]["alice@example.com"][
        "sessions_valid_after"] = datetime.now().isoformat()
    assert not manager.session_revoked("alice@example.com", "")


def test_user_exists(manager):
    assert manager.user_exists("alice@example.com")
    assert not manager.user_exists("old@example.com")
