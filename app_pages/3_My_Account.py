"""
My Account – personal settings and the shared reference data.

Account (password / e-mail), Rebrickable API key, colors database, custom
part images, BrickArchitect sync and custom RB→BA mapping rules.
"""
import streamlit as st

from core.infrastructure.paths import show_missing_mapping_error
from ui.sections import account
from ui.sections.context import get_user_context, require_login

st.title("👤 My Account")
st.caption(
    "Your account and Rebrickable API key, your custom part images and the reference data shared by all "
    "users: colors, BrickArchitect labels / images and the BrickArchitect ↔ Rebrickable part mapping."
)
require_login()
ctx = get_user_context()

st.markdown("### 👤 Account")
account.render_account_details(ctx)

st.markdown("---")
col_key, col_colors = st.columns(2, gap="large")
with col_key:
    st.markdown("### 🔑 Rebrickable API Key")
    account.render_api_key(ctx)
with col_colors:
    st.markdown("### 🎨 Rebrickable Colors Database")
    account.render_colors_db(ctx)

st.markdown("---")
st.markdown("### 🖼️ Custom Images")
with st.expander("🖼️ Manage your custom part images", expanded=False):
    account.render_custom_images(ctx)

st.markdown("---")
st.markdown("### 🔄 BrickArchitect Sync")
account.render_ba_sync(ctx)

st.markdown("---")
st.markdown("### 🧩 Custom RB->BA Mapping Rules")
if ctx.has_mapping:
    account.render_custom_mapping(ctx)
else:
    show_missing_mapping_error(stop=False)
