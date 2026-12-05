# ui/api_key.py
"""Shared Rebrickable API key widget (used by My Parts, My Sets, Find Wanted Parts)."""
from pathlib import Path
from typing import Optional

import streamlit as st

from core.auth.api_keys import load_api_key, save_api_key, delete_api_key
from core.external.rebrickable_api import RebrickableAPI
from ui.feedback import flash


def _save_key_form(user_data_dir: Path, key_prefix: str, label: str) -> None:
    with st.form(f"{key_prefix}_api_key_form", clear_on_submit=True, border=False):
        new_key = st.text_input(
            label,
            type="password",
            help="The key is validated with one request to Rebrickable before it is saved.",
        )
        submitted = st.form_submit_button("💾 Save API key", type="primary")
    if submitted:
        new_key = (new_key or "").strip()
        if not new_key:
            st.warning("⚠️ Please enter an API key")
            return
        with st.spinner("Validating API key..."):
            valid = RebrickableAPI(new_key).validate_key()
        if valid:
            save_api_key(user_data_dir, new_key)
            flash("API key validated and saved.")
            st.rerun()
        else:
            st.error("❌ Invalid API key (or Rebrickable not reachable). Please check it and try again.")


def render_api_key_manager(user_data_dir: Path, key_prefix: str) -> Optional[str]:
    """
    Render the API key status with save / replace / remove actions.

    Returns:
        The stored API key or None.
    """
    current = load_api_key(user_data_dir)
    st.markdown(
        "A free Rebrickable API key is needed to retrieve set inventories and missing part images. "
        "Get one at [rebrickable.com/api](https://rebrickable.com/api/)."
    )
    if current:
        st.success(f"✅ API key configured (…{current[-4:]})")
        with st.popover("🔄 Replace or remove key"):
            _save_key_form(user_data_dir, f"{key_prefix}_replace", "New API key")
            if st.button("🗑️ Remove stored key", key=f"{key_prefix}_remove_api_key"):
                delete_api_key(user_data_dir)
                flash("API key removed.", "info")
                st.rerun()
    else:
        st.info("ℹ️ No API key configured yet.")
        _save_key_form(user_data_dir, key_prefix, "Rebrickable API key")
    return current
