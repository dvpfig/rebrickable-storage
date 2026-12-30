# core/data/preprocess.py
"""
Loading, validation and matching of Rebrickable CSV files.

* ``load_wanted_files``      – wanted parts (MOC / set parts list)
* ``load_collection_files``  – the user's parts collection (with Location)
* ``merge_wanted_collection`` – pickup list: exact matches by location,
  similar parts (same BrickArchitect number) and parts only available in
  other colours.
"""
import hashlib
import io
from pathlib import Path

import pandas as pd
import streamlit as st

# Location label used for collection rows without a storage location
NO_LOCATION = "📍 No location"
NOT_FOUND = "❌ Not Found"


# ---------------------------------------------------------------------------
# CSV reading helpers
# ---------------------------------------------------------------------------
class NamedBytes(io.BytesIO):
    """
    In-memory CSV with a display name.

    The name is stored as ``filename`` on purpose: Streamlit's cache hashes
    IO objects that have a ``name`` attribute as files on disk (name + mtime),
    which fails for in-memory data. Without ``name`` the content is hashed.
    """

    def __init__(self, data: bytes, filename: str):
        super().__init__(data)
        self.filename = filename


def file_label(file) -> str:
    return getattr(file, "filename", None) or getattr(file, "name", None) or str(file)


def _file_bytes(file) -> bytes:
    if hasattr(file, "getvalue"):
        return file.getvalue()
    if hasattr(file, "read"):
        data = file.read()
        try:
            file.seek(0)
        except Exception:
            pass
        return data
    return Path(file).read_bytes()


def read_csv_text(file) -> pd.DataFrame:
    """
    Read a CSV robustly: UTF-8 (with/without BOM) or Windows-1252, comma or
    semicolon separated (European Excel), all cells as text and blanks as "".
    """
    data = _file_bytes(file)
    text = None
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    first_line = text.split("\n", 1)[0] if text else ""
    sep = ";" if first_line.count(";") > first_line.count(",") else ","
    return pd.read_csv(io.StringIO(text or ""), sep=sep, dtype=str, keep_default_na=False)


SETS_LIST_HINT = (
    "This is a **sets list** (column *Set Number*), not a parts list. Import it on **🧱 My Parts & Sets** (My Sets). "
    "To use the parts of a set here, export the set's parts list from Rebrickable (Part, Color, Quantity)."
)


def _looks_like_sets_list(columns) -> bool:
    cols = {str(c).strip().title() for c in columns}
    return "Set Number" in cols and "Part" not in cols


def sanitize_and_validate(df, required, label):
    """
    Sanitize column names and validate required columns exist.

    Raises:
        ValueError: If required columns are missing
    """
    df.columns = df.columns.str.strip().str.title()
    missing = [c for c in required if c not in df.columns]
    if missing:
        if _looks_like_sets_list(df.columns):
            raise ValueError(SETS_LIST_HINT)
        raise ValueError(f"File {Path(str(label)).name} missing required columns: {', '.join(missing)}")
    return df


def _normalize_id(series: pd.Series) -> pd.Series:
    """Strip text ids and turn spreadsheet artefacts like '4.0' back into '4'."""
    s = series.astype(str).str.strip()
    return s.str.replace(r"^(\d+)\.0+$", r"\1", regex=True)


def _to_int(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series.astype(str).str.strip().str.replace(",", "."), errors="coerce").fillna(0).astype(int)


def parse_quantities(series: pd.Series, label: str, *, allow_zero: bool) -> pd.Series:
    """Parse a Quantity column strictly.

    Rebrickable quantities are whole numbers. Garbage, fractions like 2.9
    and negatives used to be silently coerced (2.9 -> 2, -3 cancelling +3
    during aggregation, parts vanishing). Reject them with the offending
    values named instead. Spreadsheet artefacts like "4.0" are fine.
    """
    numeric = pd.to_numeric(
        series.astype(str).str.strip().str.replace(",", "."), errors="coerce")
    bad = numeric.isna() | (numeric % 1 != 0) | (numeric < 0) | (
        (numeric == 0) if not allow_zero else False)
    if bad.any():
        examples = ", ".join(repr(v) for v in series[bad].astype(str).head(5))
        rule = "non-negative" if allow_zero else "positive"
        raise ValueError(
            f"File {Path(str(label)).name} has invalid quantities ({examples}). "
            f"Quantities must be {rule} whole numbers.")
    return numeric.astype(int)


