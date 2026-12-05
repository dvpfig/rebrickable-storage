"""
My Collection - Sets page for managing LEGO set collections.

Upload sets CSVs (Rebrickable export) or add sets manually, retrieve their
inventories from Rebrickable (shared cache, paced at ~1 request/second) and
review / delete sets.
"""

import math
from pathlib import Path

import pandas as pd
import streamlit as st

from core.infrastructure.paths import init_paths, safe_filename
from core.data.sets import SetsManager
from core.external.rebrickable_api import RebrickableAPI, rate_limit_remaining
from core.auth.security import validate_csv_file, upload_limit_mb
from ui.api_key import render_api_key_manager
from ui.feedback import flash

st.title("📦 My Collection - Sets")
st.caption(
    "Manage your LEGO set collection. Upload CSV files or add set numbers, then retrieve the set "
    "inventories from Rebrickable so that wanted parts can also be searched inside your sets."
)

# Check authentication early
if not st.session_state.get("authentication_status"):
    st.warning("⚠️ Please login on the first page to access this feature.")
    st.page_link("app_pages/1_Welcome.py", label="Go to Login Page", icon="🔐")
    st.stop()

paths = init_paths()
username = st.session_state.get("username")
user_data_dir = paths.user_data_dir / username

sets_manager = SetsManager(user_data_dir, paths.cache_set_inventories)
if not st.session_state.get("sets_data_loaded", False):
    sets_manager.load_into_session_state(st.session_state)


def _current_sets():
    sets = st.session_state.get("sets_metadata")
    if sets is None:
        sets = sets_manager.load_sets_metadata()
    return sets


def _refresh_session():
    sets_manager.save_to_session_state(st.session_state)


# ---------------------------------------------------------------------
# --- Dialogs
# ---------------------------------------------------------------------
@st.dialog("🗑️ Delete sets")
def confirm_delete_sets(set_numbers):
    st.markdown(f"Remove **{len(set_numbers)}** set(s) from your collection?")
    st.caption(", ".join(set_numbers[:20]) + (" …" if len(set_numbers) > 20 else ""))
    st.caption("Downloaded inventories stay in the shared cache, re-adding a set is instant.")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", width="stretch"):
        for set_number in set_numbers:
            sets_manager.delete_set(set_number)
        _refresh_session()
        flash(f"Deleted {len(set_numbers)} set(s).")
        st.session_state.pop("sets_table", None)
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


@st.dialog("🗑️ Delete source group")
def confirm_delete_group(source_name, count):
    st.markdown(f"Remove all **{count}** set(s) imported from **{source_name}**?")
    c1, c2 = st.columns(2)
    if c1.button("Delete group", type="primary", width="stretch"):
        sets_manager.delete_source_group(source_name)
        csv_path = sets_manager.sets_dir / safe_filename(source_name)
        if csv_path.exists():
            try:
                csv_path.unlink()
            except OSError:
                pass
        _refresh_session()
        flash(f"Deleted all sets from {source_name}.")
        st.session_state.pop("sets_table", None)
        st.rerun()
    if c2.button("Cancel", width="stretch"):
        st.rerun()


# ---------------------------------------------------------------------
# --- Add sets
# ---------------------------------------------------------------------
def render_csv_upload_section() -> None:
    st.markdown("### 📤 Upload Sets CSV")
    st.markdown(
        "Rebrickable *Sets list* export with columns **Set number**, **Quantity**, "
        "**Includes spares**, **Inventory ver**."
    )
    upload_key = f"sets_csv_uploader_{st.session_state.get('sets_uploader_nonce', 0)}"
    uploaded_files = st.file_uploader(
        "Upload CSV file(s) with Collection of Sets",
        type=["csv"], max_upload_size=upload_limit_mb(),
        accept_multiple_files=True,
        key=upload_key,
    )
    if not uploaded_files:
        return

    if st.button(f"📥 Import {len(uploaded_files)} file(s)", key="import_csv_button", type="primary"):
        existing_sets = sets_manager.load_sets_metadata()
        existing_numbers = {s["set_number"] for s in existing_sets}
        imported, skipped, errors = 0, 0, []
        for uploaded_file in uploaded_files:
            ok, msg = validate_csv_file(uploaded_file)
            if not ok:
                errors.append(f"{uploaded_file.name}: {msg}")
                continue
            source_name = safe_filename(uploaded_file.name)
            try:
                new_sets = sets_manager.load_sets_from_csv(uploaded_file, source_name=source_name)
            except ValueError as e:
                errors.append(f"{uploaded_file.name}: {e}")
                continue
            unique = []
            for s in new_sets:
                if s["set_number"] in existing_numbers:
                    skipped += 1
                    continue
                existing_numbers.add(s["set_number"])
                unique.append(s)
            if unique:
                (sets_manager.sets_dir / source_name).write_bytes(uploaded_file.getvalue())
                existing_sets.extend(unique)
                imported += len(unique)

        if imported:
            sets_manager.save_sets_metadata(existing_sets)
            linked = sets_manager.link_cached_inventories()
            _refresh_session()
            msg = f"Imported {imported} set(s)"
            if skipped:
                msg += f", skipped {skipped} duplicate(s)"
            if linked:
                msg += f", {linked} inventory(ies) already available"
            flash(msg + ".")
        elif skipped and not errors:
            flash(f"All {skipped} set(s) are already in your collection.", "info")
        for err in errors:
            flash(err, "error")
        st.session_state["sets_uploader_nonce"] = st.session_state.get("sets_uploader_nonce", 0) + 1
        st.rerun()

    with st.expander("Expected CSV format"):
        st.code("Set number,Quantity,Includes spares,Inventory ver\n31147-1,1,True,1\n10497-1,2,True,1", language="text")


