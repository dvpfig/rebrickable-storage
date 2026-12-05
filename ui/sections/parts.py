"""
Parts sections of the 🧱 My Parts & Sets page: parts lists, collection images, labels.
"""
import os
from io import BytesIO

import streamlit as st

from core.infrastructure.paths import save_uploadedfiles, manage_default_collection, clear_collection_caches
from ui.feedback import flash
from core.labels.labels import generate_collection_labels_zip
from core.data.preprocess import load_collection_files, validate_collection_csv
from core.parts.images import precompute_location_images
from core.auth.security import validate_csv_file, upload_limit_mb



def render_parts_collection(ctx) -> list:
    """Upload, list and delete the user's parts lists. Returns the lists as in-memory files."""
    username = ctx.username
    user_collection_dir = ctx.user_collection_dir
    max_file_size_mb = float(os.getenv('MAX_FILE_SIZE_MB', '1.0'))


    col_collection1, col_collection2 = st.columns(2)

    # Column 1: Upload Parts CSV
    with col_collection1:
        st.markdown("#### 📤 Upload Parts CSV")
        st.markdown("""
        Upload CSV files containing your loose LEGO parts collection. Expected format (Rebrickable CSV export):
        - **Part**: Part number (e.g., "3001")
        - **Color**: Color ID (e.g., "4" for Red)
        - **Quantity**: Number of parts
        - **Location**: Storage location (e.g., "Box A", "Drawer 3")
        """)

        upload_nonce = st.session_state.get("parts_uploader_nonce", 0)
        uploaded_files_list = st.file_uploader(
            "Upload CSV file(s) with Collection of Parts",
            type=["csv"], max_upload_size=upload_limit_mb(),
            accept_multiple_files=True,
            key=f"main_collection_uploader_{upload_nonce}",
            help="A file with the same name replaces the existing one (this is how you update a list).",
        )

        # Validate (size, extension, columns) and save once, then clear the uploader
        if uploaded_files_list:
            validated_files, rejected = [], []
            for file in uploaded_files_list:
                is_valid, error_msg = validate_csv_file(file, max_size_mb=max_file_size_mb)
                warnings = []
                if is_valid:
                    is_valid, error_msg, warnings, n_rows = validate_collection_csv(file)
                if not is_valid:
                    rejected.append(f"`{file.name}`: {error_msg}")
                    continue
                for w in warnings:
                    flash(f"{file.name}: {w}", "warning")
                validated_files.append(file)
                if st.session_state.get("auth_manager") and st.session_state.auth_manager.audit_logger:
                    st.session_state.auth_manager.audit_logger.log_file_upload(
                        username, file.name, "csv", file.size
                    )
            if validated_files:
                saved = save_uploadedfiles(validated_files, user_collection_dir)
                clear_collection_caches()
                # Pickup lists / precomputed images refer to the old collection
                st.session_state["precompute_collection_done"] = False
                st.session_state["precompute_done"] = False
                flash(f"Saved {len(saved)} parts list(s): {', '.join(saved)}")
            # Shown until the next upload – a toast is too easy to miss
            st.session_state["parts_upload_errors"] = rejected
            st.session_state["parts_uploader_nonce"] = upload_nonce + 1
            st.rerun()

        if st.session_state.get("parts_upload_errors"):
            _errors = st.session_state["parts_upload_errors"]
            st.error(f"❌ {len(_errors)} file(s) not saved:\n\n" + "\n".join(f"* {e}" for e in _errors))
            if st.button("OK", key="dismiss_parts_errors"):
                st.session_state["parts_upload_errors"] = []
                st.rerun()

    # Column 2: Current Parts Collection files
    with col_collection2:
        st.markdown("#### 📂 Your parts lists")
        _files_now = sorted(user_collection_dir.glob("*.csv"))
        if _files_now:
            try:
                from io import BytesIO as _B
                _streams = []
                for _f in _files_now:
                    _b = _B(_f.read_bytes()); _b.name = str(_f); _streams.append(_b)
                _coll = load_collection_files(_streams)
                m1, m2, m3 = st.columns(3)
                m1.metric("Lists", len(_files_now))
                m2.metric("Pieces", f"{int(_coll['Quantity'].sum()):,}")
                m3.metric("Locations", int(_coll["Location"].nunique()))
                _no_loc = int(_coll["Location"].isna().sum())
                if _no_loc:
                    st.caption(f"⚠️ {_no_loc} part line(s) without location.")
            except Exception as e:
                st.error(f"❌ Could not read your parts lists: {e}")
        with st.expander("🗑️ Manage / delete files", expanded=False):
            manage_default_collection(user_collection_dir)

    # Prepare collection files for label generation
    # Read file contents into BytesIO to avoid holding file handles open on Windows,
    # which would cause PermissionError when trying to delete files.

    default_collection_files = sorted(user_collection_dir.glob("*.csv"))
    collection_files_stream = []
    collection_file_paths = []

    if default_collection_files:
        for csv_file in default_collection_files:
            collection_file_paths.append(csv_file)
            data = csv_file.read_bytes()
            buf = BytesIO(data)
            buf.name = str(csv_file)
            collection_files_stream.append(buf)

    return collection_files_stream



