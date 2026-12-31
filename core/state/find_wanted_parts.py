"""
Helper functions for Find Wanted Parts page.

This module contains reusable functions for set search integration
that can be imported and tested independently.
"""

import re
import pandas as pd
from typing import List, Tuple, Dict


_PR_PAT_PATTERN = re.compile(r'(pr|pat)\d+', re.IGNORECASE)


def _current_api_key():
    """Rebrickable API key of the logged-in user (read once per script run)."""
    import streamlit as st
    from core.infrastructure.paths import init_paths
    from core.auth.api_keys import load_api_key
    username = st.session_state.get("username")
    if not username:
        return None
    return load_api_key(init_paths().user_data_dir / username)


def _cache_rb_dir():
    from core.infrastructure.paths import init_paths
    return init_paths().cache_images_rb


def _color_name(color_id, color_lookup) -> str:
    try:
        return color_lookup.get(int(color_id), {}).get("name", str(color_id))
    except (TypeError, ValueError):
        return str(color_id)


def missing_quantities(merged_df: pd.DataFrame) -> Dict[Tuple[str, str], int]:
    """
    Missing quantity per (part, color_id) over all locations:
    wanted - (exact + similar parts available in the collection), >= 0.
    """
    if merged_df is None or merged_df.empty:
        return {}
    df = merged_df.copy()
    df["_part"] = df["Part"].astype(str)
    df["_color"] = df["Color"].astype(str)
    have = df.get("Quantity_have", 0)
    similar = df.get("Quantity_similar", 0)
    df["_avail"] = pd.to_numeric(have, errors="coerce").fillna(0) + pd.to_numeric(similar, errors="coerce").fillna(0)
    grouped = df.groupby(["_part", "_color"]).agg(wanted=("Quantity_wanted", "max"), avail=("_avail", "sum"))
    return {
        key: int(max(0, row.wanted - row.avail))
        for key, row in grouped.iterrows()
    }


def select_sets_widget(sets_list: list, key: str, label: str = "Sets to search") -> list:
    """
    One multiselect for all sets that have an inventory (replaces one
    checkbox per set). The selection is kept for the whole session.
    """
    import streamlit as st
    fetched = [s for s in sets_list if s.get("inventory_fetched", False)]
    if not fetched:
        return []
    options = [s["set_number"] for s in fetched]
    names = {s["set_number"]: f"{s['set_number']} – {s.get('set_name') or ''} ({s.get('part_count', 0)} parts)" for s in fetched}
    sources = sorted({s.get("source_csv", "") for s in fetched})
    col_src, col_btn = st.columns([3, 1])
    with col_src:
        src = st.selectbox("Quick select a source group", ["—"] + sources, key=f"{key}_src")
    with col_btn:
        st.write("")
        if st.button("➕ Add group", key=f"{key}_add_src", disabled=src == "—", width="stretch"):
            current = list(st.session_state.get(key, []))
            for s in fetched:
                if s.get("source_csv") == src and s["set_number"] not in current:
                    current.append(s["set_number"])
            st.session_state[key] = current
            st.rerun()
    if key in st.session_state:
        st.session_state[key] = [n for n in st.session_state[key] if n in names]
    return st.multiselect(
        label, options=options, format_func=lambda n: names.get(n, n), key=key,
        placeholder="Choose sets (or use “Select all”)", persist_state="session", wrap=True,
    )


def has_pr_or_pat_suffix(part_num: str) -> bool:
    """Check if a part number contains a pr{number} or pat{number} suffix."""
    return bool(_PR_PAT_PATTERN.search(str(part_num)))


