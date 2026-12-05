import streamlit as st
from ui.shared_content import render_about_info_content, render_app_features_content, render_new_user_content
from core.infrastructure.paths import init_paths

# ---------------------------------------------------------------------
# --- Page configuration
# ---------------------------------------------------------------------
st.title("🧩 Rebrickable Storage")
st.caption("Storage labels & parts finder for your LEGO® collection")

with st.sidebar:
    st.markdown("---")
    st.caption("💡 Change the theme (light/dark) in the ⋮ menu at the top-right corner.")

auth_status = st.session_state.get("authentication_status", None)
username = st.session_state.get("username", None)

# ---------------------------------------------------------------------
# --- Not logged in: Login + Registration
# ---------------------------------------------------------------------
if not auth_status:
    col1, col2 = st.columns(2, gap="large")

    with col1:
        render_about_info_content()
    with col2:
        render_new_user_content()

        auth_manager = st.session_state.get("auth_manager")
        if auth_manager:
            tab1, tab2 = st.tabs(["🔐 Login", "📝 Register"])
            with tab1:
                auth_manager.render_login_form()
                if st.session_state.get("authentication_status") is True:
                    # The re-login cookie is written by a component; a rerun in
                    # this run would drop it, so app.py writes it on the next run.
                    st.session_state["_pending_auth_cookie"] = True
                    st.rerun()
            with tab2:
                auth_manager.register_user()
        else:
            st.error("❌ Authentication manager not available.")

    st.markdown("---")
    with st.expander("✨ What can this app do?", expanded=False):
        render_app_features_content()
    st.stop()

# ---------------------------------------------------------------------
# --- Logged in: status dashboard + shortcuts
# ---------------------------------------------------------------------
paths = init_paths()
display_name = st.session_state.get("name") or username
st.markdown(f"#### 👋 Welcome back, **{display_name}**!")

if not paths.has_mapping:
    st.warning(
        "⚠️ **No BA vs RB mapping file found.** Labels, images and part matching need it. "
        "Go to **My Parts** → **🔄 Sync latest Parts from BrickArchitect** → **Get full list of BA parts**."
    )


def _collection_status():
    """Small, cheap summary of the user's data (no CSV parsing)."""
    parts_dir = paths.get_user_collection_parts_dir(username)
    parts_files = sorted(parts_dir.glob("*.csv"))
    sets = st.session_state.get("sets_metadata") or []
    sets_ready = sum(1 for s in sets if s.get("inventory_fetched"))
    progress_dir = paths.get_user_progress_dir(username)
    progress_files = list(progress_dir.glob("*.json"))
    return len(parts_files), len(sets), sets_ready, len(progress_files)


n_parts_files, n_sets, n_sets_ready, n_progress = _collection_status()
m1, m2, m3, m4 = st.columns(4)
m1.metric("🏷️ Parts lists", n_parts_files)
m2.metric("📦 Sets", n_sets)
m3.metric("🧩 Sets with inventory", n_sets_ready)
m4.metric("💾 Saved pickup lists", n_progress)

if n_parts_files == 0 and n_sets == 0:
    st.info(
        "👉 **First steps:** upload your parts lists (Rebrickable CSV export with *Location*) on **My Parts**, "
        "and/or your sets on **My Sets**. Then open **Find Wanted Parts** with the parts list of the MOC you want to build."
    )

st.markdown("### 🚀 What do you want to do?")
col1, col2, col3 = st.columns(3)

with col1:
    with st.container(border=True):
        st.markdown("#### 🏷️ My Parts")
        st.markdown(
            "- Upload parts collection CSVs\n"
            "- Download BrickArchitect labels & images\n"
            "- Generate printable labels by location"
        )
        st.page_link("app_pages/3_My_Collection_Parts.py", label="Open My Parts", icon="➡️")

with col2:
    with st.container(border=True):
        st.markdown("#### 📦 My Sets")
        st.markdown(
            "- Upload sets CSV or add sets manually\n"
            "- Retrieve set inventories (Rebrickable API)\n"
            "- Review your set collection"
        )
        st.page_link("app_pages/4_My_Collection_Sets.py", label="Open My Sets", icon="➡️")

with col3:
    with st.container(border=True):
        st.markdown("#### 🔍 Find Wanted Parts")
        st.markdown(
            "- Upload the parts list of a MOC / set\n"
            "- Get a pickup list by storage location\n"
            "- Mark parts as found, save progress, export PDF"
        )
        st.page_link("app_pages/5_Find_Wanted_Parts.py", label="Open Find Wanted Parts", icon="➡️")

st.markdown("---")
with st.expander("ℹ️ About this app", expanded=False):
    render_about_info_content()
    render_app_features_content()
