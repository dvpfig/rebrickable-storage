"""
Find Wanted Parts – build a pickup list for a MOC / set.

1. Wanted parts list (Rebrickable CSV) – kept in the session, also when you
   switch pages, and saved together with the progress.
2. Parts lists of the collection to search in.
3. Search mode: (A) parts collection first, then owned sets, or (B) owned sets only.

Location cards are fragments: expanding a card or changing a found counter
only re-runs that card instead of the whole page.
"""
import hashlib
import json
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
import streamlit as st

from core.state.progress import allocated_wanted, render_summary_table
from core.state.progress_manager import ProgressManager
from core.infrastructure.paths import file_mtime_ns, init_paths, safe_filename
from core.infrastructure.session import short_key, found_input_key
from core.parts.mapping import load_ba_mapping, build_rb_to_similar_parts_mapping, load_ba_part_names
from core.data.stickers import load_sticker_parts
from core.data.preprocess import load_wanted_files, load_collection_files, merge_wanted_collection, NOT_FOUND, NamedBytes
from core.parts.images import precompute_location_images, fetch_wanted_part_images
from core.data.colors import load_colors, build_color_lookup, render_color_cell
from core.data.color_similarity import build_color_similarity_matrix, render_color_similarity_slider
from core.auth.security import validate_csv_file, upload_limit_mb
from core.auth.api_keys import load_api_key
from core.data.sets import SetsManager
from core.state.find_wanted_parts import (
    render_missing_parts_by_set, render_set_search_section,
    render_second_location_parts, render_part_detail, render_location_actions, render_missing_parts_export,
    render_direct_set_search_section, render_part_image,
)
from ui.feedback import flash
import os

st.title("🔍 Find Wanted Parts")
st.caption(
    "Upload the parts list of the MOC or set you want to build, choose where to look, "
    "and get a pickup list grouped by storage location. Mark parts as found while collecting them."
)

if not st.session_state.get("authentication_status"):
    st.warning("⚠️ Please login on the first page to access this feature.")
    st.page_link("app_pages/1_Welcome.py", label="Go to Login Page", icon="🔐")
    st.stop()

paths = init_paths()
username = st.session_state.get("username")
user_data_dir = paths.user_data_dir / username
user_collection_dir = paths.get_user_collection_parts_dir(username)
user_uploaded_images_dir = paths.get_user_uploaded_images_dir(username)
progress_manager = ProgressManager(paths.get_user_progress_dir(username))
max_file_size_mb = float(os.getenv("MAX_FILE_SIZE_MB", "1.0"))

WANTED_STORE = "wanted_store"   # [{"name": str, "data": bytes}] – survives page switches


# =====================================================================
# Helpers
# =====================================================================
def wanted_file_objects():
    files = []
    for item in st.session_state.get(WANTED_STORE, []):
        files.append(NamedBytes(item["data"], item["name"]))
    return files


def _bump_pickup_generation():
    st.session_state["pickup_generation"] = st.session_state.get("pickup_generation", 0) + 1


def reset_pickup_state():
    """Forget the generated pickup list (wanted files or collection changed)."""
    _bump_pickup_generation()
    st.session_state["found_counts"] = {}
    st.session_state["set_found_counts"] = {}
    st.session_state["start_processing"] = False
    st.session_state["_session_restored_from_progress"] = False
    st.session_state["_progress_choice_made"] = False
    st.session_state["merged_df"] = None
    st.session_state["merged_source_hash"] = None
    st.session_state["current_progress_filename"] = None
    for key in ("pdf_pickup_bytes", "set_search_results", "set_search_results_b", "rb_images_shown",
                "progress_default_name"):
        st.session_state.pop(key, None)


def set_wanted_store(items):
    st.session_state[WANTED_STORE] = items
    st.session_state["_wanted_file_names"] = sorted(i["name"] for i in items)


def wanted_store_texts():
    out = {}
    for item in st.session_state.get(WANTED_STORE, []):
        out[item["name"]] = item["data"].decode("utf-8", errors="replace")
    return out


def apply_loaded_progress(loaded, filename):
    _bump_pickup_generation()
    for key in ("pdf_pickup_bytes", "set_search_results", "set_search_results_b",
                "rb_images_shown", "progress_default_name"):
        st.session_state.pop(key, None)
    st.session_state["found_counts"] = loaded.get("found_counts", {})
    st.session_state["set_found_counts"] = loaded.get("set_found_counts", {})
    st.session_state["current_progress_filename"] = filename
    contents = loaded.get("wanted_files_content") or {}
    if contents:
        set_wanted_store([{"name": n, "data": t.encode("utf-8")} for n, t in contents.items()])
    else:
        st.session_state["_wanted_file_names"] = loaded.get("wanted_csv_files", [])


