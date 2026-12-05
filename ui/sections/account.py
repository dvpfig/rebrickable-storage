"""
Sections of the 👤 My Account page: shared resources and personal settings
(moved from the former My Parts page and its sidebar).
"""
import os
from pathlib import Path

import streamlit as st

from core.infrastructure.session import is_admin
from ui.feedback import flash
from core.parts.mapping import count_parts_in_mapping
from core.data.preprocess import get_collection_parts_tuple, get_collection_parts_set
from core.parts.images import create_custom_images_zip, count_custom_images, upload_custom_images, delete_all_custom_images
from core.auth.security import upload_limit_mb
from core.external.download_helpers import create_download_callbacks
from core.external.ba_part_labels import download_ba_labels
from core.external.ba_part_images import download_ba_images
from core.external.ba_part_mappings import fetch_all_ba_parts, fetch_rebrickable_mappings, find_latest_mapping_file, display_mapping_files_info


@st.cache_data(show_spinner=False, ttl=60)
def _count_cache_files(cache_dir_str, extension):
    """Count files with given extension in a cache directory. Cached for 60s."""
    return len(list(Path(cache_dir_str).glob(f"*.{extension}")))


@st.dialog("🗑️ Delete all custom images")
def confirm_delete_custom_images(user_uploaded_images_dir):
    st.markdown(f"Delete all **{count_custom_images(user_uploaded_images_dir)}** custom image(s)? This cannot be undone.")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", width="stretch"):
        deleted_count = delete_all_custom_images(user_uploaded_images_dir)
        from core.parts.images import _fetch_images_for_parts
        _fetch_images_for_parts.clear()
        flash(f"Deleted {deleted_count} custom image(s).")
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