def render_rb_image_button(part_num: str, context_key: str, cache_rb_dir, api_key: str = None,
                           only_printed: bool = True, label: str = "🔍 See RB image") -> bool:
    """
    Show the Rebrickable image of a part on request.

    Shows the image right away if it is already in the shared RB image cache
    (no API call), otherwise a button that fetches it (one rate-limited API
    call). The result persists across card collapse/expand via
    session_state["rb_images_shown"].

    Args:
        part_num: The RB part number
        context_key: A unique context string to differentiate same part in different sections
        cache_rb_dir: Path to Rebrickable image cache directory
        api_key: Rebrickable API key
        only_printed: Only render for printed/patterned parts (pr/pat suffix)
        label: Button label

    Returns:
        True if an RB image is displayed.
    """
    import streamlit as st
    from pathlib import Path
    from core.parts.images import fetch_rb_image_on_demand
    from core.infrastructure.paths import safe_filename

    if only_printed and not has_pr_or_pat_suffix(part_num):
        return False

    shown = st.session_state.setdefault("rb_images_shown", {})
    state_key = f"rb_{part_num}_{context_key}"

    if state_key in shown:
        rb_path = shown[state_key]
        if rb_path:
            st.image(rb_path, width=100, caption="RB image")
            return True
        st.caption("⚠️ No image on Rebrickable")
        return False

    cached = Path(cache_rb_dir) / safe_filename(f"{part_num}.png") if cache_rb_dir else None
    if cached is not None and cached.exists():
        st.image(str(cached), width=100, caption="RB image")
        return True

    if not api_key:
        st.caption("Save a Rebrickable API key (👤 My Account) to look up the image on Rebrickable.")
        return False

    if st.button(label, key=f"btn_rb_{part_num}_{context_key}", type="secondary"):
        shown[state_key] = fetch_rb_image_on_demand(str(part_num), cache_rb_dir, api_key)
        _rerun_here()
    return False


def _known_rb_image(part_num: str, context_key: str, cache_rb_dir):
    """RB image already fetched in this session or in the shared cache (no API call)."""
    import streamlit as st
    from pathlib import Path
    from core.infrastructure.paths import safe_filename

    path = st.session_state.get("rb_images_shown", {}).get(f"rb_{part_num}_{context_key}")
    if path:
        return path
    if cache_rb_dir:
        cached = Path(cache_rb_dir) / safe_filename(f"{part_num}.png")
        if cached.exists():
            return str(cached)
    return None


def render_part_image(part_num: str, img_url: str, context_key: str, width: int = 100,
                      cache_rb_dir=None, api_key=None, upload_dir=None) -> None:
    """
    Image of a part with the same fallbacks everywhere:

    * image found (BrickArchitect / custom / RB cache) → show it; printed parts
      also get "See RB image" (the BA image is generic, without print);
    * no image → RB image from the cache or a "Get RB image" button
      (hint to save an API key if there is none), plus an optional custom
      image upload when ``upload_dir`` is given.
    """
    import streamlit as st

    part_num = str(part_num)
    from pathlib import Path
    # Images from the RB cache already show the print: no "See RB image" needed
    if img_url and (not has_pr_or_pat_suffix(part_num) or Path(img_url).parent.name == "images_rb"):
        st.image(img_url, width=width)
        return
    # Only resolved when an RB lookup may be needed (reads the key file)
    if cache_rb_dir is None:
        cache_rb_dir = _cache_rb_dir()
    if api_key is None:
        api_key = _current_api_key()

    if img_url:  # printed part: generic BA image + its RB image on request
        c_ba, c_rb = st.columns(2)
        with c_ba:
            st.image(img_url, width=80)
        with c_rb:
            render_rb_image_button(part_num, context_key, cache_rb_dir, api_key)
        return

    known = _known_rb_image(part_num, context_key, cache_rb_dir)
    if known:
        st.image(known, width=width, caption="RB image")
        return
    st.text("🚫 No image")
    render_rb_image_button(part_num, context_key, cache_rb_dir, api_key,
                           only_printed=False, label="🔍 Get RB image")
    if upload_dir is not None:
        _render_custom_image_upload(part_num, context_key, upload_dir)


def _render_custom_image_upload(part_num: str, context_key: str, upload_dir) -> None:
    """Small uploader to store a custom image for a part without image."""
    import streamlit as st
    from core.parts.images import save_user_uploaded_image, _fetch_images_for_parts
    from core.infrastructure.paths import safe_filename
    from core.infrastructure.session import short_key

    uploaded_file = st.file_uploader(
        "Upload image", type=["png", "jpg", "jpeg"],
        key=short_key("upload", part_num, context_key),
        label_visibility="collapsed",
        help=f"Upload a custom image for part {part_num}",
    )
    if uploaded_file is None:
        return
    if save_user_uploaded_image(uploaded_file, part_num, upload_dir):
        _fetch_images_for_parts.clear()
        ext = uploaded_file.name.rsplit(".", 1)[-1].lower().replace("jpeg", "jpg")
        saved = upload_dir / safe_filename(f"{part_num}.{ext if ext in ('png', 'jpg') else 'png'}")
        st.session_state.setdefault("part_images_map", {})[part_num] = str(saved)
        st.toast("✅ Image saved")
        _rerun_here()
    else:
        st.error("❌ Failed to save image")