# =====================================================================
# Sidebar – saved progress
# =====================================================================
@st.dialog("🗑️ Delete saved progress")
def confirm_delete_progress(filename, name):
    st.markdown(f"Delete the saved progress **{name}**?")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", width="stretch"):
        progress_manager.delete_progress(filename)
        if st.session_state.get("current_progress_filename") == filename:
            st.session_state["current_progress_filename"] = None
        flash(f"Deleted: {name}")
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


with st.sidebar:
    st.markdown("---")
    st.markdown("#### 💾 Saved Progress")

    pickup_active = st.session_state.get("start_processing") and st.session_state.get("merged_df") is not None
    if pickup_active:
        current_filename = st.session_state.get("current_progress_filename")
        if current_filename:
            default_name = Path(current_filename).stem
        else:
            # Generated once per pickup list: a default that changes on every
            # rerun gives the input a new identity and drops the typed name.
            default_name = st.session_state.setdefault(
                "progress_default_name", ProgressManager.generate_default_name()
            )
        with st.form("save_progress_form", border=False):
            progress_name = st.text_input("Progress name", value=default_name, placeholder="Enter progress name...")
            if st.form_submit_button("💾 Save progress", type="primary", width="stretch"):
                try:
                    merged_df_now = st.session_state.get("merged_df")
                    saved_path = progress_manager.save_progress(
                        name=progress_name,
                        found_counts=st.session_state.get("found_counts", {}),
                        set_found_counts=st.session_state.get("set_found_counts", {}),
                        wanted_csv_files=st.session_state.get("_wanted_file_names", []),
                        merged_df_csv=merged_df_now.to_csv(index=False) if merged_df_now is not None else None,
                        locations_index=st.session_state.get("locations_index", {}),
                        wanted_files_content=wanted_store_texts(),
                    )
                    st.session_state["current_progress_filename"] = saved_path.name
                    st.toast(f"✅ Progress saved: {saved_path.stem}")
                except ValueError as e:
                    st.toast(f"❌ {e}", icon="🚫")
    else:
        st.caption("Generate a pickup list to save its progress.")

    all_progress = progress_manager.list_progress_files()
    if all_progress:
        by_file = {pf["filename"]: pf for pf in all_progress}

        def _fmt(fn):
            pf = by_file[fn]
            try:
                when = datetime.fromisoformat(pf.get("last_updated", "")).strftime("%Y-%m-%d %H:%M")
            except (ValueError, TypeError):
                when = ""
            return f"{pf['name']}  ·  {when}" if when else pf["name"]

        chosen = st.selectbox(f"📂 Saved ({len(all_progress)})", list(by_file), format_func=_fmt, key="progress_pick")
        pf = by_file[chosen]
        if pf.get("wanted_csv_files"):
            st.caption("Wanted list: " + ", ".join(pf["wanted_csv_files"]))
        b1, b2, b3 = st.columns(3)
        if b1.button("📂", key="progress_load_btn", help="Load this progress", width="stretch"):
            try:
                loaded = progress_manager.load_progress(chosen)
                apply_loaded_progress(loaded, chosen)
                st.session_state["start_processing"] = True
                st.session_state["_progress_choice_made"] = True
                st.session_state["precompute_done"] = True
                st.session_state["_session_restored_from_progress"] = True
                merged_csv = loaded.get("merged_df_csv")
                st.session_state["merged_df"] = ProgressManager.restore_merged_df(merged_csv) if merged_csv else None
                if loaded.get("locations_index") is not None:
                    st.session_state["locations_index"] = loaded["locations_index"]
                st.session_state["loaded_progress_wanted_files"] = None
                st.session_state["loaded_progress_found_counts"] = None
                st.session_state["loaded_progress_set_found_counts"] = None
                flash(f"Loaded: {pf['name']}")
                st.rerun()
            except json.JSONDecodeError:
                st.toast(f"❌ Corrupted file: {pf['name']}", icon="🚫")
            except FileNotFoundError:
                st.toast(f"❌ File not found: {pf['name']}", icon="🚫")
        def _rename_progress(old_filename, input_key):
            # Runs as on_click callback: the selectbox key can only be changed
            # before the widget is created in the run.
            new_name = st.session_state.get(input_key, "").strip()
            try:
                new_filename = progress_manager.rename_progress(old_filename, new_name)
            except FileExistsError:
                flash(f"Name already exists: {new_name}", "error")
                return
            except (ValueError, FileNotFoundError) as e:
                flash(str(e), "error")
                return
            if st.session_state.get("current_progress_filename") == old_filename:
                st.session_state["current_progress_filename"] = new_filename
            st.session_state["progress_pick"] = new_filename
            flash(f"Renamed to: {new_name}")

        with b2.popover("✏️", help="Rename", width="stretch"):
            rename_key = f"progress_rename_input_{chosen}"
            st.text_input("New name", value=pf["name"], key=rename_key)
            st.button("✅ Rename", key="progress_rename_btn",
                      on_click=_rename_progress, args=(chosen, rename_key))
        if b3.button("🗑️", key="progress_delete_btn", help="Delete", width="stretch"):
            confirm_delete_progress(chosen, pf["name"])