def render_precompute_images(ctx, collection_files_stream) -> None:
    """Precompute images for all parts of the collection."""
    paths = ctx.paths
    user_data_dir = ctx.user_data_dir
    user_uploaded_images_dir = ctx.user_uploaded_images_dir
    ba_mapping = ctx.ba_mapping

    st.markdown("### 🖼️ Precompute Collection Images")
    st.markdown("Download and cache images for all parts in your collection files.")

    precompute_done = st.session_state.get("precompute_collection_done", False)

    if not precompute_done:
        if st.button("🔄 Precompute collection images", key="precompute_collection_button", type="primary"):
            progress_bar = st.progress(0)
            status_text = st.empty()

            # Progress callback function
            def update_progress(current, total, item, status):
                progress = current / total if total > 0 else 0
                progress_bar.progress(progress)
                status_text.text(f"Processing {current}/{total}: {item} - {status}")

            try:
                with st.spinner("Precomputing collection images..."):
                    # Load collection files
                    collection = load_collection_files(collection_files_stream)
                    collection_bytes = collection.to_csv(index=False).encode('utf-8')

                    # Load API key for Rebrickable fallback
                    from core.auth.api_keys import load_api_key
                    api_key = load_api_key(user_data_dir)

                    # Precompute location images
                    images_index, part_images_map, stats = precompute_location_images(
                        collection_bytes, 
                        ba_mapping, 
                        paths.cache_images,
                        user_uploaded_dir=user_uploaded_images_dir,
                        progress_callback=update_progress,
                        cache_rb_dir=paths.cache_images_rb,
                        api_key=api_key,
                        user_data_dir=user_data_dir
                    )

                    # Find parts without images
                    # Only consider parts that have locations (same filter as precompute)
                    collection_clean = collection[collection["Part"].notna() & collection["Location"].notna()].copy()
                    all_parts = set(collection_clean["Part"].astype(str).str.strip().unique())
                    parts_with_images = set(part_images_map.keys())
                    missing_images = sorted(all_parts - parts_with_images)

                    # Find parts without locations
                    parts_without_location = collection[
                        collection["Part"].notna() & collection["Location"].isna()
                    ]["Part"].astype(str).str.strip().unique()
                    parts_without_location = sorted(set(parts_without_location))

                    # Also load unavailable images to include in the display
                    from core.parts.images import _load_unavailable_images
                    unavailable_images_set = _load_unavailable_images(user_data_dir)

                    # Combine parts with missing or unavailable images (some unavailable might already be in missing)
                    all_missing_or_unavailable = sorted(set(missing_images) | unavailable_images_set)

                    # Save to session state (including stats for display after rerun)
                    st.session_state["precompute_collection_done"] = True
                    st.session_state["precompute_missing_images"] = all_missing_or_unavailable
                    st.session_state["precompute_parts_without_location"] = parts_without_location
                    st.session_state["precompute_stats"] = stats
                    st.session_state["precompute_parts_count"] = len(parts_with_images)

                    st.rerun()
            except Exception as e:
                st.error(f"❌ Error precomputing images: {e}")
            finally:
                # Clear progress indicators
                progress_bar.empty()
                status_text.empty()
    else:
        st.success("✅ Collection images precomputed!")

        # Show download statistics if available
        stats = st.session_state.get("precompute_stats")
        parts_count = st.session_state.get("precompute_parts_count", 0)

        if stats:
            st.info(f"📊 Found {parts_count} images total")

            if stats["ba_downloaded"] > 0:
                st.info(f"📥 Downloaded {stats['ba_downloaded']} image(s) from BrickArchitect")
            if stats["rb_downloaded"] > 0:
                st.success(f"🎉 Downloaded {stats['rb_downloaded']} image(s) from Rebrickable API")
            if stats["rb_rate_limit_errors"] > 0:
                st.warning(
                    f"⚠️ {stats['rb_rate_limit_errors']} Rebrickable API rate limit error(s) (HTTP 429). "
                    f"Click '🔄 Recompute images' to retry and fetch more images.")
            if stats["rb_other_errors"] > 0:
                st.info(f"ℹ️ {stats['rb_other_errors']} temporary API error(s) (network/server issues)")
            if stats["no_rb_api"] > 0:
                st.info(f"ℹ️ {stats['no_rb_api']} No Rebrickable API error(s)")

        # Show missing images if any
        missing_images = st.session_state.get("precompute_missing_images", [])
        if missing_images:
            # Get unavailable images set from session state
            from core.parts.images import _load_unavailable_images
            unavailable_images = _load_unavailable_images(user_data_dir)

            # Separate into unavailable vs. missing (but not yet marked unavailable)
            unavailable_parts = [p for p in missing_images if p in unavailable_images]
            missing_not_unavailable = [p for p in missing_images if p not in unavailable_images]

            # Display unavailable parts (confirmed not available)
            if unavailable_parts:
                with st.expander(f"❌ Parts confirmed  unavailable ({len(unavailable_parts)})", expanded=False):
                    st.markdown("These parts have been confirmed as unavailable (404 errors from both BrickArchitect and Rebrickable). You can upload custom images using the **Custom Images** section in the sidebar.")
                    st.markdown("---")

                    # Create reverse mapping (BA -> RB) for display
                    rb_to_ba = {v: k for k, v in ba_mapping.items()}

                    # Prepare data for table display
                    table_data = []
                    for part_num in unavailable_parts:
                        # Determine if this is BA or RB part number
                        ba_num = part_num if part_num not in ba_mapping else ba_mapping[part_num]
                        rb_num = rb_to_ba.get(part_num, part_num)

                        # Show both numbers if they differ
                        if ba_num != rb_num:
                            display_text = f"{part_num} (BA: {ba_num}, RB: {rb_num})"
                        else:
                            display_text = part_num

                        table_data.append(display_text)

                    # Display in multi-column table (4 columns)
                    cols_per_row = 4
                    for i in range(0, len(table_data), cols_per_row):
                        cols = st.columns(cols_per_row)
                        for j, col in enumerate(cols):
                            if i + j < len(table_data):
                                col.markdown(f"• {table_data[i + j]}")

                    st.markdown("---")
                    st.info(f"💡 **Tip:** Use the **Custom Images** section in the sidebar to upload images for these parts.")

            # Display missing parts (not yet confirmed unavailable)
            if missing_not_unavailable:
                # Initialize session state for tracking fetched RB images in this section
                if "p2_rb_fetched" not in st.session_state:
                    st.session_state["p2_rb_fetched"] = {}

                # Keep expander open after fetching an image
                _p2_rb_expander_open = st.session_state.pop("p2_rb_keep_expander_open", False)

                with st.expander(f"⚠️ Parts without images - not yet checked in RB ({len(missing_not_unavailable)})", expanded=_p2_rb_expander_open):
                    st.markdown("These parts don't have cached images yet. They may be available via Rebrickable API. Click 'Get RB img' to attempt fetching them one at a time.")
                    st.markdown("---")

                    # Create reverse mapping (BA -> RB) for display
                    rb_to_ba = {v: k for k, v in ba_mapping.items()}

                    # Load API key for on-demand fetching
                    from core.auth.api_keys import load_api_key
                    _p2_api_key = load_api_key(user_data_dir)

                    from core.parts.images import fetch_rb_image_on_demand

                    # Display each part with a fetch button
                    cols_per_row = 3
                    # Build display list: still-missing parts + parts fetched this session (shown temporarily with image)
                    display_parts = list(missing_not_unavailable)
                    for p in st.session_state["p2_rb_fetched"]:
                        if p not in display_parts:
                            display_parts.append(p)
                    display_parts.sort()

                    for i in range(0, len(display_parts), cols_per_row):
                        cols = st.columns(cols_per_row)
                        for j, col in enumerate(cols):
                            if i + j < len(display_parts):
                                part_num = display_parts[i + j]
                                ba_num = part_num if part_num not in ba_mapping else ba_mapping[part_num]
                                rb_num = rb_to_ba.get(part_num, part_num)

                                if ba_num != rb_num:
                                    display_text = f"{part_num} (BA: {ba_num}, RB: {rb_num})"
                                else:
                                    display_text = part_num

                                with col:
                                    # Check if this part was already fetched in this session
                                    if part_num in st.session_state["p2_rb_fetched"]:
                                        rb_path = st.session_state["p2_rb_fetched"][part_num]
                                        if rb_path:
                                            img_col, txt_col = st.columns([1, 2])
                                            with img_col:
                                                st.image(rb_path, width=60)
                                            with txt_col:
                                                st.markdown(f"✅ {display_text}")
                                        else:
                                            st.markdown(f"⚠️ {display_text} — not available")
                                    else:
                                        btn_col, txt_col = st.columns([1, 2])
                                        with txt_col:
                                            st.markdown(f"• {display_text}")
                                        with btn_col:
                                            btn_key = f"p2_rb_{part_num}"
                                            if st.button("🔍 Get RB img", key=btn_key, type="secondary"):
                                                rb_path = fetch_rb_image_on_demand(
                                                    str(rb_num), paths.cache_images_rb, _p2_api_key
                                                )
                                                st.session_state["p2_rb_fetched"][part_num] = rb_path
                                                # Remove from missing list so it won't show on next full reload
                                                current_missing = st.session_state.get("precompute_missing_images", [])
                                                if part_num in current_missing:
                                                    current_missing.remove(part_num)
                                                    st.session_state["precompute_missing_images"] = current_missing

                                                from core.parts.images import _load_ba_unavailable_images, _save_ba_unavailable_images
                                                from core.parts.images import _load_unavailable_images, _save_unavailable_images
                                                if rb_path:
                                                    # Success: remove from BA-unavailable list
                                                    ba_unavail = _load_ba_unavailable_images(user_data_dir)
                                                    ba_unavail.discard(part_num)
                                                    _save_ba_unavailable_images(ba_unavail, user_data_dir)
                                                else:
                                                    # Failed: mark as fully unavailable, remove from BA-unavailable
                                                    unavail = _load_unavailable_images(user_data_dir)
                                                    unavail.add(part_num)
                                                    _save_unavailable_images(unavail, user_data_dir)
                                                    ba_unavail = _load_ba_unavailable_images(user_data_dir)
                                                    ba_unavail.discard(part_num)
                                                    _save_ba_unavailable_images(ba_unavail, user_data_dir)
                                                st.session_state["p2_rb_keep_expander_open"] = True
                                                st.rerun()

                    st.markdown("---")
                    if not _p2_api_key:
                        st.warning("⚠️ No Rebrickable API key configured. Add it in the sidebar (🔑 Rebrickable API Key).")
                    else:
                        st.info(f"💡 **Tip:** These images will be fetched in batch if included in a Wanted Parts list in page 'Find Wanted Parts'.")

        # Show parts without locations
        parts_without_location = st.session_state.get("precompute_parts_without_location", [])
        if parts_without_location:
            with st.expander(f"📍 Parts without location ({len(parts_without_location)})", expanded=False):
                st.markdown("These parts are in your collection but don't have a storage location assigned. They are excluded from image precompute and label generation because these features organize parts by location.")
                st.markdown("---")
                st.markdown("**To include these parts:**")
                st.markdown("1. Edit your collection CSV files")
                st.markdown("2. Add a location value in the 'Location' column for each part")
                st.markdown("3. Re-upload the updated CSV files")
                st.markdown("---")

                # Display parts in multi-column table (4 columns)
                cols_per_row = 4
                for i in range(0, len(parts_without_location), cols_per_row):
                    cols = st.columns(cols_per_row)
                    for j, col in enumerate(cols):
                        if i + j < len(parts_without_location):
                            col.markdown(f"• {parts_without_location[i + j]}")

                st.markdown("---")
                st.info(f"💡 **Tip:** Assign locations to these parts in your CSV files to include them in image precompute and label generation.")

        # Add buttons for recompute and reset unavailable
        col_btn1, col_btn2 = st.columns(2)

        with col_btn1:
            if st.button("🔄 Recompute images", key="recompute_collection_button", type="primary"):
                # Clear session state
                st.session_state["precompute_collection_done"] = False
                st.session_state.pop("precompute_missing_images", None)
                st.session_state.pop("precompute_parts_without_location", None)
                st.session_state.pop("precompute_stats", None)
                st.session_state.pop("precompute_parts_count", None)
                st.session_state.pop("p2_rb_fetched", None)

                # Forget cached image lookups so newly available images are fetched
                try:
                    from core.parts.images import _fetch_images_for_parts, fetch_image_bytes
                    _fetch_images_for_parts.clear()
                    if hasattr(fetch_image_bytes, "clear"):
                        fetch_image_bytes.clear()
                except Exception:
                    pass

                st.rerun()

        with col_btn2:
            from core.parts.images import get_unavailable_images_count, clear_unavailable_images_cache
            from core.parts.images import get_ba_unavailable_images_count, clear_ba_unavailable_images_cache
            unavailable_count = get_unavailable_images_count(user_data_dir)
            ba_unavailable_count = get_ba_unavailable_images_count(user_data_dir)
            total_unavailable = unavailable_count + ba_unavailable_count

            if total_unavailable > 0:
                if st.button(f"🔓 Reset unavailable list ({total_unavailable})", key="reset_unavailable_button", help="Clear the list of parts marked as unavailable to retry fetching them"):
                    cleared_count = clear_unavailable_images_cache(user_data_dir)
                    cleared_ba_count = clear_ba_unavailable_images_cache(user_data_dir)
                    flash(f"Cleared {cleared_count + cleared_ba_count} parts from unavailable lists. Click '🔄 Recompute images' to retry.")
                    st.session_state["precompute_collection_done"] = False
                    st.session_state.pop("precompute_missing_images", None)
                    st.session_state.pop("precompute_stats", None)
                    st.session_state.pop("precompute_parts_count", None)
                    st.rerun()
            else:
                st.button("🔓 Reset unavailable list (0)", key="reset_unavailable_button_disabled", disabled=True, help="No parts currently marked as unavailable")




