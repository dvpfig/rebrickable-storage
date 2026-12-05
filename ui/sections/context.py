"""Per-run context of the logged-in user, shared by the page sections."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import streamlit as st

from core.infrastructure.paths import Paths, init_paths


@dataclass
class UserContext:
    paths: Paths
    username: str
    user_data_dir: Path
    user_collection_dir: Path
    user_uploaded_images_dir: Path
    custom_mapping_path: Path
    has_mapping: bool
    _ba_mapping: Any = field(default=None, repr=False)

    @property
    def ba_mapping(self):
        """BA mapping (loaded on first use, cached by core.parts.mapping)."""
        if self._ba_mapping is None and self.has_mapping:
            from core.parts.mapping import load_ba_mapping
            self._ba_mapping = load_ba_mapping(self.paths.mapping_path, self.custom_mapping_path)
        return self._ba_mapping


def require_login() -> None:
    """Stop the page with a hint when nobody is logged in."""
    if not st.session_state.get("authentication_status"):
        st.warning("⚠️ Please login on the first page to access this feature.")
        st.page_link("app_pages/1_Welcome.py", label="Go to Login Page", icon="🔐")
        st.stop()


def get_user_context() -> UserContext:
    paths = init_paths()
    username = st.session_state.get("username")
    return UserContext(
        paths=paths,
        username=username,
        user_data_dir=paths.user_data_dir / username,
        user_collection_dir=paths.get_user_collection_parts_dir(username),
        user_uploaded_images_dir=paths.get_user_uploaded_images_dir(username),
        custom_mapping_path=paths.resources_dir / "custom_rb_ba_mapping.csv",
        has_mapping=paths.has_mapping,
    )
