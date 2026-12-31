# core/auth/auth.py
"""
Authentication module for multi-user support with enhanced security.

The user database (``auth_config.yaml``) is loaded once per server process
and shared by all browser sessions (``st.cache_resource``).  Every write goes
through a lock and an atomic file replace, so concurrent sessions can no
longer overwrite each other's registrations or lockout counters with stale
copies.
"""
import streamlit as st
import yaml
from yaml.loader import SafeLoader
import streamlit_authenticator as stauth
from streamlit_authenticator.utilities import LoginError
from pathlib import Path
import bcrypt
import os
import secrets
import tempfile
import threading
from datetime import datetime, timedelta
from typing import Optional
from core.auth.security import AuditLogger, SessionTimeoutManager, set_secure_file_permissions

# Former hard-coded development default - treated as "no key configured"
_INSECURE_DEFAULT_COOKIE_KEY = "rebrickable_storage_secret_key_12345"

# Placeholder values shipped in the example/docs files. Accepting one would
# let anybody who read the docs forge a login cookie for any user, so they
# are rejected wherever they appear.
_PLACEHOLDER_COOKIE_KEYS = {
    _INSECURE_DEFAULT_COOKIE_KEY,
    "your-secure-random-key-here",
    "replace-with-a-generated-key",
    "change-me",
    "changeme",
    "secret",
}

_COOKIE_KEY_HINT = (
    'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
)


def validate_cookie_secret_key(key: str, production: bool) -> str:
    """Return ``key`` if it is safe to sign login cookies with, else raise.

    Known placeholders are always rejected; in production the key must also
    be at least 32 characters.
    """
    if key.strip().lower() in _PLACEHOLDER_COOKIE_KEYS:
        raise ValueError(
            "COOKIE_SECRET_KEY is still set to a placeholder value from the "
            f"example configuration. {_COOKIE_KEY_HINT}"
        )
    if production and len(key) < 32:
        raise ValueError(
            "COOKIE_SECRET_KEY must be at least 32 characters in production. "
            + _COOKIE_KEY_HINT
        )
    return key