# =====================================================================
# Reference data (all cached)
# =====================================================================
if not paths.has_mapping:
    # Exact matching needs no mapping, so don't block the page: only
    # similar-part suggestions, BA part names and BA images are missing.
    st.warning(
        "⚠️ **No BrickArchitect mapping file yet** — exact matching works, but "
        "similar-part suggestions, part names and BrickArchitect images are "
        "unavailable until an admin runs **My Account → 🔄 Sync latest Parts "
        "from BrickArchitect** once."
    )

custom_mapping_path = paths.resources_dir / "custom_rb_ba_mapping.csv"
ba_mapping = load_ba_mapping(paths.mapping_path, custom_mapping_path)
rb_to_similar = build_rb_to_similar_parts_mapping(paths.mapping_path)
ba_part_names = load_ba_part_names(paths.mapping_path)
colors_df = load_colors(paths.colors_path)
color_lookup = build_color_lookup(colors_df)
color_similarity_matrix = build_color_similarity_matrix(colors_df)
api_key = load_api_key(user_data_dir)

st.markdown("---")

def load_wanted(files):
    """Wanted list with the spare / sticker sheet options applied."""
    df = load_wanted_files(files, st.session_state.get("exclude_spares", False))
    ignored = []
    if st.session_state.get("exclude_stickers", True):
        stickers = load_sticker_parts(paths.resources_dir)
        if stickers:
            mask = df["Part"].astype(str).isin(stickers)
            ignored = sorted(df.loc[mask, "Part"].astype(str).unique())
            df = df[~mask].reset_index(drop=True)
    st.session_state["_ignored_stickers"] = ignored
    return df


# =====================================================================
# 1 + 2: Inputs
# =====================================================================
col1, col2 = st.columns(2, gap="large")

with col1:
    st.markdown("### 1️⃣ Wanted parts")
    nonce = st.session_state.get("wanted_uploader_nonce", 0)
    uploads = st.file_uploader(
        "Upload the parts list(s) of your MOC / set (Rebrickable CSV: Part, Color, Quantity)",
        type=["csv"], max_upload_size=upload_limit_mb(),
        accept_multiple_files=True,
        key=f"wanted_uploader_{nonce}",
    )
    if uploads:
        store = {i["name"]: i for i in st.session_state.get(WANTED_STORE, [])}
        rejected, added = [], 0
        for file in uploads:
            ok, msg = validate_csv_file(file, max_size_mb=max_file_size_mb)
            if not ok:
                rejected.append(f"`{file.name}`: {msg}")
                continue
            try:
                load_wanted_files([file])
            except Exception as e:
                rejected.append(f"`{file.name}`: {e}")
                continue
            store[safe_filename(file.name)] = {"name": safe_filename(file.name), "data": file.getvalue()}
            added += 1
        # Shown until the next upload – a toast is too easy to miss here
        st.session_state["wanted_upload_errors"] = rejected
        if added:
            set_wanted_store(list(store.values()))
            reset_pickup_state()
            flash(f"Added {added} wanted list(s)")
        st.session_state["wanted_uploader_nonce"] = nonce + 1
        st.rerun()

    if st.session_state.get("wanted_upload_errors"):
        errors = st.session_state["wanted_upload_errors"]
        st.error(
            f"❌ {len(errors)} file(s) not added:\n\n" + "\n".join(f"* {e}" for e in errors)
        )
        if st.button("OK", key="dismiss_wanted_errors"):
            st.session_state["wanted_upload_errors"] = []
            st.rerun()

    wanted_files = wanted_file_objects()
    exclude_spares = st.checkbox(
        "Ignore spare parts (*Is Spare* column of Rebrickable set exports)",
        key="exclude_spares", persist_state="session",
        on_change=reset_pickup_state,
    )
    exclude_stickers = st.checkbox(
        "Ignore sticker sheets (Rebrickable category *Stickers*)",
        value=True, key="exclude_stickers", persist_state="session",
        on_change=reset_pickup_state,
    )
    if wanted_files:
        try:
            wanted_preview = load_wanted(wanted_files)
            ignored = st.session_state.get("_ignored_stickers") or []
            if ignored:
                st.caption(f"🏷️ Ignored {len(ignored)} sticker sheet(s): " + ", ".join(f"`{p}`" for p in ignored))
            st.success(
                f"📋 **{len(wanted_preview)}** part/color lines · **{int(wanted_preview['Quantity_wanted'].sum())}** pieces "
                f"from {', '.join(f'`{f.filename}`' for f in wanted_files)}"
            )
        except Exception as e:
            st.error(f"❌ {e}")
            wanted_preview = None
        if st.button("✖ Clear wanted list", key="clear_wanted"):
            set_wanted_store([])
            reset_pickup_state()
            st.rerun()
    elif st.session_state.get("_session_restored_from_progress") and st.session_state.get("_wanted_file_names"):
        st.info("📋 Progress loaded — based on: " + ", ".join(f"`{f}`" for f in st.session_state["_wanted_file_names"]))