def get_unfound_parts(merged_df: pd.DataFrame, color_lookup: Dict = None) -> List[Tuple[str, str]]:
    """
    Parts (part, color_name) whose total availability over all locations
    (exact + similar) is below the wanted quantity.
    """
    result = []
    for (part, color), missing in missing_quantities(merged_df).items():
        if missing > 0:
            name = _color_name(color, color_lookup) if color_lookup is not None else str(color)
            result.append((part, name))
    return list(dict.fromkeys(result))


def render_missing_parts_by_set(set_results: Dict, merged_df: pd.DataFrame,
                                part_images_map: Dict, ba_part_names: Dict,
                                color_lookup: Dict) -> None:
    """
    Render missing parts grouped by set, with color/missing/available/found columns
    matching the location-based layout.
    """
    import streamlit as st
    from core.data.colors import render_color_cell
    from core.infrastructure.session import short_key

    if not set_results:
        return

    st.markdown("---")
    st.markdown("### 📦 Missing Parts Found in Owned Sets")
    st.markdown("Parts from your wanted list that can be found in your owned sets:")

    # Build reverse color lookup: color_name -> color_id
    color_name_to_id = {}
    for color_id, color_info in color_lookup.items():
        color_name = color_info.get("name", "")
        if color_name:
            color_name_to_id[color_name] = color_id

    # Initialize set_found_counts in session state
    if "set_found_counts" not in st.session_state:
        st.session_state["set_found_counts"] = {}

    missing_by_part = missing_quantities(merged_df)
    api_key = _current_api_key()
    cache_rb_dir = _cache_rb_dir()

    # Reorganize results by set
    sets_dict = {}
    for (part_num, color_name), locations in set_results.items():
        for location_info in locations:
            set_number = location_info["set_number"]
            set_name = location_info["set_name"]
            set_key = f"{set_number} - {set_name}"

            if set_key not in sets_dict:
                sets_dict[set_key] = []

            color_id = color_name_to_id.get(color_name)

            qty_missing = missing_by_part.get((str(part_num), str(color_id)), 0) if color_id is not None else 0

            sets_dict[set_key].append({
                "part_num": part_num,
                "color_name": color_name,
                "color_id": color_id,
                "quantity": location_info["quantity"],
                "qty_missing": qty_missing,
                "is_spare": location_info.get("is_spare", False)
            })

    # Deduplicate parts within each set (same part+color: sum quantities)
    for set_key in sets_dict:
        seen = {}
        for entry in sets_dict[set_key]:
            dedup_key = (entry["part_num"], entry["color_name"])
            if dedup_key in seen:
                seen[dedup_key]["quantity"] += entry["quantity"]
            else:
                seen[dedup_key] = entry.copy()
        sets_dict[set_key] = list(seen.values())

    # Display each set with its parts (layout matching location cards)
    expand_all = len(sets_dict) <= 3
    for set_key, parts_list in sorted(sets_dict.items()):
        with st.expander(f"📦 {set_key} ({len(parts_list)} part type(s))", expanded=expand_all):
            for part_info in parts_list:
                part_num = part_info["part_num"]
                color_name = part_info["color_name"]
                color_id = part_info["color_id"]
                quantity = part_info["quantity"]
                qty_missing = part_info["qty_missing"]
                is_spare = part_info["is_spare"]

                img_url = part_images_map.get(str(part_num), "")
                ba_name = ba_part_names.get(str(part_num), "")

                left, right = st.columns([1, 4])

                with left:
                    st.markdown(f"##### **{part_num}**")
                    if ba_name:
                        st.markdown(f"{ba_name}")
                    render_part_image(str(part_num), img_url, f"set_{set_key}",
                                      cache_rb_dir=cache_rb_dir, api_key=api_key or "")

                with right:
                    # Header row matching location card style
                    header = st.columns([2.5, 1, 1, 2])
                    header[0].markdown("**Color**")
                    header[1].markdown("**Missing**")
                    header[2].markdown("**Available**")
                    header[3].markdown("**Found**")

                    # Color cell
                    if color_id is not None:
                        color_html = render_color_cell(color_id, color_lookup)
                    else:
                        import html as _html
                        color_html = f"<span>{_html.escape(str(color_name))}</span>"

                    # Available display with status indicator
                    available_in_set = min(quantity, qty_missing)
                    if available_in_set >= qty_missing:
                        available_display = f"✅ {available_in_set}"
                    else:
                        available_display = f"⚠️ {available_in_set}"

                    if is_spare:
                        available_display += " *(spare)*"

                    # Found input
                    found_key = (part_num, color_name, set_key)
                    current_found = st.session_state.get("set_found_counts", {}).get(found_key, 0)
                    max_found = min(quantity, qty_missing)

                    cols = st.columns([2.5, 1, 1, 2])
                    cols[0].markdown(color_html, unsafe_allow_html=True)
                    cols[1].markdown(f"{qty_missing}")
                    cols[2].markdown(available_display)

                    widget_key = short_key("set_found", st.session_state.get("pickup_generation", 0), part_num, color_name, set_key)
                    max_allowed = max(max_found, 1)
                    current_found = min(int(current_found), max_allowed)
                    if widget_key in st.session_state and st.session_state[widget_key] > max_allowed:
                        st.session_state[widget_key] = max_allowed
                    _kwargs = dict(label=" ", min_value=0, max_value=max_allowed, step=1,
                                   key=widget_key, label_visibility="collapsed")
                    if widget_key not in st.session_state:
                        _kwargs["value"] = current_found
                    new_found = cols[3].number_input(**_kwargs)
                    if int(new_found) != int(current_found):
                        if "set_found_counts" not in st.session_state:
                            st.session_state["set_found_counts"] = {}
                        st.session_state["set_found_counts"][found_key] = int(new_found)

                    target = max(max_found, 0)
                    complete = target > 0 and new_found >= target
                    cols[3].markdown(
                        f"✅ Found all ({new_found}/{target})"
                        if complete
                        else f"**Found:** {new_found}/{target}"
                    )

                st.markdown("---")



