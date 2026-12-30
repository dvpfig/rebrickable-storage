import streamlit as st
from dotenv import load_dotenv

# ---------------------------------------------------------------------
# --- Local Libraries
# ---------------------------------------------------------------------
from ui.theme import apply_custom_styles, install_theme_sync
from ui.feedback import show_flashes, flash
from core.infrastructure.session import ensure_session_state_keys, bind_session_to_user
from core.infrastructure.paths import init_paths
from core.auth.auth import AuthManager
from core.version import APP_VERSION

# Load environment variables from .env file
load_dotenv()

# ---------------------------------------------------------------------
# --- Page setup
# ---------------------------------------------------------------------
st.set_page_config(
    page_title="Rebrickable Storage",
    layout="wide",
    page_icon="🧩",
    initial_sidebar_state="collapsed"
)

# ---------------------------------------------------------------------
# --- Multi-page navigation
# ---------------------------------------------------------------------
# st.navigation must run BEFORE the authenticator: streamlit-authenticator
# renders a cookie component and sleeps during login(), and a rerun triggered
# by that component before the page is resolved sent every deep link / page
# refresh (e.g. /Find_Wanted_Parts) back to the Welcome page.
# (file, title, icon, url path); the first page is the default, served at "/"
PAGE_DEFS = [
    ("app_pages/1_Welcome.py", "Welcome", "🧩", "Welcome"),
    ("app_pages/2_Help_How_To.py", "Help", "📖", "Help_How_To"),
    ("app_pages/3_My_Account.py", "My Account", "👤", "My_Account"),
    ("app_pages/4_My_Parts_and_Sets.py", "My Parts & Sets", "🧱", "My_Parts_and_Sets"),
    ("app_pages/5_Find_Wanted_Parts.py", "Find Wanted Parts", "🔍", "Find_Wanted_Parts"),
]
PAGES = [
    st.Page(file, title=title, icon=icon, url_path=url, default=(i == 0))
    for i, (file, title, icon, url) in enumerate(PAGE_DEFS)
]
# URL path segments of the pages as the browser sees them ("" = default page)
PAGE_SLUGS = [""] + [url for _, _, _, url in PAGE_DEFS[1:]]


# Old bookmarks of the pages merged in v0.11 (My Parts / My Sets)
def _to_parts_and_sets():
    st.switch_page("app_pages/4_My_Parts_and_Sets.py")


def _to_sets_section():
    st.switch_page("app_pages/4_My_Parts_and_Sets.py")


REDIRECTS = [
    st.Page(_to_parts_and_sets, title="My Parts", url_path="My_Collection_Parts", visibility="hidden"),
    st.Page(_to_sets_section, title="My Sets", url_path="My_Collection_Sets", visibility="hidden"),
]
pg = st.navigation(PAGES + REDIRECTS, position="top")

# Apply custom styles (works with both light and dark Streamlit themes)
apply_custom_styles()

# ---------------------------------------------------------------------
# --- Path Resolution & Global Setup (before authentication)
# ---------------------------------------------------------------------
paths = init_paths()

# ---------------------------------------------------------------------
# --- Authentication (silent cookie login, the form lives on Welcome)
# ---------------------------------------------------------------------
auth_config_path = paths.user_data_dir / "auth_config.yaml"
audit_log_dir = paths.user_data_dir / "_audit_logs"

if "auth_manager" not in st.session_state:
    st.session_state.auth_manager = AuthManager(auth_config_path, audit_log_dir)

auth_manager = st.session_state.auth_manager

auth_manager.authenticator.login(
    location="unrendered",
    max_login_attempts=0   # suppress login form → cookie-only check
)

auth_status = st.session_state.get("authentication_status", None)
username = st.session_state.get("username", None) if auth_status else None

# A cookie for a renamed/removed account, or one issued before a password
# or e-mail change revoked it, must not keep a session alive (the old
# username also crashed page loads after an e-mail change).
if auth_status is True and username and (
        not auth_manager.user_exists(username)
        or auth_manager.session_revoked(username)):
    auth_manager.force_logout()
    auth_status = None
    username = None
    flash("🔐 Your session was signed out because the account changed. "
          "Please log in again.", "warning")

# Never keep one user's data in the session of another (logout / re-login)
bind_session_to_user(username)
ensure_session_state_keys()

# Inactivity timeout
if auth_status is True and username:
    if not auth_manager.check_session_timeout(username):
        auth_manager.force_logout()
        flash("⏱️ Your session expired due to inactivity. Please log in again.", "warning")
        st.rerun()

# Remember the login in the browser (cookie) after a form login on Welcome
if auth_status is True and st.session_state.pop("_pending_auth_cookie", False):
    auth_manager.authenticator.cookie_controller.set_cookie()

# Messages queued before a rerun (st.toast)
show_flashes()

# ---------------------------------------------------------------------
# --- Sidebar (common part)
# ---------------------------------------------------------------------
if auth_status is True:
    # Load sets data into session state on first access
    if not st.session_state.get("sets_data_loaded", False):
        from core.data.sets import SetsManager
        sets_manager = SetsManager(paths.user_data_dir / username, paths.cache_set_inventories)
        sets_manager.load_into_session_state(st.session_state)

    with st.sidebar:
        display_name = st.session_state.get("name") or username
        st.write(f"👤 Logged in as **{display_name}**")
        auth_manager.logout()
else:
    with st.sidebar:
        st.info("🔐 Log in on the **Welcome** page to access all features.")

with st.sidebar:
    st.markdown("---")
    st.caption("🎨 **Theme:** ⋮ menu (top right) → *System*, *Light* or *Dark* – applies to all pages.")
    install_theme_sync(PAGE_SLUGS)

pg.run()

st.divider()
st.caption(
    "Powered by [BrickArchitect Lego Parts Guide](https://brickarchitect.com/parts/) & "
    "[Rebrickable Lego Collection Lists](https://rebrickable.com/) • Made with ❤️ and Streamlit • "
    f"v{APP_VERSION}"
)