with col2:
    st.markdown("### 2️⃣ Your parts collection")
    if st.session_state.get("search_mode") == "B":
        st.caption("ℹ️ Not used with **📦 Owned sets only** (step 3) – only your sets are searched.")
    collection_csvs = sorted(user_collection_dir.glob("*.csv"))
    names = [f.name for f in collection_csvs]
    if "collection_files_selected" in st.session_state:
        st.session_state["collection_files_selected"] = [n for n in st.session_state["collection_files_selected"] if n in names]
    if names:
        selected_names = st.multiselect(
            f"Parts lists to search ({len(names)} available)",
            options=names,
            default=names,
            key="collection_files_selected",
            persist_state="session",
            # Inside a column Streamlit keeps chips on one horizontally scrolling
            # row by default; wrap so every selected list stays visible.
            wrap=True,
            help="Uploaded on the My Parts & Sets page. Deselect lists you don't want to search in.",
        )
    else:
        selected_names = []
        st.info("📭 No parts lists yet. Upload them on the **My Parts & Sets** page.")
        st.page_link("app_pages/4_My_Parts_and_Sets.py", label="Go to My Parts & Sets", icon="🧱")
    with st.expander("➕ Use an extra parts list just for this search (not saved)"):
        extra_uploads = st.file_uploader(
            "Upload Collection CSVs", type=["csv"], max_upload_size=upload_limit_mb(), accept_multiple_files=True, key="collection_uploader",
        )

selected_files = [f for f in collection_csvs if f.name in set(selected_names)]
collection_files_stream = []
collection_file_paths = []
for f in selected_files:
    buf = BytesIO(f.read_bytes())
    buf.name = str(f)
    collection_files_stream.append(buf)
    collection_file_paths.append(f)
for file in extra_uploads or []:
    ok, msg = validate_csv_file(file, max_size_mb=max_file_size_mb)
    if ok:
        collection_files_stream.append(file)
        collection_file_paths.append(file)
    else:
        st.error(f"❌ {file.name}: {msg}")

st.markdown("---")

# =====================================================================
# 3: Search mode
# =====================================================================
st.markdown("### 3️⃣ Where to look")
MODES = {
    "A": "🏷️ Parts collection first, then owned sets",
    "B": "📦 Owned sets only",
}
search_mode = st.segmented_control(
    "Search mode", options=list(MODES), format_func=MODES.get, default="A", required=True,
    key="search_mode", persist_state="session", label_visibility="collapsed",
) or "A"


def _reference_data_stamp():
    """Mapping/custom-mapping/colours versions: an admin sync or colours
    re-download must invalidate precomputed images and the merged list."""
    return ":".join(str(file_mtime_ns(p)) for p in (
        paths.mapping_path, custom_mapping_path, paths.colors_path))


def _collection_hash():
    h = hashlib.md5()
    h.update(_reference_data_stamp().encode())
    h.update(b"api-key" if api_key else b"no-api-key")
    for f in collection_file_paths:
        if isinstance(f, Path):
            stat = f.stat()
            h.update(f"{f.name}:{stat.st_size}:{stat.st_mtime_ns}".encode())
        else:
            h.update(f"{f.name}:{f.size}".encode())
    return h.hexdigest()