def _all_sets(sets_manager) -> list:
    import streamlit as st
    if st.session_state.get("sets_data_loaded", False) and st.session_state.get("sets_metadata") is not None:
        return st.session_state["sets_metadata"]
    return sets_manager.load_sets_metadata()


def render_set_search_section(merged_df: pd.DataFrame, sets_manager, color_lookup: Dict) -> None:
    """
    Search the parts that are missing / insufficient in the loose parts
    collection inside the user's owned sets (Alternative A).
    """
    import streamlit as st

    unfound_parts = get_unfound_parts(merged_df, color_lookup)
    if not unfound_parts:
        return

    st.markdown("---")
    st.markdown("### 📦 Search Missing Parts in Owned Sets")

    all_sets = _all_sets(sets_manager)
    if not any(s.get("inventory_fetched", False) for s in all_sets):
        st.info("📭 No set inventories available. Add sets and retrieve inventories on the **My Parts & Sets** page.")
        return

    st.markdown(f"**{len(unfound_parts)} part/color combination(s)** are missing or insufficient in your loose parts.")
    with st.expander("🔍 Choose sets and search", expanded=bool(st.session_state.get("set_search_results"))):
        selected = select_sets_widget(all_sets, key="selected_sets_for_search")
        c1, c2 = st.columns([1, 1])
        if c1.button(f"🔍 Search {len(selected)} set(s)", key="search_sets_btn", type="primary", disabled=not selected):
            with st.spinner(f"Searching {len(selected)} set(s)..."):
                set_results = sets_manager.search_parts(
                    unfound_parts,
                    selected_sets=list(selected),
                    inventories_cache=st.session_state.get("sets_inventories_cache", {}),
                )
            st.session_state["set_search_results"] = set_results or {}
            if set_results:
                st.toast(f"✅ Found {len(set_results)} part/color combination(s) in your sets")
            else:
                st.toast("No matching parts found in the selected sets", icon="ℹ️")
            st.rerun()
        if st.session_state.get("set_search_results") and c2.button("✖ Clear set results", key="clear_set_results"):
            st.session_state["set_search_results"] = {}
            st.rerun()