def render_manual_entry_section() -> None:
    st.markdown("### ✏️ Add Set Manually")
    with st.form("manual_set_form", clear_on_submit=True, border=False):
        set_number_input = st.text_input(
            "Set Number",
            placeholder="e.g., 31147-1 (\"-1\" is added when missing)",
            help="Enter a LEGO set number, several can be separated by commas or spaces",
        )
        submitted = st.form_submit_button("➕ Add Set(s)", width="stretch")
    if submitted:
        numbers = [n for n in set_number_input.replace(",", " ").split() if n.strip()]
        if not numbers:
            st.warning("⚠️ Please enter a set number")
            return
        added, problems = [], []
        for number in numbers:
            try:
                added.append(sets_manager.add_manual_set(number)["set_number"])
            except ValueError as e:
                problems.append(str(e))
        if added:
            sets_manager.link_cached_inventories()
            _refresh_session()
            flash(f"Added {', '.join(added)}.")
        for p in problems:
            flash(p, "warning")
        st.rerun()


# ---------------------------------------------------------------------
# --- Inventories
# ---------------------------------------------------------------------
def render_inventory_fetch_section(api_key) -> None:
    st.markdown("### 🔄 Set Inventories")
    sets = _current_sets()
    if not sets:
        st.info("📭 No sets in your collection. Add sets above to retrieve their inventories.")
        return

    pending = [s for s in sets if not s.get("inventory_fetched", False)]
    if pending:
        # Inventories downloaded earlier (by anybody) are linked without API calls
        linked = sets_manager.link_cached_inventories()
        if linked:
            _refresh_session()
            sets = _current_sets()
            pending = [s for s in sets if not s.get("inventory_fetched", False)]
            st.toast(f"🔗 Linked {linked} inventory(ies) from the shared cache", icon="✅")

    fetched = len(sets) - len(pending)
    c1, c2, c3 = st.columns(3)
    c1.metric("Total Sets", len(sets))
    c2.metric("With inventory", fetched)
    c3.metric("Pending", len(pending))

    if not pending:
        st.success("✅ All sets have their inventories — they can be searched in **Find Wanted Parts**.")
        return

    if not api_key:
        st.warning(
            f"⚠️ {len(pending)} set(s) have no inventory yet. Add your Rebrickable API key (🔑 box on the left) to retrieve them."
        )
        return

    blocked = rate_limit_remaining(api_key)
    # 2 requests per set (info + parts) at ~1 request/second
    eta_min = max(1, math.ceil(len(pending) * 2 / 60))
    st.markdown(
        f"**{len(pending)}** set(s) need inventory data — about **{eta_min} min** "
        "(requests are paced at ~1/second to respect Rebrickable's API limits)."
    )
    if blocked:
        st.error(f"⏳ Rebrickable rate limit reached. Please retry in about {blocked} seconds.")
        return

    if st.button("🔄 Retrieve Inventories", key="retrieve_inventories_button", type="primary"):
        api_client = RebrickableAPI(api_key)
        with st.status("Retrieving inventories from Rebrickable…", expanded=True) as status:
            progress_bar = st.progress(0.0)
            line = st.empty()

            def update_progress(current, total, set_number, state):
                progress_bar.progress(min(1.0, current / max(total, 1)))
                line.text(f"{current}/{total}: {set_number} – {state}")

            stats = sets_manager.fetch_all_inventories(api_client, progress_callback=update_progress)
            _refresh_session()
            if stats["rate_limited"]:
                status.update(label="Stopped: Rebrickable rate limit reached", state="error")
            elif stats["failed"]:
                status.update(label=f"Done with {stats['failed']} error(s)", state="error")
            else:
                status.update(label="Inventories retrieved", state="complete", expanded=False)

        msg = f"Retrieved {stats['successful']} inventory(ies)"
        if stats["failed"]:
            msg += f", {stats['failed']} failed"
        flash(msg + ".", "warning" if stats["failed"] else "success")
        if stats["errors"]:
            with st.expander(f"⚠️ {len(stats['errors'])} error(s)", expanded=True):
                for error in stats["errors"]:
                    st.text(f"• {error}")
            if st.button("OK, refresh the list", key="inventory_errors_ok"):
                st.rerun()
        else:
            st.rerun()