def render_colors_db(ctx) -> None:
    """Rebrickable colors database (shared, admins refresh it)."""
    paths = ctx.paths
    username = ctx.username

    st.markdown("Manage the LEGO colors database used for color identification and display.")

    colors_file = paths.colors_path
    if colors_file.exists():
        import os
        from datetime import datetime
        mod_time = os.path.getmtime(colors_file)
        mod_date = datetime.fromtimestamp(mod_time).strftime("%Y-%m-%d %H:%M")
        st.success(f"✅ colors.csv is available (last updated: {mod_date})")
    else:
        st.warning("⚠️ colors.csv not found. Click below to download from Rebrickable.")

    if not is_admin(username):
        st.caption("🔒 Only administrators can update the shared colors database.")
    elif st.button("🔄 Download latest colors from Rebrickable", key="download_colors_csv", type="primary"):
        from core.data.colors import download_colors_csv, load_colors, build_color_lookup
        from core.data.color_similarity import build_color_similarity_matrix
        with st.spinner("Downloading colors.csv from Rebrickable..."):
            success = download_colors_csv(colors_file)
        if success:
            for fn in (load_colors, build_color_lookup, build_color_similarity_matrix):
                fn.clear()
            flash("colors.csv downloaded and updated.")
            st.rerun()
        else:
            st.error("❌ Failed to download colors.csv. Please check your internet connection and try again.")

    # Sticker sheets list (used to leave sticker sheets out of wanted lists)
    from datetime import datetime
    from core.data.stickers import sticker_parts_path, load_sticker_parts, download_sticker_parts
    st.markdown("---")
    sticker_file = sticker_parts_path(paths.resources_dir)
    stickers = load_sticker_parts(paths.resources_dir)
    if stickers:
        mod_date = datetime.fromtimestamp(sticker_file.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        st.success(f"✅ Sticker sheets list: **{len(stickers):,}** parts (last updated: {mod_date})")
    else:
        st.warning("⚠️ Sticker sheets list not available – sticker sheets cannot be left out of wanted lists.")
    st.caption("Sticker sheets of set inventories (Rebrickable category *Stickers*) are ignored on Find Wanted Parts.")
    if is_admin(username) and st.button("🔄 Update sticker sheets list", key="download_sticker_parts"):
        with st.spinner("Downloading the parts list from Rebrickable..."):
            n = download_sticker_parts(sticker_file)
        if n:
            flash(f"Sticker sheets list updated ({n:,} parts).")
            st.rerun()
        else:
            st.error("❌ Download failed. Please try again later.")



def render_custom_images(ctx) -> None:
    """Custom part images of the user: download, upload, delete."""
    username = ctx.username
    user_uploaded_images_dir = ctx.user_uploaded_images_dir

    st.markdown("Manage your custom part images uploaded when no official image was available.")

    # Count custom images
    custom_image_count = count_custom_images(user_uploaded_images_dir)

    if custom_image_count > 0:
        st.info(f"📊 You have **{custom_image_count}** custom image(s) uploaded.")

        # ZIP is only built when the button is clicked
        st.download_button(
            label="📥 Download all custom images (ZIP)",
            data=lambda: create_custom_images_zip(user_uploaded_images_dir).getvalue(),
            file_name=f"{username}_custom_images.zip",
            mime="application/zip",
            key="download_custom_images_zip",
            on_click="ignore",
        )
    else:
        st.info("📭 No custom images uploaded yet.")

    st.markdown("---")

    # Upload multiple custom images
    st.markdown("**Upload Custom Images**")
    uploaded_custom_images = st.file_uploader(
        "Upload custom part images (PNG or JPG)",
        type=["png", "jpg", "jpeg"],
        accept_multiple_files=True,
        key="upload_custom_images"
    )

    if uploaded_custom_images:
        if st.button("📤 Upload Images", key="upload_custom_images_button"):
            try:
                stats = upload_custom_images(uploaded_custom_images, user_uploaded_images_dir)

                if stats["total"] > 0:
                    from core.parts.images import _fetch_images_for_parts
                    _fetch_images_for_parts.clear()
                    flash(
                        f"Uploaded {stats['total']} image(s): "
                        f"{stats['new']} new, {stats['overwritten']} overwritten"
                    )
                    st.rerun()
                else:
                    st.warning("⚠️ No images were uploaded.")
            except Exception as e:
                st.error(f"❌ Error uploading images: {e}")

    st.markdown("---")

    # Delete all custom images
    st.markdown("**Reset Custom Images**")
    if custom_image_count > 0:
        if st.button("🗑️ Delete all custom images", key="delete_custom_images", type="secondary"):
            confirm_delete_custom_images(user_uploaded_images_dir)
    else:
        st.button("🗑️ Delete all custom images", key="delete_custom_images_disabled", disabled=True)



def render_ba_sync(ctx) -> None:
    """BrickArchitect labels/images download and BA↔RB mapping sync."""
    paths = ctx.paths
    username = ctx.username
    user_collection_dir = ctx.user_collection_dir
    _has_mapping = ctx.has_mapping


    # Pre-compute collection parts tuple once for reuse in labels and images sections
    try:
        _cached_collection_parts_tuple = get_collection_parts_tuple(user_collection_dir)
    except Exception as e:
        _cached_collection_parts_tuple = None
        st.warning(f"⚠️ Could not read the part numbers of your collection: {e}")

    col_sync1, col_sync2 = st.columns(2)

    # Column 1: Get latest Labels/Images
    with col_sync1:
        with st.expander("📥 Get latest Labels/Images", expanded=False):
            if not _has_mapping:
                st.warning("⚠️ No mapping file found. Use **'🔄 Sync latest Parts from BrickArchitect'** on the right to create one first.")
            else:
                st.markdown("Download the latest labels (.lbx) or images (.png) from BrickArchitect based on the part mapping database. Files cached locally - only new files will be downloaded.")

                # Display cache statistics
                try:
                    labels_count = _count_cache_files(str(paths.cache_labels), "lbx")
                    images_count = _count_cache_files(str(paths.cache_images), "png")
                    st.info(f"📊 Cache: **{labels_count}** labels, **{images_count}** images")
                except Exception as e:
                    st.warning(f"⚠️ Could not count cache files: {e}")

                st.markdown("---")
                st.markdown("**Labels (.lbx files)**")

                # Calculate part counts for labels
                try:
                    total_parts_with_labels, collection_parts_with_labels = count_parts_in_mapping(str(paths.mapping_path), _cached_collection_parts_tuple, "labels")

                    labels_filter_mode = st.radio(
                        "Download mode:",
                        options=["collection", "all"],
                        format_func=lambda x: f"Only parts in my collection ({collection_parts_with_labels} parts)" if x == "collection" else f"All available parts ({total_parts_with_labels} parts)",
                        index=0,
                        key="labels_filter_mode",
                        horizontal=True
                    )
                except Exception as e:
                    st.warning(f"⚠️ Could not calculate part counts: {e}")
                    labels_filter_mode = st.radio(
                        "Download mode:",
                        options=["collection", "all"],
                        format_func=lambda x: "Only parts in my collection" if x == "collection" else "All available parts",
                        index=0,
                        key="labels_filter_mode",
                        horizontal=True
                    )

                if "ba_labels_stop_flag" not in st.session_state:
                    st.session_state.ba_labels_stop_flag = False

                if not st.session_state.get("ba_labels_downloading", False):
                    if st.button("📥 Get latest BA labels", key="download_ba_labels", type="primary"):
                        st.session_state.ba_labels_downloading = True
                        st.session_state.ba_labels_stop_flag = False
                        st.rerun()
                else:
                    if st.button("⏹️ Stop Download", key="stop_ba_labels", type="secondary"):
                        st.session_state.ba_labels_stop_flag = True

                if st.session_state.get("ba_labels_downloading", False):
                    progress_callback, stop_flag_callback, stats_callback = create_download_callbacks(
                        stop_flag_key="ba_labels_stop_flag",
                        show_stats=False
                    )

                    try:
                        collection_parts_set = None
                        if labels_filter_mode == "collection":
                            collection_parts_set = get_collection_parts_set(user_collection_dir)
                            if not collection_parts_set:
                                st.warning("⚠️ No collection files found. Downloading all parts instead.")
                                labels_filter_mode = "all"

                        with st.spinner("Downloading BA labels..."):
                            stats = download_ba_labels(
                                mapping_path=paths.mapping_path,
                                cache_labels_dir=paths.cache_labels,
                                timeout=10,
                                progress_callback=progress_callback,
                                stop_flag_callback=stop_flag_callback,
                                stats_callback=stats_callback,
                                filter_mode=labels_filter_mode,
                                collection_parts=collection_parts_set
                            )

                    except Exception as e:
                        st.error(f"❌ Error during download: {e}")
                    finally:
                        st.session_state.ba_labels_downloading = False
                        st.session_state.ba_labels_stop_flag = False

                st.markdown("---")
                st.markdown("**Images (.png files)**")

                # Calculate part counts for images
                try:
                    total_parts_with_images, collection_parts_with_images = count_parts_in_mapping(str(paths.mapping_path), _cached_collection_parts_tuple, "images")

                    images_filter_mode = st.radio(
                        "Download mode:",
                        options=["collection", "all"],
                        format_func=lambda x: f"Only parts in my collection ({collection_parts_with_images} parts)" if x == "collection" else f"All available parts ({total_parts_with_images} parts)",
                        index=0,
                        key="images_filter_mode",
                        horizontal=True
                    )
                except Exception as e:
                    st.warning(f"⚠️ Could not calculate part counts: {e}")
                    images_filter_mode = st.radio(
                        "Download mode:",
                        options=["collection", "all"],
                        format_func=lambda x: "Only parts in my collection" if x == "collection" else "All available parts",
                        index=0,
                        key="images_filter_mode",
                        horizontal=True
                    )

                if "ba_images_stop_flag" not in st.session_state:
                    st.session_state.ba_images_stop_flag = False

                if not st.session_state.get("ba_images_downloading", False):
                    if st.button("📥 Get latest BA images", key="download_ba_images", type="primary"):
                        st.session_state.ba_images_downloading = True
                        st.session_state.ba_images_stop_flag = False
                        st.rerun()
                else:
                    if st.button("⏹️ Stop Download", key="stop_ba_images", type="secondary"):
                        st.session_state.ba_images_stop_flag = True

                if st.session_state.get("ba_images_downloading", False):
                    progress_callback_images, stop_flag_callback_images, stats_callback_images = create_download_callbacks(
                        stop_flag_key="ba_images_stop_flag",
                        show_stats=False
                    )

                    try:
                        collection_parts_set = None
                        if images_filter_mode == "collection":
                            collection_parts_set = get_collection_parts_set(user_collection_dir)
                            if not collection_parts_set:
                                st.warning("⚠️ No collection files found. Downloading all parts instead.")
                                images_filter_mode = "all"

                        with st.spinner("Downloading BA images..."):
                            stats = download_ba_images(
                                mapping_path=paths.mapping_path,
                                cache_images_dir=paths.cache_images,
                                timeout=10,
                                progress_callback=progress_callback_images,
                                stop_flag_callback=stop_flag_callback_images,
                                stats_callback=stats_callback_images,
                                filter_mode=images_filter_mode,
                                collection_parts=collection_parts_set
                            )

                    except Exception as e:
                        st.error(f"❌ Error during download: {e}")
                    finally:
                        st.session_state.ba_images_downloading = False
                        st.session_state.ba_images_stop_flag = False

    # Column 2: Sync latest Parts from BrickArchitect
    with col_sync2:
      if not is_admin(username):
        with st.expander("🔄 Sync latest Parts from BrickArchitect", expanded=False):
            st.info("🔒 The BrickArchitect mapping database is shared by all users and can only be updated by an administrator.")
            display_mapping_files_info(paths.resources_dir, lambda fp: count_parts_in_mapping(fp, None, "images"))
      else:
        with st.expander("🔄 Sync latest Parts from BrickArchitect", expanded=not _has_mapping):
            # BA Mappings Update Section
            st.markdown("**Update part number mapping database** between BrickArchitect and Rebrickable.")

            # Display available mapping files with part counts
            st.info("📋 **Available Mapping Files:**")

            # Create callback for counting parts
            count_parts_wrapper = lambda file_path_str: count_parts_in_mapping(file_path_str, None, "images")

            # Display mapping files with part counts
            display_mapping_files_info(paths.resources_dir, count_parts_wrapper)

            st.markdown("---")

            # Phase 1: Get full list of BA parts
            st.markdown("**Step 1:** Fetch all BA parts from BrickArchitect (creates new Excel file)")

            # Initialize stop flag for phase 1
            if "ba_parts_stop_flag" not in st.session_state:
                st.session_state.ba_parts_stop_flag = False

            # Show start button if not fetching
            if not st.session_state.get("ba_parts_fetching", False):
                if st.button("📋 Get full list of BA parts", key="fetch_ba_parts", type="primary"):
                    st.session_state.ba_parts_fetching = True
                    st.session_state.ba_parts_stop_flag = False
                    st.rerun()
            else:
                # Show stop button while fetching
                if st.button("⏹️ Stop Fetch", key="stop_ba_parts", type="secondary"):
                    st.session_state.ba_parts_stop_flag = True

            # Perform fetch if flag is set
            if st.session_state.get("ba_parts_fetching", False):
                # Create download callbacks with custom stats formatter
                format_parts_stats = lambda stats: (
                    f"📋 Pages: {stats.get('pages_processed', 0)}, "
                    f"Categories: {stats.get('categories_processed', 0)}, "
                    f"Parts added: {stats.get('parts_added', 0)} "
                    f"({stats.get('category_parts_added', 0)} from categories)"
                )

                progress_callback_parts, stop_flag_callback_parts, stats_callback_parts = create_download_callbacks(
                    stop_flag_key="ba_parts_stop_flag",
                    show_stats=True,
                    stats_formatter=format_parts_stats
                )

                try:
                    from datetime import datetime

                    timestamp = datetime.now().strftime("%Y-%m-%d")
                    output_file = paths.resources_dir / f"base_part_mapping_{timestamp}.xlsx"

                    with st.spinner("Fetching BA parts..."):
                        stats = fetch_all_ba_parts(
                            output_file=output_file,
                            start_page=1,
                            log_callback=progress_callback_parts,
                            stop_flag_callback=stop_flag_callback_parts,
                            stats_callback=stats_callback_parts
                        )

                except Exception as e:
                    st.error(f"❌ Error during fetch: {e}")
                finally:
                    # Reset fetch state
                    st.session_state.ba_parts_fetching = False
                    st.session_state.ba_parts_stop_flag = False

            st.markdown("---")

            # Phase 2: Get BA mappings for parts
            st.markdown("**Step 2:** Fetch Rebrickable mappings for BA parts (updates latest Excel file)")

            # Initialize stop flag for phase 2
            if "ba_mappings_stop_flag" not in st.session_state:
                st.session_state.ba_mappings_stop_flag = False

            # Show start button if not updating
            if not st.session_state.get("ba_mappings_updating", False):
                if st.button("🔗 Get BA mappings for parts", key="update_ba_mappings", type="primary"):
                    st.session_state.ba_mappings_updating = True
                    st.session_state.ba_mappings_stop_flag = False
                    st.rerun()
            else:
                # Show stop button while updating
                if st.button("⏹️ Stop Update", key="stop_ba_mappings", type="secondary"):
                    st.session_state.ba_mappings_stop_flag = True

            # Perform update if flag is set
            if st.session_state.get("ba_mappings_updating", False):
                # Create download callbacks with custom stats formatter
                format_mappings_stats = lambda stats: f"🔗 Processed {stats.get('processed', 0)}/{stats.get('total', 0)} parts"

                progress_callback_mappings, stop_flag_callback_mappings, stats_callback_mappings = create_download_callbacks(
                    stop_flag_key="ba_mappings_stop_flag",
                    show_stats=True,
                    stats_formatter=format_mappings_stats
                )

                try:

                    # Find the latest mapping file
                    latest_file = find_latest_mapping_file(paths.resources_dir)

                    if not latest_file:
                        st.error("❌ No mapping file found. Please run 'Get full list of BA parts' first.")
                    else:
                        st.info(f"📂 Updating file: {latest_file.name}")

                        with st.spinner("Fetching Rebrickable mappings..."):
                            stats = fetch_rebrickable_mappings(
                                output_file=latest_file,
                                checkpoint_interval=50,
                                log_callback=progress_callback_mappings,
                                stop_flag_callback=stop_flag_callback_mappings,
                                stats_callback=stats_callback_mappings
                            )

                except Exception as e:
                    st.error(f"❌ Error during update: {e}")
                finally:
                    # Reset update state
                    st.session_state.ba_mappings_updating = False
                    st.session_state.ba_mappings_stop_flag = False



def render_custom_mapping(ctx) -> None:
    """Custom RB→BA mapping rules (wildcards); admins edit them."""
    paths = ctx.paths
    username = ctx.username
    custom_mapping_path = ctx.custom_mapping_path

    with st.expander("🧩 Custom RB-> BA Mapping Rules", expanded=False):

        col_custom1, col_custom2 = st.columns(2)

        with col_custom1:
            st.markdown("""
            The application uses a two-tier mapping system to convert Rebrickable (RB) part numbers to BrickArchitect (BA) part numbers:

            1. **Excel File Mapping** (Primary): Explicit mappings from `base_part_mapping_{date}.xlsx`
            2. **Custom Mapping CSV** (Secondary): User-defined mappings with wildcard support
            """)

            # Download / Upload custom mapping file
            from core.parts.custom_mapping import load_custom_mapping_csv, save_custom_mapping_csv

            # Get custom mapping path
            custom_mapping_path = paths.resources_dir / "custom_rb_ba_mapping.csv"

            st.markdown("**📥 Download current custom mapping**")
            if custom_mapping_path.exists():
                with open(custom_mapping_path, "rb") as f:
                    st.download_button(
                        label="📥 Download custom_rb_ba_mapping.csv",
                        data=f.read(),
                        file_name="custom_rb_ba_mapping.csv",
                        mime="text/csv",
                        key="download_custom_mapping_csv"
                    )
            else:
                st.info("No custom mapping file found yet.")

            st.markdown("**📤 Upload replacement custom mapping**")
            uploaded_mapping = st.file_uploader(
                "Upload a CSV to replace the current mapping",
                type=["csv"], max_upload_size=upload_limit_mb(),
                key="upload_custom_mapping_csv",
                label_visibility="collapsed"
            )
            if uploaded_mapping is not None and not is_admin(username):
                st.caption("🔒 Only administrators can replace the shared mapping file.")
            elif uploaded_mapping is not None:
                if st.button("📤 Replace mapping file", key="replace_custom_mapping", type="primary"):
                    try:
                        import pandas as pd
                        new_df = pd.read_csv(uploaded_mapping, dtype=str).fillna("")
                        if "BA partnum" not in new_df.columns or "RB pattern 1" not in new_df.columns:
                            st.error("❌ CSV must contain at least 'BA partnum' and 'RB pattern 1' columns.")
                        else:
                            save_custom_mapping_csv(new_df, custom_mapping_path)
                            flash("Custom mapping file replaced.")
                            st.rerun()
                    except Exception as e:
                        st.error(f"❌ Error reading uploaded file: {e}")

        with col_custom2:   

            st.info("""
            💡 **Mapping Priority**:

            1) Base mapping file (Excel file, mappings from BA site) → 
            2) Custom mappings (CSV file, with wildcards) → 
            3) Leading digits match in base mapping → 
            4) Retrieve original RB part number
            """)


        st.markdown("---")

        # Custom mapping file editor    
        st.markdown("**Custom Mapping Editor:**")
        st.markdown("""
        Create your own mapping rules with wildcard support. Wildcards allow flexible pattern matching:
        - `*` matches any single digit (0-9)
        - `**` matches any sequence of digits (one or more)
        - `?` matches any single letter (a-z, A-Z)

        **Examples:**
        - `3626?pr**` matches `3626apr01`, `3626bpr9999`, etc. (3626 + letter + pr + digits)
        - `970?**` matches `970c01`, `970a123`, etc. (970 + letter + digits)

        **Multiple RB Patterns:** Use RB pattern 1 through RB pattern 4 columns to define alternative patterns that map to the same BA part.
        """)

        # Load custom mapping
        custom_df = load_custom_mapping_csv(custom_mapping_path)

        # Display editable dataframe
        edited_df = st.data_editor(
            custom_df,
            num_rows="dynamic",
            width='stretch',
            column_config={
                "BA partnum": st.column_config.TextColumn(
                    "BA Part Number",
                    help="BrickArchitect part number (can include wildcards: * for single digit, ** for multiple digits)",
                    required=True,
                    width="small"
                ),
                "RB pattern 1": st.column_config.TextColumn(
                    "RB Pattern 1",
                    help="Rebrickable part pattern (can include wildcards: * for single digit, ** for multiple digits)",
                    required=True,
                    width="small"
                ),
                "RB pattern 2": st.column_config.TextColumn(
                    "RB Pattern 2",
                    help="Alternative Rebrickable part pattern (optional)",
                    width="small"
                ),
                "RB pattern 3": st.column_config.TextColumn(
                    "RB Pattern 3",
                    help="Alternative Rebrickable part pattern (optional)",
                    width="small"
                ),
                "RB pattern 4": st.column_config.TextColumn(
                    "RB Pattern 4",
                    help="Alternative Rebrickable part pattern (optional)",
                    width="small"
                ),
                "Part description": st.column_config.TextColumn(
                    "Part Description",
                    help="Optional description of this mapping rule",
                    width="medium"
                )
            },
            key="custom_mapping_editor"
        )

        # Save button (mapping caches are keyed by file modification time)
        col_save, col_reset = st.columns([1, 3])
        if not is_admin(username):
            st.caption("🔒 Custom mapping rules are shared by all users – only administrators can save changes.")
        else:
            with col_save:
                if st.button("💾 Save Custom Mappings", key="save_custom_mapping", type="primary"):
                    save_custom_mapping_csv(edited_df, custom_mapping_path)
                    flash("Custom mappings saved.")
                    st.rerun()

            with col_reset:
                if st.button("🔄 Reset to Defaults", key="reset_custom_mapping"):
                    from core.parts.custom_mapping import create_default_custom_mapping_csv
                    create_default_custom_mapping_csv(custom_mapping_path)
                    flash("Custom mappings reset to defaults.")
                    st.rerun()


def render_account_details(ctx) -> None:
    """Account info plus change password / change e-mail."""
    auth_manager = st.session_state.get("auth_manager")
    user = auth_manager.config["credentials"]["usernames"].get(ctx.username, {}) if auth_manager else {}
    name = user.get("name") or " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
    st.markdown(
        f"Logged in as `{ctx.username}`" + (f" ({name})" if name else "")
        + (f" · e-mail `{user.get('email')}`" if user.get("email") and user.get("email") != ctx.username else "")
        + (" · 🛡️ administrator" if is_admin(ctx.username) else "")
    )
    if ctx.username == "demo" or auth_manager is None:
        st.info("🔒 The shared demo account cannot change its password or e-mail. Register your own account on the Welcome page.")
        return

    c1, c2 = st.columns(2, gap="large")
    with c1:
        if auth_manager.change_password_form(ctx.username):
            st.success("✅ Password changed. Use the new password next time you log in.")
        st.caption(f"Password rules: {auth_manager.PASSWORD_RULES}")
    with c2:
        with st.form("change_email_form", clear_on_submit=True):
            st.subheader("✉️ Change e-mail")
            new_email = st.text_input("New e-mail address", autocomplete="off")
            password = st.text_input("Current password", type="password", autocomplete="off")
            submitted = st.form_submit_button("Change e-mail")
        if "@" in ctx.username:
            st.caption("You log in with your e-mail address: after the change, log in with the new one. "
                       "Your parts lists, sets and saved progress move with the account.")
        if is_admin(ctx.username) and os.getenv("ADMIN_USERS", "").strip():
            st.caption("🛡️ Your admin rights come from `ADMIN_USERS` – ask the server owner to update it with the new address.")
        if submitted:
            new_username, error = auth_manager.change_login_email(
                ctx.username, new_email, password, ctx.paths.user_data_dir
            )
            if error:
                st.error(f"❌ {error}")
            else:
                if new_username != ctx.username:
                    # Keep this session (no data reset) and re-issue the login cookie
                    st.session_state["username"] = new_username
                    st.session_state["_session_owner"] = new_username
                    st.session_state["_login_recorded_for"] = new_username
                    st.session_state["_pending_auth_cookie"] = True
                    st.session_state.pop("sets_data_loaded", None)
                st.session_state["email"] = new_email.strip().lower()
                flash(f"E-mail changed to {new_email.strip().lower()}.")
                st.rerun()


def render_api_key(ctx) -> None:
    """Rebrickable API key of the user (sets inventories, part images)."""
    from ui.api_key import render_api_key_manager
    render_api_key_manager(ctx.user_data_dir, key_prefix="account")