def render_second_location_parts(location: str, second_loc_rows: list, color_lookup: Dict) -> None:
    """
    Render parts that are available at a location as their second location.
    
    Args:
        location: The current location being rendered
        second_loc_rows: List of row dicts for parts whose Second_location matches this location
        color_lookup: Dictionary mapping color IDs to color info
    """
    import streamlit as st
    from core.data.colors import render_color_cell
    
    if not second_loc_rows:
        return
    
    st.markdown("---")
    st.markdown("**📌 Also available here (second location):**")
    sl_df = pd.DataFrame(second_loc_rows)
    for sl_part_num, sl_part_group in sl_df.groupby("Part"):
        img_url = st.session_state.get("part_images_map", {}).get(str(sl_part_num), "")
        ba_name = sl_part_group["BA_part_name"].iloc[0] if "BA_part_name" in sl_part_group.columns else ""

        left, right = st.columns([1, 4])
        with left:
            st.markdown(f"##### **{sl_part_num}**")
            if ba_name:
                st.markdown(f"{ba_name}")
            render_part_image(str(sl_part_num), img_url, f"sl_{location}")
        with right:
            header = st.columns([2.5, 1, 2.5])
            header[0].markdown("**Color**")
            header[1].markdown("**Wanted**")
            header[2].markdown("**Primary location**")

            for _, sl_row in sl_part_group.iterrows():
                color_html = render_color_cell(sl_row["Color"], color_lookup)
                sl_qty_wanted = int(sl_row["Quantity_wanted"])
                sl_primary = str(sl_row["Location"])
                cols = st.columns([2.5, 1, 2.5])
                cols[0].markdown(color_html, unsafe_allow_html=True)
                cols[1].markdown(f"{sl_qty_wanted}")
                cols[2].markdown(f"📍 {sl_primary}")