def _show_image_stats(stats, label):
    if not stats:
        return
    msgs = []
    if stats.get("ba_downloaded"):
        msgs.append(f"📥 {stats['ba_downloaded']} {label} image(s) from BrickArchitect")
    if stats.get("rb_downloaded"):
        msgs.append(f"🎉 {stats['rb_downloaded']} from Rebrickable")
    if msgs:
        st.caption(" · ".join(msgs))
    if stats.get("rb_rate_limit_errors"):
        st.warning(
            f"⚠️ Rebrickable rate limit reached ({stats['rb_rate_limit_errors']} image(s) skipped). "
            "They are retried automatically on a later run."
        )


# =====================================================================
# Location card (fragment)
# =====================================================================
def _sync_found_from_widgets(loc_df):
    """Copy number_input values into found_counts before computing statuses."""
    found = st.session_state.setdefault("found_counts", {})
    for row_idx, row in loc_df.iterrows():
        wk = found_input_key(st.session_state.get("pickup_generation", 0),
                             row["Part"], row["Color"], row["Location"], row_idx)
        if wk in st.session_state:
            found[(str(row["Part"]), str(row["Color"]), str(row["Location"]))] = int(st.session_state[wk] or 0)


def _toggle_open(open_key):
    st.session_state[open_key] = not st.session_state.get(open_key, False)


@st.fragment
def location_card(location, loc_df, second_loc_rows, imgs):
    _sync_found_from_widgets(loc_df)
    found_map = st.session_state.get("found_counts", {})
    lines = len(loc_df)
    wanted_here = int(allocated_wanted(loc_df).sum()) if lines else 0
    found_here = sum(
        min(found_map.get((str(r.Part), str(r.Color), str(r.Location)), 0), int(r.Quantity_wanted))
        for r in loc_df.itertuples()
    )
    available_lines = int(((loc_df["Quantity_have"] + loc_df["Quantity_similar"]) > 0).sum()) if lines else 0

    if lines == 0 and second_loc_rows:
        status = f"📌 {len(second_loc_rows)} part(s) from other locations"
    elif lines and found_here >= wanted_here:
        status = "✅ all found"
    elif location == NOT_FOUND:
        status = f"{lines} part(s) not in your collection"
    else:
        status = f"{found_here}/{wanted_here} found · {available_lines}/{lines} lines available"

    # The label contains the live status, which gives the expander a new
    # identity when it changes; remember "open" ourselves so the card stays open.
    open_key = f"loc_open_{short_key(location)}"
    exp = st.expander(
        f"📦 **{location}** — {status}",
        expanded=st.session_state.get(open_key, False),
        key=f"loc_{short_key(location, status)}",
        on_change=_toggle_open, args=(open_key,),
    )
    with exp:
        if not (exp.open or st.session_state.get(open_key, False)):
            return
        if imgs:
            st.caption("Stored here (sample images):")
            st.image(imgs[:40], width=50)
        if location != NOT_FOUND:
            alternative_colors = render_color_similarity_slider(
                location, loc_df, st.session_state.get("collection_df"), color_similarity_matrix
            ) if st.session_state.get("collection_df") is not None else {}
        else:
            alternative_colors = {}
        for part_num, part_group in loc_df.groupby("Part", sort=False):
            render_part_detail(part_num, part_group, location, alternative_colors, color_lookup, user_uploaded_images_dir)
        render_second_location_parts(location, second_loc_rows, color_lookup)
        if lines:
            render_location_actions(location, loc_df)


@st.fragment
def summary_fragment(merged, set_search_results):
    hdr, btn = st.columns([4, 1])
    with btn:
        st.button("🔄 Refresh", key="refresh_summary", help="Update after marking parts as found", width="stretch")
    found_map = st.session_state.get("found_counts", {})
    merged = merged.copy()
    merged["Found"] = [
        found_map.get(k, 0)
        for k in zip(merged["Part"].astype(str), merged["Color"].astype(str), merged["Location"].astype(str))
    ]
    render_summary_table(merged, set_search_results, st.session_state.get("set_found_counts", {}), color_lookup)


def merged_with_found_csv(merged):
    """CSV built when the download button is clicked (current found counts)."""
    def _build():
        found_map = st.session_state.get("found_counts", {})
        out = merged.copy()
        out["Found"] = [
            found_map.get(k, 0)
            for k in zip(out["Part"].astype(str), out["Color"].astype(str), out["Location"].astype(str))
        ]
        out["Complete"] = out["Found"] >= out["Quantity_wanted"]
        return out.to_csv(index=False).encode("utf-8")
    return _build