# ---------------------------------------------------------------------
# --- Sets list
# ---------------------------------------------------------------------
def render_sets_display() -> None:
    sets = _current_sets()
    if not sets:
        st.info("📭 No sets in your collection yet. Upload a CSV file or add sets manually above.")
        return

    df = pd.DataFrame([
        {
            "Set": s.get("set_number"),
            "Name": s.get("set_name") or "",
            "Qty": int(s.get("quantity", 1) or 1),
            "Parts": int(s.get("part_count", 0) or 0) if s.get("inventory_fetched") else pd.NA,
            "Inventory": "✅" if s.get("inventory_fetched") else "⏳ pending",
            "Source": s.get("source_csv", ""),
        }
        for s in sets
    ])
    df["Parts"] = df["Parts"].astype("Int64")
    sources = sorted(df["Source"].unique())

    def _short_source(name: str) -> str:
        short = name[:-4] if name.lower().endswith(".csv") else name
        for prefix in ("rebrickable_sets_", "rebrickable_"):
            if short.startswith(prefix):
                short = short[len(prefix):]
        return short

    col_filter, col_search = st.columns([3, 2])
    with col_filter:
        chosen = st.pills(
            "Source", options=sources, selection_mode="multi", default=None, format_func=_short_source,
            key="sets_source_filter", help="Filter by imported file / manual entry",
        )
    with col_search:
        query = st.text_input("Search", placeholder="set number or name", key="sets_search")

    view = df
    if chosen:
        view = view[view["Source"].isin(chosen)]
    if query:
        q = query.strip().lower()
        view = view[view["Set"].str.lower().str.contains(q, regex=False) | view["Name"].str.lower().str.contains(q, regex=False)]
    view = view.reset_index(drop=True)

    st.caption(f"**{len(view)}** of **{len(df)}** set(s) from **{len(sources)}** source(s) — select rows to delete them.")
    event = st.dataframe(
        view,
        hide_index=True,
        width="stretch",
        height=min(38 + 35 * max(len(view), 1), 520),
        on_select="rerun",
        selection_mode="multi-row",
        key="sets_table",
        column_config={
            "Set": st.column_config.TextColumn("Set", width="small"),
            "Name": st.column_config.TextColumn("Name", width="large"),
            "Qty": st.column_config.NumberColumn("Qty", width="small"),
            "Parts": st.column_config.NumberColumn("Parts", help="Part lines in the inventory", width="small"),
            "Inventory": st.column_config.TextColumn("Inventory", width="small"),
            "Source": st.column_config.TextColumn("Source", width="medium"),
        },
    )
    selected_rows = event.selection.rows if event and event.selection else []
    selected = [view.iloc[i]["Set"] for i in selected_rows if i < len(view)]

    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button(f"🗑️ Delete selected ({len(selected)})", disabled=not selected, width="stretch"):
        confirm_delete_sets(selected)
    group = chosen[0] if chosen and len(chosen) == 1 else None
    if b2.button(
        f"🗑️ Delete group{f' “{group}”' if group else ''}",
        disabled=group is None,
        help="Filter on exactly one source to delete it as a group",
        width="stretch",
    ):
        confirm_delete_group(group, int((df["Source"] == group).sum()))


# ---------------------------------------------------------------------
# --- Layout
# ---------------------------------------------------------------------
col1, col2 = st.columns(2, gap="large")
with col1:
    render_csv_upload_section()
with col2:
    render_manual_entry_section()

st.markdown("---")
api_key_col, inv_col = st.columns([1, 2], gap="large")
with api_key_col:
    with st.container(border=True):
        st.markdown("#### 🔑 Rebrickable API Key")
        api_key = render_api_key_manager(user_data_dir, key_prefix="sets")
with inv_col:
    render_inventory_fetch_section(api_key)

st.markdown("---")
st.markdown("### 📋 Your Sets Collection")
render_sets_display()