def render_part_detail(part_num, part_group, location: str, alternative_colors: dict,
                       color_lookup: Dict, user_uploaded_images_dir) -> None:
    """
    Render the detail view for a single part within a location card.
    
    Shows part image, color rows with wanted/available/found counts,
    found input widgets, and alternative color suggestions.
    
    Args:
        part_num: The part number being rendered
        part_group: DataFrame group for this part at this location
        location: Current location name
        alternative_colors: Dict of alternative colors from similarity search
        color_lookup: Dictionary mapping color IDs to color info
        user_uploaded_images_dir: Path to user's uploaded images directory
    """
    import streamlit as st
    from core.data.colors import render_color_cell
    
    img_url = st.session_state.get("part_images_map", {}).get(str(part_num), "")
    ba_name = part_group["BA_part_name"].iloc[0] if "BA_part_name" in part_group.columns else ""
    
    left, right = st.columns([1, 4])
    with left:
        st.markdown(f"##### **{part_num}**")
        st.markdown(f"{ba_name}")
        replacement_parts = part_group["Replacement_parts"].iloc[0] if "Replacement_parts" in part_group.columns else ""
        if replacement_parts:
            st.markdown(f"(replace with {replacement_parts})")

        render_part_image(part_num, img_url, f"loc_{location}", upload_dir=user_uploaded_images_dir)

    with right:
        header = st.columns([2.5, 1, 1, 2])
        header[0].markdown("**Color**")
        header[1].markdown("**Wanted**")
        header[2].markdown("**Available**")
        header[3].markdown("**Found**")

        for row_idx, row in part_group.iterrows():
            color_html = render_color_cell(row["Color"], color_lookup)
            qty_wanted = int(row["Quantity_wanted"])
            qty_have = int(row["Quantity_have"])
            qty_similar = int(row.get("Quantity_similar", 0))
            key = (str(row["Part"]), str(row["Color"]), str(row["Location"]))
            found = min(st.session_state.get("found_counts", {}).get(key, 0), qty_wanted)

            cols = st.columns([2.5, 1, 1, 2])
            cols[0].markdown(color_html, unsafe_allow_html=True)
            cols[1].markdown(f"{qty_wanted}")
            
            # Display format: exact + similar (if similar parts exist)
            if qty_similar > 0:
                total_available = qty_have + qty_similar
                if qty_have == 0:
                    if total_available >= qty_wanted:
                        available_display = f"✅ 0 + {qty_similar}"
                    else:
                        available_display = f"⚠️ 0 + {qty_similar}"
                else:
                    if total_available >= qty_wanted:
                        available_display = f"✅ {qty_have} + {qty_similar}"
                    else:
                        available_display = f"⚠️ {qty_have} + {qty_similar}"
            else:
                if not row["Available"] or qty_have == 0:
                    available_display = "0 ❌"
                elif qty_have >= qty_wanted:
                    available_display = f"✅ {qty_have}"
                else:
                    available_display = f"⚠️ {qty_have}"
            cols[2].markdown(available_display)

            from core.infrastructure.session import found_input_key
            widget_key = found_input_key(st.session_state.get("pickup_generation", 0),
                                         row["Part"], row["Color"], row["Location"], row_idx)
            # Clamp any pre-set widget value to max_value to avoid StreamlitValueAboveMaxError
            if widget_key in st.session_state and st.session_state[widget_key] > qty_wanted:
                st.session_state[widget_key] = qty_wanted
            # Only pass value when the key is NOT already in session state,
            # otherwise Streamlit warns about conflicting default vs session state.
            _input_kwargs = dict(
                label=" ", min_value=0, max_value=qty_wanted, step=1,
                key=widget_key, label_visibility="collapsed"
            )
            if widget_key not in st.session_state:
                _input_kwargs["value"] = int(found)
            new_found = cols[3].number_input(**_input_kwargs)
            if int(new_found) != int(found):
                if "found_counts" not in st.session_state:
                    st.session_state["found_counts"] = {}
                st.session_state["found_counts"][key] = int(new_found)

            complete = st.session_state.get("found_counts", {}).get(key, 0) >= qty_wanted
            cols[3].markdown(
                f"✅ Found all ({st.session_state.get('found_counts', {}).get(key, 0)}/{qty_wanted})"
                if complete 
                else f"**Found:** {st.session_state.get('found_counts', {}).get(key, 0)}/{qty_wanted}"
            )
            
            # Show alternative colors
            try:
                alt_key = (str(row["Part"]), int(row["Color"]), str(row["Location"]))
            except (TypeError, ValueError):
                alt_key = None
            if alt_key in alternative_colors and (not row["Available"] or qty_have < qty_wanted):
                alternatives = alternative_colors[alt_key]
                if alternatives:
                    with st.expander(f"🎨 {len(alternatives)} alternative color(s) available", expanded=False):
                        st.markdown("**Alternative colors in this location:**")
                        for alt_color_id, alt_color_name, alt_qty, distance in alternatives[:5]:
                            alt_color_html = render_color_cell(alt_color_id, color_lookup)
                            alt_cols = st.columns([2.5, 1, 1])
                            alt_cols[0].markdown(alt_color_html, unsafe_allow_html=True)
                            alt_cols[1].markdown(f"Qty: **{alt_qty}**")
                            if distance < 15:
                                similarity = "Very similar"
                            elif distance < 30:
                                similarity = "Similar"
                            elif distance < 50:
                                similarity = "Somewhat similar"
                            else:
                                similarity = "Different"
                            alt_cols[2].markdown(f"*{similarity}*")


def _rerun_here() -> None:
    """Rerun only the current fragment when inside one, otherwise the app."""
    import streamlit as st
    from streamlit.errors import StreamlitAPIException
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


def _mark_all_found(loc_group, short_key_fn) -> None:
    """Callback for Mark all found button. Runs before widgets render."""
    import streamlit as st
    if "found_counts" not in st.session_state:
        st.session_state["found_counts"] = {}
    for row_idx, r in loc_group.iterrows():
        k = (str(r["Part"]), str(r["Color"]), str(r["Location"]))
        qty = int(r["Quantity_wanted"])
        st.session_state["found_counts"][k] = qty
        wk = short_key_fn("found_input", st.session_state.get("pickup_generation", 0), r["Part"], r["Color"], r["Location"], row_idx)
        st.session_state[wk] = qty