# =====================================================================
# MODE A: Parts collection, then sets
# =====================================================================
if search_mode == "A":
    restored = bool(
        st.session_state.get("start_processing")
        and st.session_state.get("_progress_choice_made")
        and st.session_state.get("_session_restored_from_progress", False)
    )

    current_hash = _collection_hash()
    if not restored and st.session_state.get("start_processing") and st.session_state.get("pickup_collection_hash") not in (None, current_hash):
        # Selected parts lists changed since the pickup list was generated
        reset_pickup_state()
        st.info("ℹ️ The selected parts lists changed — generate the pickup list again.")

    if not collection_files_stream and not restored:
        st.info("📤 Select at least one parts list (or upload one on **My Parts & Sets**) to search your collection.")
    elif not wanted_files and not restored:
        st.info("📤 Upload the wanted parts list of your MOC above to start.")
    elif not restored:
        precompute_needed = (
            st.session_state.get("collection_hash") != current_hash
            or not st.session_state.get("precompute_done", False)
            or st.session_state.get("collection_df") is None
        )
        label = "🚀 Generate pickup list" if not st.session_state.get("start_processing") else "🔄 Regenerate pickup list"
        st.caption(
            f"Searching **{len(collection_files_stream)}** parts list(s). "
            + ("The first run downloads part images for your collection and may take a minute." if precompute_needed else "")
        )
        if st.button(label, key="generate_button", type="primary"):
            with st.status("Preparing your pickup list…", expanded=True) as status:
                if precompute_needed:
                    status.write("📂 Loading collection and part images…")
                    progress_bar = st.progress(0.0)

                    def update_progress(current, total, item, state):
                        progress_bar.progress(min(1.0, current / total) if total else 0.0)

                    try:
                        collection = load_collection_files(collection_files_stream)
                        collection_bytes = collection.to_csv(index=False).encode("utf-8")
                        images_index, part_images_map, stats = precompute_location_images(
                            collection_bytes, ba_mapping, paths.cache_images,
                            user_uploaded_dir=user_uploaded_images_dir,
                            progress_callback=update_progress,
                            cache_rb_dir=paths.cache_images_rb,
                            api_key=api_key, user_data_dir=user_data_dir,
                        )
                    except Exception as e:
                        status.update(label="Could not load the collection", state="error")
                        st.error(f"❌ {e}")
                        st.stop()
                    st.session_state["locations_index"] = images_index
                    st.session_state["part_images_map"] = part_images_map
                    st.session_state["collection_df"] = collection
                    st.session_state["collection_bytes"] = collection_bytes
                    st.session_state["collection_hash"] = current_hash
                    st.session_state["precompute_done"] = True
                    st.session_state["precompute_stats_page4"] = stats
                status.write("🧩 Matching wanted parts with your collection…")
                st.session_state["start_processing"] = True
                st.session_state["_progress_choice_made"] = False
                st.session_state["_session_restored_from_progress"] = False
                st.session_state["pickup_collection_hash"] = current_hash
                st.session_state.pop("rb_images_shown", None)
                st.session_state.pop("pdf_pickup_bytes", None)
                status.update(label="Pickup list ready", state="complete", expanded=False)
            st.rerun()
        _show_image_stats(st.session_state.get("precompute_stats_page4"), "collection")
    else:
        name = st.session_state.get("current_progress_filename")
        st.info(f"📂 Showing saved progress **{Path(name).stem if name else ''}**. Upload/clear the wanted list to start a new one.")

    if st.session_state.get("start_processing"):
        current_wanted_names = sorted(st.session_state.get("_wanted_file_names", []))

        # Offer matching saved progress once per generated list
        if not st.session_state.get("_progress_choice_made"):
            matching = progress_manager.find_matching_progress(current_wanted_names) if current_wanted_names else []
            if matching:
                with st.container(border=True):
                    st.markdown("#### 📂 Saved progress found for this wanted list")
                    options = ["🆕 Start from zero"] + [f"📂 {m['name']}" for m in matching]
                    choice = st.radio("Continue a saved progress or start fresh?", options=options, key="progress_choice_radio")
                    if st.button("✅ Continue", key="progress_choice_confirm", type="primary"):
                        if choice == options[0]:
                            _bump_pickup_generation()
                            st.session_state["found_counts"] = {}
                            st.session_state["set_found_counts"] = {}
                            st.session_state["current_progress_filename"] = None
                        else:
                            sel = choice.replace("📂 ", "", 1)
                            for m in matching:
                                if m["name"] == sel:
                                    try:
                                        apply_loaded_progress(progress_manager.load_progress(m["filename"]), m["filename"])
                                    except (json.JSONDecodeError, FileNotFoundError) as e:
                                        st.error(f"❌ Could not load progress: {e}")
                                    break
                        st.session_state["_progress_choice_made"] = True
                        st.rerun()
                st.stop()
            st.session_state["_progress_choice_made"] = True

        # Build (or reuse) the merged pickup data
        if restored and st.session_state.get("merged_df") is not None:
            merged = st.session_state["merged_df"]
            if "BA_part_name" not in merged.columns:
                merged["BA_part_name"] = merged["Part"].astype(str).map(ba_part_names).fillna("")
        elif restored:
            st.warning(
                "⚠️ This progress file was saved with an older version and doesn't contain the full parts list. "
                "Re-upload the wanted list, generate the pickup list and save again."
            )
            st.stop()
        else:
            collection = st.session_state.get("collection_df")
            if collection is None:
                st.session_state["start_processing"] = False
                st.rerun()
            try:
                wanted = load_wanted(wanted_files)
            except Exception as e:
                st.error(f"Error parsing the wanted list: {e}")
                st.stop()
            src_hash = hashlib.md5(
                pd.util.hash_pandas_object(wanted).values.tobytes()
                + pd.util.hash_pandas_object(collection).values.tobytes()
                + _reference_data_stamp().encode()
            ).hexdigest()
            if st.session_state.get("merged_df") is None or st.session_state.get("merged_source_hash") != src_hash:
                with st.spinner("Matching wanted parts with your collection..."):
                    merged = merge_wanted_collection(wanted, collection, rb_to_similar).copy()
                    merged["BA_part_name"] = merged["Part"].astype(str).map(ba_part_names).fillna("")
                    st.session_state["merged_df"] = merged
                    st.session_state["merged_source_hash"] = src_hash
            merged = st.session_state["merged_df"]

        # Images for wanted parts that are not in the collection
        wanted_images_map, wanted_stats = fetch_wanted_part_images(
            merged.to_csv(index=False).encode("utf-8"), ba_mapping, paths.cache_images,
            user_uploaded_dir=user_uploaded_images_dir,
            cache_rb_dir=paths.cache_images_rb, api_key=api_key,
            user_data_dir=user_data_dir,
        )
        _show_image_stats(wanted_stats, "wanted part")
        st.session_state["part_images_map"] = {**st.session_state.get("part_images_map", {}), **wanted_images_map}

        # Second locations (Notes column)
        second_loc_by_location = {}
        sl = merged[merged["Second_location"].astype(str).str.strip() != ""]
        for _, row in sl.iterrows():
            second_loc_by_location.setdefault(str(row["Second_location"]).strip(), []).append(row)

        locations = list(dict.fromkeys(merged["Location"].tolist()))
        for sl_loc in second_loc_by_location:
            if sl_loc not in locations:
                locations.append(sl_loc)
        # Real locations first (sorted), "not found" last
        locations = sorted([l for l in locations if l != NOT_FOUND]) + ([NOT_FOUND] if NOT_FOUND in locations else [])

        st.markdown("### 🧩 Pickup list by location")
        st.caption("Open a location, collect the parts and enter how many you found. Cards update instantly.")
        groups = {loc: df for loc, df in merged.groupby("Location", sort=False)}
        empty = merged.iloc[0:0]
        locations_index = st.session_state.get("locations_index", {})
        for location in locations:
            location_card(location, groups.get(location, empty), second_loc_by_location.get(location, []),
                          locations_index.get(location, []))

        # Downloads
        st.markdown("#### ⬇️ Export")
        dl1, dl2, dl3 = st.columns(3)
        with dl1:
            st.download_button(
                "💾 Pickup list CSV (with found counts)", merged_with_found_csv(merged),
                "lego_wanted_with_location.csv", mime="text/csv", type="primary", width="stretch",
                on_click="ignore",
            )
        with dl2:
            if st.button("📄 Generate PDF pickup list", key="gen_pdf_btn", width="stretch"):
                with st.spinner("Generating PDF..."):
                    from core.export.pdf_pickup_list import generate_pickup_list_pdf
                    st.session_state["pdf_pickup_bytes"] = generate_pickup_list_pdf(
                        merged_df=merged,
                        color_lookup=color_lookup,
                        part_images_map=st.session_state.get("part_images_map", {}),
                        ba_part_names=ba_part_names,
                        second_loc_by_location=second_loc_by_location,
                        locations_index=locations_index,
                        wanted_file_names=st.session_state.get("_wanted_file_names", []),
                        collection_file_names=[Path(getattr(f, "name", str(f))).name for f in collection_file_paths],
                    )
        with dl3:
            if st.session_state.get("pdf_pickup_bytes"):
                st.download_button(
                    "⬇️ Download PDF", st.session_state["pdf_pickup_bytes"], "lego_pickup_list.pdf",
                    mime="application/pdf", key="download_pdf_btn", type="primary", width="stretch",
                    on_click="ignore",
                )

        render_missing_parts_export(merged)

        # Search missing parts in owned sets
        sets_manager = SetsManager(user_data_dir, paths.cache_set_inventories)
        try:
            render_set_search_section(merged, sets_manager, color_lookup)
        except Exception as e:
            st.error(f"❌ Set search failed: {e}")
        set_search_results = st.session_state.get("set_search_results", {})
        if set_search_results:
            render_missing_parts_by_set(
                set_search_results, merged, st.session_state.get("part_images_map", {}), ba_part_names, color_lookup
            )

        st.markdown("---")
        summary_fragment(merged, set_search_results)


