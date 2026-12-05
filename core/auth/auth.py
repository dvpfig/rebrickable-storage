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
        if not cookie_key:
            # In production, this should fail. For development, use config value
            if os.getenv('APP_ENV') == 'production':
                raise ValueError("COOKIE_SECRET_KEY environment variable is required in production")
            cookie_key = self._ensure_config_cookie_key()
        
        cookie_name = os.getenv('COOKIE_NAME', self.config['cookie'].get('name', 'rebrickable_storage_cookie'))
        cookie_expiry = int(os.getenv('COOKIE_EXPIRY_DAYS', str(self.config['cookie'].get('expiry_days', 30))))
        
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

        # Use environment variable for cookie key, otherwise a random per-install key
        cookie_key = os.getenv('COOKIE_SECRET_KEY') or secrets.token_urlsafe(32)
        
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

        # Optional demo account (set CREATE_DEMO_USER=false to disable)
        if os.getenv('CREATE_DEMO_USER', 'true').lower() in ('false', '0', 'no'):
            default_config['credentials']['usernames'] = {}

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, 'w', encoding='utf-8') as file:
            yaml.dump(default_config, file)
        
        # Set secure permissions
        set_secure_file_permissions(self.config_path)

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
