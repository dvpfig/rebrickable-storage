# core/state/progress.py
import streamlit as st
import pandas as pd


def render_summary_table(merged_df, set_search_results=None, set_found_counts=None, color_lookup=None):
    """
    Render summary & progress table by location, including set-found counts.
    
    Args:
        merged_df: Merged dataframe with Found column already populated
        set_search_results: Dict from set search {(part_num, color_name): [locations...]}
        set_found_counts: Dict {(part_num, color_name, set_key): found_count}
        color_lookup: Dict mapping color_id to color info (with 'name' key)
    """
    # Start with the location-based summary from merged_df
    summary = merged_df.groupby("Location").agg(
        parts_count=("Part", "count"),
        found_parts=("Found", "sum"),
        total_wanted=("Quantity_wanted", "sum")
    ).reset_index()

    # Add set-based rows if we have set search results
    if set_search_results and set_found_counts:
        # Build reverse color lookup: color_name -> color_id
        color_name_to_id = {}
        if color_lookup:
            for color_id, color_info in color_lookup.items():
                color_name = color_info.get("name", "")
                if color_name:
                    color_name_to_id[color_name] = color_id

        from core.state.find_wanted_parts import missing_quantities
        missing_by_part = missing_quantities(merged_df)

        # Reorganize by set
        sets_dict = {}
        for (part_num, color_name), locations in set_search_results.items():
            for location_info in locations:
                set_number = location_info["set_number"]
                set_name = location_info["set_name"]
                set_key = f"{set_number} - {set_name}"

                if set_key not in sets_dict:
                    sets_dict[set_key] = {"parts_count": 0, "found_parts": 0, "total_wanted": 0}

                color_id = color_name_to_id.get(color_name)
                qty_missing = missing_by_part.get((str(part_num), str(color_id)), 0) if color_id is not None else 0
                qty_in_set = min(location_info.get("quantity", 0), qty_missing)

                sets_dict[set_key]["parts_count"] += 1
                sets_dict[set_key]["total_wanted"] += qty_in_set

                found_key = (part_num, color_name, set_key)
                found = set_found_counts.get(found_key, 0)
                sets_dict[set_key]["found_parts"] += found

        # Append set rows
        set_rows = []
        for set_key, data in sorted(sets_dict.items()):
            set_rows.append({
                "Location": f"📦 Set {set_key}",
                "parts_count": data["parts_count"],
                "found_parts": data["found_parts"],
                "total_wanted": data["total_wanted"]
            })
        if set_rows:
            summary = pd.concat([summary, pd.DataFrame(set_rows)], ignore_index=True)

    summary["completion_%"] = (100 * summary["found_parts"] / summary["total_wanted"].where(summary["total_wanted"] > 0)).round(1).fillna(0)

    st.markdown("### 📈 Summary & Progress by Location")
    overall = overall_progress(merged_df, set_found_counts)
    c1, c2, c3 = st.columns(3)
    c1.metric("Parts found", f"{overall['found']} / {overall['wanted']}")
    c2.metric("Part/color lines complete", f"{overall['lines_done']} / {overall['lines']}")
    c3.metric("Not in collection", overall["not_found_lines"])
    st.progress(overall["found"] / overall["wanted"] if overall["wanted"] else 0.0)
    st.dataframe(
        summary,
        column_config={
            "Location": st.column_config.TextColumn("Location", width="large"),
            "parts_count": st.column_config.NumberColumn("Lines"),
            "found_parts": st.column_config.NumberColumn("Found"),
            "total_wanted": st.column_config.NumberColumn("Wanted"),
            "completion_%": st.column_config.ProgressColumn(
                "Completion", format="%d%%", min_value=0, max_value=100, color="auto"
            ),
        },
        hide_index=True,
        width="stretch",
    )


def overall_progress(merged_df, set_found_counts=None) -> dict:
    """
    Progress of the whole pickup list counted per Part+Color (a part listed
    in several locations is wanted only once): found pieces are added up
    over locations and sets and capped at the wanted quantity.
    """
    if merged_df is None or merged_df.empty:
        return {"found": 0, "wanted": 0, "lines": 0, "lines_done": 0, "not_found_lines": 0}
    df = merged_df.copy()
    if "Found" not in df.columns:
        found_map = st.session_state.get("found_counts", {})
        df["Found"] = [
            found_map.get((str(p), str(c), str(l)), 0)
            for p, c, l in zip(df["Part"], df["Color"], df["Location"])
        ]
    df["_key_part"] = df["Part"].astype(str)
    df["_key_color"] = df["Color"].astype(str)
    grouped = df.groupby(["_key_part", "_key_color"]).agg(
        wanted=("Quantity_wanted", "max"), found=("Found", "sum"),
        not_found=("Location", lambda s: (s == "❌ Not Found").all()),
    )
    found = grouped[["found", "wanted"]].min(axis=1)
    # pieces found in owned sets count towards the total as well
    total_found = int(found.sum()) + int(sum((set_found_counts or {}).values()))
    total_wanted = int(grouped["wanted"].sum())
    return {
        "found": min(total_found, total_wanted),
        "wanted": total_wanted,
        "lines": int(len(grouped)),
        "lines_done": int((grouped["found"] >= grouped["wanted"]).sum()),
        "not_found_lines": int(grouped["not_found"].sum()),
    }
