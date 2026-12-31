"""Secure-defaults behaviour: admins, cookie key, demo/registration flags."""
import pytest

from core.auth.auth import env_flag, registration_allowed, validate_cookie_secret_key
from core.infrastructure.session import is_admin


# ---------------------------------------------------------------- is_admin

def test_empty_admin_users_means_nobody_is_admin(monkeypatch):
    monkeypatch.delenv("ADMIN_USERS", raising=False)
    assert is_admin("alice@example.com") is False
    monkeypatch.setenv("ADMIN_USERS", "  ")
    assert is_admin("alice@example.com") is False


def test_listed_admin_case_insensitive(monkeypatch):
    monkeypatch.setenv("ADMIN_USERS", "Alice@Example.com, bob@example.com")
    assert is_admin("alice@example.com") is True
    assert is_admin("BOB@example.com") is True
    assert is_admin("carol@example.com") is False


def test_demo_is_never_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_USERS", "demo, alice@example.com")
    assert is_admin("demo") is False
    assert is_admin("Demo") is False
    assert is_admin(None) is False
    assert is_admin("") is False


# ------------------------------------------------------- cookie secret key

@pytest.mark.parametrize("placeholder", [
    "your-secure-random-key-here",
    "change-me",
    "Change-Me",
    "replace-with-a-generated-key",
    "rebrickable_storage_secret_key_12345",
])
def test_placeholder_cookie_keys_rejected(placeholder):
    with pytest.raises(ValueError, match="placeholder"):
        validate_cookie_secret_key(placeholder, production=False)
    with pytest.raises(ValueError, match="placeholder"):
        validate_cookie_secret_key(placeholder, production=True)


def test_short_cookie_key_rejected_in_production_only():
    with pytest.raises(ValueError, match="32 characters"):
        validate_cookie_secret_key("short-but-not-a-placeholder", production=True)
    assert validate_cookie_secret_key("short-but-not-a-placeholder", production=False)


def test_strong_cookie_key_accepted():
    key = "x" * 43  # secrets.token_urlsafe(32) length
    assert validate_cookie_secret_key(key, production=True) == key


# ------------------------------------------------------------------- flags

def test_env_flag_defaults_and_values(monkeypatch):
    monkeypatch.delenv("CREATE_DEMO_USER", raising=False)
    assert env_flag("CREATE_DEMO_USER", False) is False
    for raw, expected in [("true", True), ("1", True), ("YES", True),
                          ("false", False), ("0", False), ("no", False), ("", False)]:
        monkeypatch.setenv("CREATE_DEMO_USER", raw)
        assert env_flag("CREATE_DEMO_USER", False) is expected


def test_registration_allowed_default_and_closed(monkeypatch):
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    assert registration_allowed() is True
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert registration_allowed() is False