def _is_true(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.lower().isin(["true", "1", "yes", "t", "y"])


def validate_collection_csv(file):
    """
    Check an uploaded parts collection file before it is saved.

    Returns:
        (ok, error_message, warnings, row_count)
    """
    try:
        df = read_csv_text(file)
    except Exception as e:  # pragma: no cover - parser messages vary
        return False, f"Could not read CSV: {e}", [], 0
    cols = {c.strip().title() for c in df.columns}
    missing = [c for c in ("Part", "Color", "Quantity") if c not in cols]
    if missing and _looks_like_sets_list(cols):
        return False, SETS_LIST_HINT, [], 0
    if missing:
        return False, f"Missing required column(s): {', '.join(missing)}. Use a Rebrickable parts CSV export.", [], 0
    warnings = []
    if "Location" not in cols:
        warnings.append(
            "no **Location** column – parts are listed under “📍 No location”. "
            "Export the list from Rebrickable with locations to get a pickup list by storage box."
        )
    if len(df) == 0:
        return False, "The file contains no parts.", [], 0
    quantity_col = next(c for c in df.columns if c.strip().title() == "Quantity")
    try:
        parse_quantities(df[quantity_col], "collection", allow_zero=True)
    except ValueError as e:
        return False, str(e), [], 0
    return True, "", warnings, len(df)


# ---------------------------------------------------------------------------
# Loaders (cached by file contents)
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_wanted_files(files, exclude_spares: bool = False):
    """
    Load and concatenate wanted parts CSV files.

    Duplicate Part+Color lines (several files, or Rebrickable's separate
    spare rows) are added up into a single line.

    Returns:
        pd.DataFrame with columns Part, Color, Quantity_wanted
    """
    dfs = []
    for file in files:
        df = read_csv_text(file)
        df = sanitize_and_validate(df, ["Part", "Color", "Quantity"], file_label(file))
        if exclude_spares and "Is Spare" in df.columns:
            df = df[~_is_true(df["Is Spare"])]
        out = pd.DataFrame({
            "Part": df["Part"].astype(str).str.strip(),
            "Color": _normalize_id(df["Color"]),
            "Quantity_wanted": parse_quantities(df["Quantity"], file_label(file), allow_zero=False),
        })
        dfs.append(out[out["Part"] != ""])
    if not dfs:
        return pd.DataFrame(columns=["Part", "Color", "Quantity_wanted"])
    wanted = pd.concat(dfs, ignore_index=True)
    wanted = wanted.groupby(["Part", "Color"], as_index=False, sort=False)["Quantity_wanted"].sum()
    return wanted[wanted["Quantity_wanted"] > 0].reset_index(drop=True)


@st.cache_data(show_spinner=False)
def load_collection_files(files):
    """
    Load and concatenate collection CSV files.

    * Location is optional (missing/blank -> NaN, shown as "📍 No location")
    * "Notes" becomes Second_location
    * the same Part/Color/Location in several rows or files is added up

    Returns:
        pd.DataFrame with columns Part, Color, Quantity, Location, Second_location
    """
    dfs = []
    for file in files:
        label = file_label(file)
        df = read_csv_text(file)
        df = sanitize_and_validate(df, ["Part", "Color", "Quantity"], label)
        location = df["Location"].astype(str).str.strip() if "Location" in df.columns else pd.Series("", index=df.index)
        notes = df["Notes"].astype(str).str.strip() if "Notes" in df.columns else pd.Series("", index=df.index)
        out = pd.DataFrame({
            "Part": df["Part"].astype(str).str.strip(),
            "Color": _normalize_id(df["Color"]),
            "Quantity": parse_quantities(df["Quantity"], label, allow_zero=True),
            "Location": location,
            "Second_location": notes,
        })
        dfs.append(out[out["Part"] != ""])
    if not dfs:
        return pd.DataFrame(columns=["Part", "Color", "Quantity", "Location", "Second_location"])
    collection = pd.concat(dfs, ignore_index=True)
    collection = (
        collection.groupby(["Part", "Color", "Location"], as_index=False, sort=False)
        .agg(Quantity=("Quantity", "sum"), Second_location=("Second_location", "first"))
    )
    collection = collection[collection["Quantity"] > 0]
    collection = collection[["Part", "Color", "Quantity", "Location", "Second_location"]]
    collection["Location"] = collection["Location"].replace("", pd.NA)
    return collection


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def merge_wanted_collection(wanted, collection, rb_to_similar_mapping=None):
    """
    Merge wanted and collection dataframes.

    For every wanted Part+Color the result contains
      * one row per location holding the exact part/colour
        (Quantity_have; similar parts in the same location are reported in
        Replacement_parts / Quantity_similar),
      * one row per location holding only *similar* parts (same BA number),
      * otherwise one row per location holding the part in other colours
        (Available=False) or a single "❌ Not Found" row.

    (Part, Color, Location) is unique in the result.
    """
    wanted = wanted.copy()
    wanted["Part"] = wanted["Part"].astype(str).str.strip()
    wanted["Color"] = _normalize_id(wanted["Color"])
    wanted = wanted.groupby(["Part", "Color"], as_index=False, sort=False)["Quantity_wanted"].sum()
    wanted = wanted[wanted["Quantity_wanted"] > 0].reset_index(drop=True)

    coll = collection.copy()
    coll["Part"] = coll["Part"].astype(str).str.strip()
    coll["Color"] = _normalize_id(coll["Color"])
    coll["Location"] = coll["Location"].fillna(NO_LOCATION).astype(str).str.strip().replace("", NO_LOCATION)
    if "Second_location" not in coll.columns:
        coll["Second_location"] = ""
    coll["Second_location"] = coll["Second_location"].fillna("").astype(str).str.strip()
    coll["Quantity"] = pd.to_numeric(coll["Quantity"], errors="coerce").fillna(0).astype(int)
    coll = coll[coll["Quantity"] > 0]
    coll = (
        coll.groupby(["Part", "Color", "Location"], as_index=False, sort=False)
        .agg(Quantity=("Quantity", "sum"), Second_location=("Second_location", "first"))
    )

    # Lookups built once: (part, color) -> {location: qty}, part -> [locations]
    by_part_color = {}
    for part, color, loc, qty in zip(coll["Part"], coll["Color"], coll["Location"], coll["Quantity"]):
        if qty > 0:
            locs = by_part_color.setdefault((part, color), {})
            locs[loc] = locs.get(loc, 0) + int(qty)
    part_to_locations = coll.groupby("Part")["Location"].apply(lambda s: sorted(set(s))).to_dict()

    merged = pd.merge(
        wanted,
        coll[["Part", "Color", "Location", "Quantity", "Second_location"]],
        on=["Part", "Color"],
        how="left",
    )
    merged["Second_location"] = merged["Second_location"].fillna("").astype(str)
    merged["Available"] = merged["Location"].notna()
    merged["Quantity_have"] = merged["Quantity"].fillna(0).astype(int)
    merged["Replacement_parts"] = ""
    merged["Quantity_similar"] = 0

    found = merged[merged["Location"].notna()].copy()
    exact_index = {}
    for idx, part, color, loc, qty in zip(found.index, found["Part"], found["Color"], found["Location"], found["Quantity_have"]):
        if qty > 0:
            exact_index.setdefault((part, color), {})[loc] = idx

    extra_rows = []
    similar_locations = {}
    if rb_to_similar_mapping:
        # Allocate stock, don't just report it: the same physical pieces
        # must not be promised as "similar" to several wanted lines (or to
        # one line while also being the exact stock of another). Exact
        # needs reserve first, then similar allocation draws down what is
        # left, capped at each line's remaining need. Wanted order is the
        # deterministic allocation order.
        pool = {key: dict(locs) for key, locs in by_part_color.items()}
        remaining_need = {}
        for part, color, qty_wanted in zip(wanted["Part"], wanted["Color"], wanted["Quantity_wanted"]):
            need = int(qty_wanted)
            for loc in sorted(pool.get((part, color), {})):
                take = min(pool[(part, color)][loc], need)
                pool[(part, color)][loc] -= take
                need -= take
            remaining_need[(part, color)] = need
        for part, color, qty_wanted in zip(wanted["Part"], wanted["Color"], wanted["Quantity_wanted"]):
            similar_parts = rb_to_similar_mapping.get(part)
            if not similar_parts or remaining_need.get((part, color), 0) <= 0:
                continue
            per_loc = {}
            for similar_part in sorted(set(similar_parts)):
                if similar_part == part:
                    continue
                for loc in sorted(pool.get((similar_part, color), {})):
                    if remaining_need[(part, color)] <= 0:
                        break
                    take = min(pool[(similar_part, color)][loc],
                               remaining_need[(part, color)])
                    if take <= 0:
                        continue
                    pool[(similar_part, color)][loc] -= take
                    remaining_need[(part, color)] -= take
                    entry = per_loc.setdefault(loc, [[], 0])
                    entry[0].append(similar_part)
                    entry[1] += take
            if not per_loc:
                continue
            similar_locations[(part, color)] = set(per_loc)
            for loc, (sim_list, sim_qty) in per_loc.items():
                replacement = ", ".join(sorted(set(sim_list)))
                idx = exact_index.get((part, color), {}).get(loc)
                if idx is not None:
                    found.at[idx, "Replacement_parts"] = replacement
                    found.at[idx, "Quantity_similar"] = sim_qty
                else:
                    extra_rows.append({
                        "Part": part, "Color": color, "Quantity_wanted": qty_wanted,
                        "Location": loc, "Quantity": 0, "Second_location": "",
                        "Available": True, "Quantity_have": 0,
                        "Replacement_parts": replacement, "Quantity_similar": sim_qty,
                    })

    # Wanted parts without any exact match
    missing = merged[merged["Location"].isna()]
    for part, color, qty_wanted in zip(missing["Part"], missing["Color"], missing["Quantity_wanted"]):
        taken = similar_locations.get((part, color), set())
        other_color_locs = [loc for loc in part_to_locations.get(part, []) if loc not in taken]
        if other_color_locs:
            for loc in other_color_locs:
                extra_rows.append({
                    "Part": part, "Color": color, "Quantity_wanted": qty_wanted,
                    "Location": loc, "Quantity": 0, "Second_location": "",
                    "Available": False, "Quantity_have": 0,
                    "Replacement_parts": "", "Quantity_similar": 0,
                })
        elif not taken:
            extra_rows.append({
                "Part": part, "Color": color, "Quantity_wanted": qty_wanted,
                "Location": NOT_FOUND, "Quantity": 0, "Second_location": "",
                "Available": False, "Quantity_have": 0,
                "Replacement_parts": "", "Quantity_similar": 0,
            })

    frames = [found]
    if extra_rows:
        frames.append(pd.DataFrame(extra_rows))
    result = pd.concat(frames, ignore_index=True)
    result["Quantity_have"] = result["Quantity_have"].astype(int)
    result["Quantity"] = pd.to_numeric(result["Quantity"], errors="coerce").fillna(0).astype(int)
    result["Quantity_similar"] = result["Quantity_similar"].astype(int)
    result["Quantity_wanted"] = result["Quantity_wanted"].astype(int)
    result["Location"] = result["Location"].astype(str)
    result = result.sort_values(by=["Location", "Part"], kind="stable").reset_index(drop=True)
    return result


# ---------------------------------------------------------------------------
# Part number lists of the collection (labels / images download filters)
# ---------------------------------------------------------------------------
def _collection_dir_fingerprint(collection_dir):
    """
    Fingerprint of the CSV files in a directory (names, sizes, mtimes),
    used as cache key to detect when collection files change.
    """
    collection_dir = Path(collection_dir)
    csv_files = sorted(collection_dir.glob("*.csv"))
    if not csv_files:
        return ""
    parts = []
    for f in csv_files:
        stat = f.stat()
        parts.append(f"{f.name}:{stat.st_size}:{stat.st_mtime_ns}")
    return hashlib.md5("|".join(parts).encode()).hexdigest()


@st.cache_data(show_spinner=False, max_entries=64)
def _get_collection_parts_cached(dir_str, fingerprint):
    """
    Unique part numbers of all CSVs in ``dir_str``.

    Both arguments are part of the cache key (parameters starting with "_"
    are NOT hashed by Streamlit, which previously made every user share the
    first result).
    """
    parts = set()
    for f in sorted(Path(dir_str).glob("*.csv")):
        try:
            df = read_csv_text(f)
        except Exception:
            continue
        cols = {c.strip().title(): c for c in df.columns}
        if "Part" in cols:
            parts.update(p for p in df[cols["Part"]].astype(str).str.strip() if p)
    return tuple(sorted(parts))


def get_collection_parts_tuple(collection_dir):
    """
    Unique RB part numbers in the user's collection files (tuple), or None
    when there are no files.
    """
    fingerprint = _collection_dir_fingerprint(collection_dir)
    if not fingerprint:
        return None
    return _get_collection_parts_cached(str(collection_dir), fingerprint)


def get_collection_parts_set(collection_dir):
    """Same as get_collection_parts_tuple but as a set (or None)."""
    parts = get_collection_parts_tuple(collection_dir)
    return set(parts) if parts is not None else None