def env_flag(name: str, default: bool) -> bool:
    """Boolean environment variable: true/1/yes/on vs false/0/no/off."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("true", "1", "yes", "on")


def registration_allowed() -> bool:
    """Whether new accounts may register (``ALLOW_REGISTRATION``, default on).

    Turn it off once the intended users exist, especially on an instance
    reachable from the internet: there is no captcha or e-mail verification.
    """
    return env_flag("ALLOW_REGISTRATION", True)

MAX_LOGIN_ATTEMPTS = int(os.getenv("MAX_LOGIN_ATTEMPTS", "5"))
LOCKOUT_MINUTES = int(os.getenv("LOGIN_LOCKOUT_MINUTES", "15"))


class _SharedAuthConfig:
    """Process-wide holder of the parsed auth config plus a write lock."""

    def __init__(self, config_path: Path):
        self.path = config_path
        self.lock = threading.RLock()
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.load(f, Loader=SafeLoader) or {}
        self.config.setdefault("credentials", {}).setdefault("usernames", {})
        if self.config["credentials"]["usernames"] is None:
            self.config["credentials"]["usernames"] = {}
        self.config.setdefault("cookie", {})

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".auth_config.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    yaml.dump(self.config, f)
                set_secure_file_permissions(Path(tmp))
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise


@st.cache_resource(show_spinner=False)
def _get_shared_config(config_path_str: str) -> _SharedAuthConfig:
    return _SharedAuthConfig(Path(config_path_str))


class AuthManager:
    # Bcrypt rounds for password hashing (higher = more secure but slower)
    BCRYPT_ROUNDS = 12
    
    def __init__(self, config_path: Path, audit_log_dir: Optional[Path] = None):
        self.config_path = config_path
        
        # Initialize audit logger
        if audit_log_dir:
            self.audit_logger = AuditLogger(audit_log_dir)
        else:
            self.audit_logger = None
        
        # Initialize session timeout manager (90 minutes)
        timeout_minutes = int(os.getenv('SESSION_TIMEOUT_MINUTES', '90'))
        self.session_timeout = SessionTimeoutManager(timeout_minutes)
        
        # Initialize config if it doesn't exist
        if not self.config_path.exists():
            self._create_default_config()
        
        # Set secure file permissions on config
        set_secure_file_permissions(self.config_path)
        
        # Shared (process-wide) config with environment variable overrides
        self._shared = _get_shared_config(str(self.config_path))
        self.config = self._shared.config

        cookie_key = os.getenv('COOKIE_SECRET_KEY')
        if cookie_key:
            cookie_key = validate_cookie_secret_key(
                cookie_key, production=os.getenv('APP_ENV') == 'production'
            )
        else:
            # In production, this should fail. For development, use config value
            if os.getenv('APP_ENV') == 'production':
                raise ValueError("COOKIE_SECRET_KEY environment variable is required in production")
            cookie_key = self._ensure_config_cookie_key()
        
        cookie_name = os.getenv('COOKIE_NAME', self.config['cookie'].get('name', 'rebrickable_storage_cookie'))
        cookie_expiry = int(os.getenv('COOKIE_EXPIRY_DAYS', str(self.config['cookie'].get('expiry_days', 30))))
        self._cookie_name = cookie_name
        self._cookie_key = cookie_key
        self._cookie_expiry_days = cookie_expiry
        
        # One authenticator per browser session, sharing the credentials dict
        self.authenticator = stauth.Authenticate(
            self.config['credentials'],
            cookie_name,
            cookie_key,
            cookie_expiry
        )

    def _ensure_config_cookie_key(self) -> str:
        """
        Return the cookie signing key stored in the config, generating a
        random one when it is missing or still the old public default.
        A known key would let anybody forge login cookies.
        """
        with self._shared.lock:
            key = self.config['cookie'].get('key')
            if not key or key == _INSECURE_DEFAULT_COOKIE_KEY or len(str(key)) < 16:
                key = secrets.token_urlsafe(32)
                self.config['cookie']['key'] = key
                self._save_config()
            return key

    def _create_default_config(self):
        """
        Create a default configuration file with demo user.
        
        Creates auth_config.yaml with a demo user account and secure settings.
        Uses environment variables for sensitive configuration.
        """
        hashed_password = bcrypt.hashpw(
            'demo123'.encode('utf-8'),
            bcrypt.gensalt(rounds=self.BCRYPT_ROUNDS)
        ).decode('utf-8')

        # Never copy the environment cookie key into the config file: it
        # would end up in every backup of the data volume. An empty value
        # makes development installs generate (and store) their own random
        # key on first start; production requires the environment variable.
        cookie_key = "" if os.getenv('COOKIE_SECRET_KEY') else secrets.token_urlsafe(32)
        
        default_config = {
            'credentials': {
                'usernames': {
                    'demo': {
                        'email': 'demo@example.com',
                        'name': 'Demo User',
                        'password': hashed_password,
                        'failed_login_attempts': 0,
                        'locked_until': None
                    }
                }
            },
            'cookie': {
                'name': os.getenv('COOKIE_NAME', 'rebrickable_storage_cookie'),
                'key': cookie_key,
                'expiry_days': int(os.getenv('COOKIE_EXPIRY_DAYS', '30'))
            },
            'preauthorized': {
                'emails': []
            }
        }

        # Public demo account is opt-in (CREATE_DEMO_USER=true): a known
        # password must never appear on a fresh install by default.
        if not env_flag('CREATE_DEMO_USER', False):
            default_config['credentials']['usernames'] = {}

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, 'w', encoding='utf-8') as file:
            yaml.dump(default_config, file)
        
        # Set secure permissions
        set_secure_file_permissions(self.config_path)

    # ------------------------------------------------------------------
    # Session revocation
    # ------------------------------------------------------------------
    def user_exists(self, username: str) -> bool:
        return username in self.config['credentials']['usernames']

    def revoke_other_sessions(self, username: str) -> None:
        """Invalidate login cookies issued before now for ``username``.

        streamlit-authenticator cookies are stateless JWTs (username +
        expiry), so revocation is a per-user "valid after" timestamp: a
        cookie whose issue time (expiry minus the cookie lifetime) predates
        it is rejected on the next page load. The current browser gets a
        fresh cookie so changing your own password does not log you out.
        """
        with self._shared.lock:
            user = self.config['credentials']['usernames'].get(username)
            if user is None:
                return
            user['sessions_valid_after'] = datetime.now().isoformat()
            self._save_config()
            valid_after = user['sessions_valid_after']
        st.session_state['_sessions_valid_after_seen'] = valid_after
        try:
            self.authenticator.cookie_controller.set_cookie()
        except Exception:
            pass

    def session_revoked(self, username: str, cookie_token: str = None) -> bool:
        """True when the presented login cookie predates a revocation."""
        user = self.config['credentials']['usernames'].get(username)
        if user is None:
            return True
        valid_after = user.get('sessions_valid_after')
        if not valid_after:
            return False
        if st.session_state.get('_sessions_valid_after_seen') == valid_after:
            return False  # this browser just refreshed its cookie
        if cookie_token is None:
            try:
                cookie_token = st.context.cookies.get(self._cookie_name)
            except Exception:
                cookie_token = None
        if not cookie_token:
            return False  # fresh form login, no cookie presented
        try:
            import jwt
            payload = jwt.decode(cookie_token, self._cookie_key,
                                 algorithms=['HS256'])
            issued = float(payload['exp_date']) - self._cookie_expiry_days * 86400
            return issued < datetime.fromisoformat(str(valid_after)).timestamp()
        except Exception:
            return True

    # Re-authentication (current-password prompts) throttling: guesses in
    # one browser session are capped, like login attempts.
    MAX_REAUTH_FAILURES = 5

    def _reauth_blocked(self) -> bool:
        return st.session_state.get('_reauth_failures', 0) >= self.MAX_REAUTH_FAILURES

    def _record_reauth_failure(self) -> None:
        st.session_state['_reauth_failures'] = \
            st.session_state.get('_reauth_failures', 0) + 1

    def check_session_timeout(self, username: str) -> bool:
        """
        Check if session has timed out.
        
        Args:
            username: Current username
            
        Returns:
            True if session is valid, False if timed out
        """
        return self.session_timeout.check_timeout(username, self.audit_logger)
    
    # ------------------------------------------------------------------
    # Login with lockout
    # ------------------------------------------------------------------
    def _refresh_lockouts(self) -> None:
        """
        Start the lockout timer for users that reached the failed-attempt
        limit and release users whose lockout expired.
        streamlit-authenticator itself refuses logins once
        ``failed_login_attempts >= MAX_LOGIN_ATTEMPTS`` but never resets it.
        """
        changed = False
        now = datetime.now()
        with self._shared.lock:
            for uname, user in self.config['credentials']['usernames'].items():
                attempts = int(user.get('failed_login_attempts', 0) or 0)
                locked_until = user.get('locked_until')
                if locked_until:
                    try:
                        if now >= datetime.fromisoformat(str(locked_until)):
                            user['failed_login_attempts'] = 0
                            user['locked_until'] = None
                            changed = True
                    except ValueError:
                        user['locked_until'] = None
                        changed = True
                elif attempts >= MAX_LOGIN_ATTEMPTS:
                    user['locked_until'] = (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                    changed = True
                    if self.audit_logger:
                        self.audit_logger.log_security_event(
                            "ACCOUNT_LOCKED", uname,
                            f"Too many failed login attempts ({attempts})"
                        )
            if changed:
                self._save_config()

    def render_login_form(self) -> None:
        """
        Render the login form with brute-force protection.

        Failed attempts are counted per user in the shared config, the account
        is locked for LOCKOUT_MINUTES after MAX_LOGIN_ATTEMPTS failures.
        """
        self._refresh_lockouts()
        failed_before = self._total_failed_attempts()
        try:
            self.authenticator.login(location="main", max_login_attempts=MAX_LOGIN_ATTEMPTS)
        except LoginError as e:
            if "attempts" in str(e).lower():
                st.error(
                    f"🔒 Too many failed login attempts – this account is locked for up to "
                    f"{LOCKOUT_MINUTES} minutes. Please try again later."
                )
            else:
                st.error(f"❌ {e}")
            return

        status = st.session_state.get("authentication_status")
        username = st.session_state.get("username")
        if status is True and username:
            self._record_login_success(username)
            self.session_timeout.update_activity()
        elif status is False:
            if self._total_failed_attempts() > failed_before:
                # A new failed attempt: persist stauth's in-memory counters
                with self._shared.lock:
                    self._save_config()
                self._refresh_lockouts()
                if self.audit_logger:
                    self.audit_logger.log_login_attempt("unknown", False)
            st.error("❌ Incorrect username or password.")

    def _total_failed_attempts(self) -> int:
        return sum(
            int(u.get('failed_login_attempts', 0) or 0)
            for u in self.config['credentials']['usernames'].values()
        )

    def _record_login_success(self, username: str) -> None:
        if st.session_state.get("_login_recorded_for") == username:
            return
        st.session_state["_login_recorded_for"] = username
        with self._shared.lock:
            user = self.config['credentials']['usernames'].get(username)
            if user is not None:
                user['failed_login_attempts'] = 0
                user['locked_until'] = None
                self._save_config()
        if self.audit_logger:
            self.audit_logger.log_login_attempt(username, True)
    
    def _save_config(self):
        """
        Save configuration to file (atomic, secure permissions, locked).
        """
        self._shared.save()

    def register_user(self):
        """
        Handle user registration with validation and audit logging.
        
        Creates a new user account with rate limiting fields initialized.
        Displays success/error messages in the UI.
        """
        if not registration_allowed():
            st.info(
                "Registration is closed on this instance. "
                "Ask the person who runs it to create your account."
            )
            return
        try:
            email, username, name = self.authenticator.register_user(
                merge_username_email=True,
                password_hint=False,
                captcha=False,
                clear_on_submit=True
            )
            if email:
                st.toast("✅ Account created – you can log in now.", icon="🎉")
                st.success(f"✅ Account created. Open the **🔐 Login** tab and log in with **{email}**.")
                
                # Initialize rate limiting fields for new user and save
                with self._shared.lock:
                    if username in self.config['credentials']['usernames']:
                        self.config['credentials']['usernames'][username]['failed_login_attempts'] = 0
                        self.config['credentials']['usernames'][username]['locked_until'] = None
                    self._save_config()
                
                # Log registration
                if self.audit_logger:
                    self.audit_logger.log_registration(username, email)

        except Exception as e:
            st.error(f"Registration failed: {e}")

    # ------------------------------------------------------------------
    # Account changes (My Account page)
    # ------------------------------------------------------------------
    PASSWORD_RULES = ("8–20 characters with at least one lower-case and one upper-case letter, "
                      "one digit and one special character (e.g. !@#$%).")

    def change_password_form(self, username: str) -> bool:
        """
        Change-password form (current password, new password twice).
        The new password follows the same rules as at registration.

        Returns:
            True when the password was changed.
        """
        from streamlit_authenticator.utilities import CredentialsError
        if self._reauth_blocked():
            st.error("🔒 Too many incorrect current-password attempts in this "
                     "session. Log out and back in to try again.")
            return False
        try:
            changed = self.authenticator.reset_password(
                username, location="main", clear_on_submit=True, key="change_password_form",
                fields={
                    "Form name": "🔑 Change password",
                    "Current password": "Current password",
                    "New password": "New password",
                    "Repeat password": "Repeat new password",
                    "Reset": "Change password",
                },
            )
        except CredentialsError:
            self._record_reauth_failure()
            st.error("❌ The current password is incorrect.")
            if self.audit_logger:
                self.audit_logger.log_security_event("PASSWORD_CHANGE_FAILED", username, "wrong current password")
            return False
        except Exception as e:
            msg = str(e)
            if "criteria" in msg.lower():
                msg = f"The new password does not meet the rules: {self.PASSWORD_RULES}"
            st.error(f"❌ {msg}")
            return False
        if changed:
            with self._shared.lock:
                self._save_config()
            self.revoke_other_sessions(username)
            if self.audit_logger:
                self.audit_logger.log_security_event("PASSWORD_CHANGED", username, "")
            return True
        return False

    def change_login_email(self, username: str, new_email: str, password: str, user_data_root: Path):
        """
        Change the e-mail address of an account.

        Accounts registered with the e-mail as username (the default) log in
        with it, so the username changes too: the credentials entry is renamed
        and the user's data folder is moved. Everything is rolled back when a
        step fails.

        Returns:
            (new_username, None) on success, (None, error message) otherwise.
        """
        from streamlit_authenticator.utilities import Validator

        new_email = (new_email or "").strip().lower()
        if self._reauth_blocked():
            return None, ("Too many incorrect password attempts in this "
                          "session. Log out and back in to try again.")
        if username == "demo":
            return None, "The shared demo account cannot be changed."
        if not Validator().validate_email(new_email):
            return None, "Please enter a valid e-mail address."

        with self._shared.lock:
            users = self.config["credentials"]["usernames"]
            user = users.get(username)
            if user is None:
                return None, "Account not found."
            try:
                ok = bcrypt.checkpw(password.encode("utf-8"), str(user.get("password", "")).encode("utf-8"))
            except ValueError:
                ok = False
            if not ok:
                self._record_reauth_failure()
                if self.audit_logger:
                    self.audit_logger.log_security_event("EMAIL_CHANGE_FAILED", username, "wrong password")
                return None, "The password is incorrect."

            old_email = user.get("email")
            renames_login = "@" in username
            new_username = new_email if renames_login else username
            if new_email == str(old_email or "").lower() and new_username == username:
                return None, "This is already your e-mail address."
            if renames_login and new_username in users:
                return None, "This e-mail address is already used by another account."

            src, dst = user_data_root / username, user_data_root / new_username
            moved = False
            if renames_login:
                if dst.exists():
                    return None, "A data folder for this e-mail address already exists – please contact the administrator."
                if src.exists():
                    try:
                        os.rename(src, dst)
                        moved = True
                    except OSError as e:
                        return None, f"Could not move your data folder: {e}"
            try:
                user["email"] = new_email
                if renames_login:
                    users[new_username] = users.pop(username)
                self._save_config()
            except Exception as e:
                # Roll back in memory and on disk
                if renames_login and new_username in users:
                    users[username] = users.pop(new_username)
                user["email"] = old_email
                if moved:
                    try:
                        os.rename(dst, src)
                    except OSError:
                        pass
                return None, f"Could not save the change: {e}"

        self.revoke_other_sessions(new_username)
        if self.audit_logger:
            self.audit_logger.log_security_event(
                "EMAIL_CHANGED", username, f"new e-mail {new_email}" + (f", username -> {new_username}" if renames_login else "")
            )
        return new_username, None

    def logout(self, skip_audit_log: bool = False):
        """
        Render the logout button and handle the click (with audit logging).
        
        Args:
            skip_audit_log: If True, skip audit logging
        """
        username = st.session_state.get("username")
        was_authenticated = st.session_state.get("authentication_status") is True
        
        self.authenticator.logout(button_name="🚪 Logout", location="main", key="logout_button")
        
        is_authenticated = st.session_state.get("authentication_status") is True
        if was_authenticated and not is_authenticated:
            st.session_state.pop("last_activity", None)
            st.session_state.pop("_login_recorded_for", None)
            if username and self.audit_logger and not skip_audit_log:
                self.audit_logger.log_logout(username)

    def force_logout(self) -> None:
        """Log out without rendering anything (used for session timeouts)."""
        if st.session_state.get("authentication_status"):
            self.authenticator.logout(location="unrendered")
        for key in ("last_activity", "session_timeout_logged", "_login_recorded_for"):
            st.session_state.pop(key, None)