def render_labels(ctx, collection_files_stream) -> None:
    """Labels ZIP per storage location."""
    paths = ctx.paths
    ba_mapping = ctx.ba_mapping

    st.markdown("### 🏷️ Generate Labels by Location")
    st.markdown("Create a downloadable zip file with label images organized by location from your collection files.")
    st.info("ℹ️ Labels are generated for **loose parts only**. Parts from LEGO sets are excluded from label generation.")

    # Output mode selection
    output_mode = st.radio(
        "Output mode:",
        options=["both", "merged_only"],
        format_func=lambda x: "Both individual and merged files" if x == "both" else "Merged files only (one file per location)",
        index=0,
        key="labels_output_mode",
        horizontal=True
    )

    if st.button("📦 Generate Labels Zip File", key="generate_labels", type="primary"):
        progress_bar = st.progress(0)
        status_text = st.empty()

        # Progress callback function
        def update_progress(current, total, location, status):
            progress = current / total if total > 0 else 0
            progress_bar.progress(progress)
            status_text.text(f"Processing {current}/{total}: {location} - {status}")

        try:
            generate_collection_labels_zip(collection_files_stream, ba_mapping, paths.cache_labels, output_mode, progress_callback=update_progress)
        finally:
            # Clear progress indicators
            progress_bar.empty()
            status_text.empty()

    # Display download button if zip file is ready
    if st.session_state.get("labels_zip_bytes"):
        st.download_button(
            "⬇️ Download Labels Zip File",
            st.session_state["labels_zip_bytes"],
            st.session_state.get("labels_zip_filename", "labels_by_location.zip"),
            mime="application/zip",
            key="download_labels_zip"
        )
        if st.button("🗑️ Clear Labels Zip", key="clear_labels_zip"):
            st.session_state.pop("labels_zip_bytes", None)
            st.session_state.pop("labels_zip_filename", None)
            st.rerun()