def _clear_all_found(loc_group, short_key_fn) -> None:
    """Callback for Clear found button. Runs before widgets render."""
    import streamlit as st
    for row_idx, r in loc_group.iterrows():
        k = (str(r["Part"]), str(r["Color"]), str(r["Location"]))
        st.session_state.get("found_counts", {}).pop(k, None)
        wk = short_key_fn("found_input", st.session_state.get("pickup_generation", 0), r["Part"], r["Color"], r["Location"], row_idx)
        st.session_state[wk] = 0


def render_location_actions(location: str, loc_group) -> None:
    """
    Render Mark all / Clear all buttons for a location.

    Args:
        location: Location name
        loc_group: DataFrame group for this location
    """
    import streamlit as st
    from core.infrastructure.session import short_key

    st.markdown("---")
    colM, colC = st.columns([1, 1])
    with colM:
        st.button(
            "Mark all found ✔",
            key=short_key("markall", location),
            help="Fill all items for this location",
            width='stretch',
            on_click=_mark_all_found,
            args=(loc_group, short_key),
        )
    with colC:
        st.button(
            "Clear found ✖",
            key=short_key("clearall", location),
            help="Clear found counts for this location",
            width='stretch',
            on_click=_clear_all_found,
            args=(loc_group, short_key),
        )



def render_missing_parts_export(merged: pd.DataFrame) -> None:
    """
    Render the export section for parts not found in the collection.
    
    Args:
        merged: Merged DataFrame with all parts data
    """
    import streamlit as st
    
    not_found_parts = merged[merged["Location"] == "❌ Not Found"].copy()
    if not not_found_parts.empty:
        st.markdown("---")
        st.markdown("### ❌ Not Available")
        st.markdown(f"**{len(not_found_parts)} part(s)** not found in your collection.")
        
        # Create Rebrickable format CSV (Part, Color, Quantity)
        export_df = not_found_parts[["Part", "Color", "Quantity_wanted"]].copy()
        export_df.columns = ["Part", "Color", "Quantity"]
        export_csv = export_df.to_csv(index=False).encode("utf-8")
        
        st.download_button("📥 Export Missing Parts (Rebrickable Format)",
            export_csv, "missing_parts_rebrickable.csv", type="primary")


def render_direct_set_search_section(wanted_parts: list, sets_manager) -> None:
    """
    Set search for Alternative B (search in owned sets only).

    Args:
        wanted_parts: List of (part_number, color_name) tuples to search for
        sets_manager: SetsManager instance for accessing set data
    """
    import streamlit as st

    if not wanted_parts:
        st.info("No wanted parts to search for.")
        return

    all_sets = _all_sets(sets_manager)
    if not all_sets:
        st.info("📭 No sets found. Add sets on the **My Parts & Sets** page.")
        return
    fetched = [s for s in all_sets if s.get("inventory_fetched", False)]
    if not fetched:
        st.info("📭 No set inventories available. Retrieve inventories on the **My Parts & Sets** page.")
        return
    pending = len(all_sets) - len(fetched)
    if pending:
        st.caption(f"⚠️ {pending} set(s) without inventory are not listed — retrieve them on the **My Parts & Sets** page.")

    selected = select_sets_widget(all_sets, key="selected_sets_for_search_b")
    if st.button(f"🔍 Search {len(selected)} set(s)", key="b_search_sets_btn", type="primary", disabled=not selected):
        st.session_state.pop("rb_images_shown", None)
        with st.spinner(f"Searching {len(selected)} set(s)..."):
            set_results = sets_manager.search_parts(
                wanted_parts,
                selected_sets=list(selected),
                inventories_cache=st.session_state.get("sets_inventories_cache", {}),
            )
        st.session_state["set_search_results_b"] = set_results or {}
        if not set_results:
            st.toast("No matching parts found in the selected sets", icon="ℹ️")
        st.rerun()