# =====================================================================
# MODE B: Owned sets only
# =====================================================================
else:
    if not wanted_files:
        st.info("📤 Upload the wanted parts list of your MOC above to search your owned sets.")
    else:
        sets_manager = SetsManager(user_data_dir, paths.cache_set_inventories)
        try:
            wanted = load_wanted(wanted_files).copy()
        except Exception as e:
            st.error(f"❌ {e}")
            st.stop()
        wanted["BA_part_name"] = wanted["Part"].astype(str).map(ba_part_names).fillna("")

        def _cname(color_id):
            try:
                return color_lookup.get(int(color_id), {}).get("name", str(color_id))
            except (ValueError, TypeError):
                return str(color_id)

        wanted["_color_name"] = wanted["Color"].map(_cname)
        unique_wanted = list(dict.fromkeys(zip(wanted["Part"].astype(str), wanted["_color_name"])))
        st.markdown(f"**{len(unique_wanted)} wanted part/color combination(s)** to search for in your sets.")

        render_direct_set_search_section(unique_wanted, sets_manager)

        set_search_results_b = st.session_state.get("set_search_results_b", {})
        if set_search_results_b:
            wanted_images_map, _ = fetch_wanted_part_images(
                wanted.to_csv(index=False).encode("utf-8"), ba_mapping, paths.cache_images,
                user_uploaded_dir=user_uploaded_images_dir,
                cache_rb_dir=paths.cache_images_rb, api_key=api_key,
                user_data_dir=user_data_dir,
            )
            st.session_state["part_images_map"] = wanted_images_map

            merged_b = wanted.drop(columns=["_color_name"]).copy()
            merged_b["Location"] = NOT_FOUND
            merged_b["Quantity_have"] = 0
            merged_b["Quantity_similar"] = 0
            merged_b["Available"] = False
            merged_b["Found"] = 0
            merged_b["Complete"] = False
            merged_b["Second_location"] = ""

            render_missing_parts_by_set(
                set_search_results_b, merged_b, wanted_images_map, ba_part_names, color_lookup
            )

            found_in_sets = set(set_search_results_b.keys())
            not_found_df = wanted[[(p, c) not in found_in_sets for p, c in zip(wanted["Part"].astype(str), wanted["_color_name"])]]
            if not not_found_df.empty:
                with st.expander(f"❌ Not found in any selected set ({len(not_found_df)} part(s))", expanded=False):
                    for _, row in not_found_df.iterrows():
                        part_num = str(row["Part"])
                        qty_wanted = int(row["Quantity_wanted"])
                        img_url = wanted_images_map.get(part_num, "")
                        left, right = st.columns([1, 4])
                        with left:
                            st.markdown(f"##### **{part_num}**")
                            if row["BA_part_name"]:
                                st.markdown(row["BA_part_name"])
                            render_part_image(part_num, img_url, "notfound_b", width=80,
                                              cache_rb_dir=paths.cache_images_rb, api_key=api_key or "",
                                              upload_dir=user_uploaded_images_dir)
                        with right:
                            cols = st.columns([2.5, 1])
                            cols[0].markdown(render_color_cell(row["Color"], color_lookup), unsafe_allow_html=True)
                            cols[1].markdown(f"Wanted: **{qty_wanted}**")
                        st.markdown("---")
                export_df = not_found_df[["Part", "Color", "Quantity_wanted"]].rename(columns={"Quantity_wanted": "Quantity"})
                st.download_button(
                    "📥 Export Missing Parts (Rebrickable Format)",
                    export_df.to_csv(index=False).encode("utf-8"), "missing_parts_rebrickable.csv",
                    type="primary", on_click="ignore",
                )

            st.markdown("---")
            render_summary_table(merged_b, set_search_results_b, st.session_state.get("set_found_counts", {}), color_lookup)
