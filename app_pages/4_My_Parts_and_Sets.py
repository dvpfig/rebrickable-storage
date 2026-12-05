"""
My Parts & Sets – the user's collection.

Parts: parts lists (with storage locations), collection images, labels per
location. Sets: import / add sets, set inventories, sets table.
"""
import streamlit as st

from core.infrastructure.paths import show_missing_mapping_error
from ui.sections import parts, sets
from ui.sections.context import get_user_context, require_login

st.title("🧱 My Parts & Sets")
st.caption(
    "Your loose parts (Rebrickable parts lists with storage locations) and your LEGO sets, "
    "the two sources searched by Find Wanted Parts."
)
require_login()
ctx = get_user_context()

st.markdown("Jump to: [🏷️ My Parts](#my-parts) · [📦 My Sets](#my-sets)")
st.markdown("<style>[id] { scroll-margin-top: 80px; }</style>", unsafe_allow_html=True)

# ---------------------------------------------------------------------
# --- Parts
# ---------------------------------------------------------------------
st.header("🏷️ My Parts", anchor="my-parts")
st.markdown("### 📋 Your Parts Collection")
collection_files_stream = parts.render_parts_collection(ctx)

st.markdown("---")
if not collection_files_stream:
    st.info("📤 Upload at least one parts list to precompute its images and generate labels.")
elif not ctx.has_mapping:
    show_missing_mapping_error(stop=False)
else:
    col_images, col_labels = st.columns(2)
    with col_images:
        parts.render_precompute_images(ctx, collection_files_stream)
    with col_labels:
        parts.render_labels(ctx, collection_files_stream)

# ---------------------------------------------------------------------
# --- Sets
# ---------------------------------------------------------------------
st.markdown("---")
st.header("📦 My Sets", anchor="my-sets")
st.caption(
    "Upload CSV files or add set numbers, then retrieve the set inventories from Rebrickable "
    "so that wanted parts can also be searched inside your sets."
)
sets.render_my_sets(ctx)
