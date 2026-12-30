# core/mapping.py
import re
import streamlit as st
import pandas as pd
from io import BytesIO
from pathlib import Path

from core.parts.custom_mapping import (
    load_custom_mapping_csv,
    build_custom_mapping_dict,
    apply_custom_mapping
)


class EnhancedMapping(dict):
    """
    Enhanced mapping dictionary that applies custom rules as fallback.

    Priority:
    1. Check explicit Excel mappings (base_mapping) for original RB part
    2. Check custom mapping (exact and wildcard patterns)
    3. Check if the leading digits of the RB part match a BA part in base_mapping
    4. Return original key if no mapping found
    
    Note: Parts not found in any mapping will return the original
    RB part number, allowing the application to attempt retrieval from Rebrickable API.
    """
    def __init__(self, base_mapping, custom_mapping=None):
        super().__init__(base_mapping)
        self.base_mapping = base_mapping
        self.custom_mapping = custom_mapping or {'exact': {}, 'patterns': []}
        # Pre-build set of known BA part numbers (values) for prefix matching
        self._ba_parts = set(base_mapping.values())
        # Pre-build prefix lookup: leading digits of RB keys -> BA part value
        # For RB keys that start with digits, map those digits to the BA value
        self._prefix_to_ba: dict[str, str] = {}
        prefix_values: dict[str, set] = {}
        for rb_key, ba_val in base_mapping.items():
            m = re.match(r'^(\d+)', rb_key)
            if m:
                prefix = m.group(1)
                # Only store if prefix is shorter than the key (avoid identity matches)
                if prefix != rb_key:
                    prefix_values.setdefault(prefix, set()).add(ba_val)
        # Deterministic regardless of row order: a prefix maps only when
        # every RB key with that prefix agrees on the BA part. An ambiguous
        # prefix (several BA parts) is not guessed - the original part
        # number is returned and Rebrickable fallback can still work.
        self._prefix_to_ba = {
            prefix: next(iter(values))
            for prefix, values in prefix_values.items() if len(values) == 1
        }

    # Regex to strip RB-specific suffixes that are never part of BA part numbers.
    # Matches pr{digits} or pat{digits} at the end of a part number.
    _RB_SUFFIX_RE = re.compile(r'(pr\d+|pat\d+)$', re.IGNORECASE)

    def _strip_rb_suffix(self, key: str) -> str:
        """Strip RB-specific suffixes (pr{digits}, pat{digits}) from a part number."""
        return self._RB_SUFFIX_RE.sub('', key)

    def get(self, key, default=None):
        """
        Get mapped BA part number for an RB part number.
        
        Args:
            key: RB part number to look up
            default: Default value if no mapping found
            
        Returns:
            str: Mapped BA part number, or default/original key if not found
        """
        # Step 1: Check Excel mapping with original key
        if key in self.base_mapping:
            return self.base_mapping[key]
        
        # Step 2: Check custom mapping (exact and wildcard patterns)
        custom_result = apply_custom_mapping(key, self.custom_mapping)
        if custom_result != key:
            return custom_result
        
        # Step 3: Check if leading digits of RB part match a BA part in base_mapping
        match = re.match(r'^(\d+)', str(key))
        if match:
            prefix = match.group(1)
            if prefix != key:
                # 3a: Check if prefix is itself a known BA part number
                if prefix in self._ba_parts:
                    return prefix
                # 3b: Check if prefix matches the leading digits of an RB key
                # Return the corresponding BA part number (the value, not the prefix)
                if prefix in self._prefix_to_ba:
                    return self._prefix_to_ba[prefix]
        
        # Step 4: Strip RB-specific suffixes (pr{digits}, pat{digits}) before returning.
        # These suffixes denote print/pattern variants on Rebrickable and are never
        # part of a BrickArchitect part number, so passing them through would cause
        # failed image/label lookups on BrickArchitect.
        stripped = self._strip_rb_suffix(str(key))
        if stripped != key:
            # Re-run lookup with the stripped key — it may now match a mapping.
            # Use stripped as the default so we never fall back to the original
            # suffixed key (pr/pat suffixes are never valid BA part numbers).
            return self.get(stripped, default=stripped)
        
        # Step 5: Return original key if no mapping found
        return default if default is not None else key

    def __getitem__(self, key):
        """
        Get mapped BA part number using dictionary syntax.
        
        Args:
            key: RB part number to look up
            
        Returns:
            str: Mapped BA part number
            
        Raises:
            KeyError: If key not found and no default mapping available
        """
        result = self.get(key)
        if result is None:
            raise KeyError(key)
        return result


@st.cache_data(show_spinner=False)
def read_ba_mapping_from_excel_bytes(excel_bytes: bytes) -> dict:
    """
    Read BA to RB part number mapping from Excel file bytes.
    
    Args:
        excel_bytes: Excel file content as bytes
        
    Returns:
        dict: {rb_part: ba_part} mapping dictionary
    """
    try:
        df = pd.read_excel(BytesIO(excel_bytes))
    except Exception:
        return {}
    cols = {c: c.strip() for c in df.columns}
    df = df.rename(columns=cols)
    ba_cols = [c for c in df.columns if c.lower().startswith("ba")]
    rb_cols = [c for c in df.columns if c.lower().startswith("rb")]
    mapping = {}
    if not ba_cols:
        return mapping
    for _, r in df.iterrows():
        ba_val = str(r.get(ba_cols[0], "")).strip()
        if not ba_val or ba_val.lower() in ["nan", "none"]:
            continue
        for rc in rb_cols:
            rv = r.get(rc)
            if pd.isna(rv):
                continue
            rv_str = str(rv).strip()
            if not rv_str:
                continue
            if rv_str in mapping and mapping[rv_str] != ba_val:
                # Conflicting rows for one RB part: keep the first and say
                # so, instead of silently letting the last row win.
                import logging
                logging.getLogger(__name__).warning(
                    "Conflicting BA mapping for RB part %s: %s vs %s (keeping first)",
                    rv_str, mapping[rv_str], ba_val)
                continue
            mapping[rv_str] = ba_val
    return mapping

def load_ba_part_names(mapping_path):
    from core.infrastructure.paths import file_mtime_ns
    if not mapping_path:
        return {}
    return _load_ba_part_names(str(mapping_path), file_mtime_ns(mapping_path))


@st.cache_data(show_spinner=False, max_entries=8)
def _load_ba_part_names(mapping_path, mtime_ns):
    """
    Load BA part names from the mapping file.
    
    Args:
        mapping_path: Path to the BA vs RB mapping Excel file
    
    Returns:
        dict: {rb_part: ba_part_name}
    """
    if not mapping_path or not Path(mapping_path).exists():
        return {}

    try:
        import openpyxl
        wb = openpyxl.load_workbook(mapping_path, read_only=True)
        ws = wb.active

        # Get header row
        header_row = [cell.value for cell in ws[1]]

        # Find BA partname column and all RB part columns
        ba_name_col_idx = None
        rb_col_indices = []
        
        for idx, col_name in enumerate(header_row):
            if col_name and col_name.strip().lower() == "ba partname":
                ba_name_col_idx = idx
            elif col_name and col_name.strip().lower().startswith("rb part_"):
                rb_col_indices.append(idx)
        
        if ba_name_col_idx is None or not rb_col_indices:
            wb.close()
            return {}
        
        # Build the mapping
        rb_to_ba_name = {}
        for row in ws.iter_rows(min_row=2, values_only=True):
            ba_name = str(row[ba_name_col_idx]).strip() if row[ba_name_col_idx] else None
            if not ba_name or ba_name.lower() in ['none', 'nan', 'n/a']:
                continue
            
            for rb_idx in rb_col_indices:
                rb_part = str(row[rb_idx]).strip() if row[rb_idx] else None
                if rb_part and rb_part.lower() not in ['none', 'nan', 'n/a', '']:
                    rb_to_ba_name[rb_part] = ba_name
        
        wb.close()
        return rb_to_ba_name
    
    except Exception:
        return {}

@st.cache_data(show_spinner=False, max_entries=8)
def _load_ba_mapping_data(mapping_path_str, custom_mapping_path_str=None, mapping_mtime=0, custom_mtime=0):
    """
    Load raw mapping data (cached). Returns plain dicts for serialization.
    
    Args:
        mapping_path_str: String path to the Excel mapping file (for cache key hashability)
        custom_mapping_path_str: String path to the custom mapping CSV file (optional)
    
    Returns:
        tuple: (excel_mapping dict, custom_mapping dict)
    """
    mapping_path = Path(mapping_path_str) if mapping_path_str else None
    excel_mapping = {}
    if mapping_path and mapping_path.is_file():
        with open(mapping_path, "rb") as f:
            excel_mapping = read_ba_mapping_from_excel_bytes(f.read())

    custom_mapping = {'exact': {}, 'patterns': []}
    if custom_mapping_path_str:
        custom_mapping_path = Path(custom_mapping_path_str)
        if custom_mapping_path.exists():
            try:
                custom_df = load_custom_mapping_csv(custom_mapping_path)
                custom_mapping = build_custom_mapping_dict(custom_df)
            except Exception:
                pass  # Will fall back to empty custom mapping

    return excel_mapping, custom_mapping


def load_ba_mapping(mapping_path, custom_mapping_path=None):
    """
    Load BA mapping from Excel file and apply custom rules.

    The mapping process follows this priority:
    1. Check Excel file for explicit mappings (with original RB part)
    2. Check custom mapping CSV (exact and wildcard patterns)
    3. Check if leading digits of RB part match a BA part in base mapping
    4. Return original part number if no mapping found

    Parts not found in any mapping will return the original
    RB part number, allowing the application to attempt retrieval from Rebrickable API.

    Args:
        mapping_path: Path to the Excel mapping file
        custom_mapping_path: Path to the custom mapping CSV file (optional)

    Returns:
        EnhancedMapping: Mapping from RB part numbers to BA part numbers
    """
    def _mtime(p):
        try:
            return Path(p).stat().st_mtime_ns if p else 0
        except OSError:
            return 0

    return _build_enhanced_mapping(
        str(mapping_path) if mapping_path else "",
        str(custom_mapping_path) if custom_mapping_path else None,
        _mtime(mapping_path),
        _mtime(custom_mapping_path),
    )


@st.cache_resource(show_spinner=False, max_entries=4)
def _build_enhanced_mapping(mapping_path_str, custom_mapping_path_str, mapping_mtime, custom_mtime):
    """
    EnhancedMapping built once per (file, modification time) and shared by all
    sessions (read-only). Editing the custom mapping or syncing a new BA file
    changes the mtime, so a fresh mapping is built automatically.
    """
    excel_mapping, custom_mapping = _load_ba_mapping_data(
        mapping_path_str, custom_mapping_path_str, mapping_mtime, custom_mtime
    )
    return EnhancedMapping(excel_mapping, custom_mapping)



def count_parts_in_mapping(mapping_path_str: str, collection_parts: tuple = None, count_type: str = "labels"):
    from core.infrastructure.paths import file_mtime_ns
    return _count_parts_in_mapping(
        mapping_path_str, collection_parts, count_type, file_mtime_ns(mapping_path_str))


@st.cache_data(show_spinner=False, max_entries=8)
def _count_parts_in_mapping(mapping_path_str: str, collection_parts: tuple = None, count_type: str = "labels", mtime_ns: int = 0):
    """
    Count parts in the mapping file.
    
    Args:
        mapping_path_str: String path to mapping file (for caching)
        collection_parts: Tuple of RB part numbers from collection (tuple for hashability)
        count_type: "labels" or "images"
    
    Returns:
        tuple: (total_count, collection_count)
    """
    import openpyxl
    
    mapping_path = Path(mapping_path_str)
    wb = openpyxl.load_workbook(mapping_path, read_only=True)
    ws = wb.active
    header_row = [cell.value for cell in ws[1]]
    
    # Find relevant columns
    # Both labels and images count are based on BA partnum presence
    # (label/image URLs are derived from BA partnum at runtime)
    target_col = header_row.index("BA partnum") + 1 if "BA partnum" in header_row else None
    
    # Find all RB part columns
    rb_part_cols = []
    for idx, col_name in enumerate(header_row):
        if col_name and col_name.startswith("RB part_"):
            rb_part_cols.append(idx + 1)
    
    total_count = 0
    collection_count = 0
    collection_parts_set = set(collection_parts) if collection_parts else set()
    
    if target_col:
        for row in ws.iter_rows(min_row=2):
            target_val = row[target_col - 1].value
            
            # Check if row is valid (has a BA part number)
            is_valid = target_val is not None and str(target_val).strip().lower() not in ['none', 'nan', 'n/a', '']
            
            if is_valid:
                total_count += 1
                
                # Check if any RB part matches collection
                if rb_part_cols and collection_parts_set:
                    for col_idx in rb_part_cols:
                        rb_partnum = str(row[col_idx - 1].value).strip() if row[col_idx - 1].value else None
                        if rb_partnum and rb_partnum in collection_parts_set:
                            collection_count += 1
                            break
    
    wb.close()
    return (total_count, collection_count)


def build_ba_to_rb_mapping(mapping_path):
    from core.infrastructure.paths import file_mtime_ns
    if not mapping_path:
        return {}
    return _build_ba_to_rb_mapping(str(mapping_path), file_mtime_ns(mapping_path))


@st.cache_data(show_spinner=False, max_entries=8)
def _build_ba_to_rb_mapping(mapping_path, mtime_ns):
    """
    Build a reverse mapping from BA part numbers to lists of RB part numbers.
    This allows finding similar parts that share the same BA part number.

    Args:
        mapping_path: Path to the BA vs RB mapping Excel file

    Returns:
        dict: {ba_part: [rb_part1, rb_part2, ...]}
    """
    if not mapping_path or not Path(mapping_path).exists():
        return {}

    try:
        import openpyxl
        wb = openpyxl.load_workbook(mapping_path, read_only=True)
        ws = wb.active

        # Get header row
        header_row = [cell.value for cell in ws[1]]

        # Find BA partnum column and all RB part columns
        ba_col_idx = None
        rb_col_indices = []

        for idx, col_name in enumerate(header_row):
            if col_name and col_name.strip().lower() == "ba partnum":
                ba_col_idx = idx
            elif col_name and col_name.strip().lower().startswith("rb part_"):
                rb_col_indices.append(idx)

        if ba_col_idx is None or not rb_col_indices:
            wb.close()
            return {}

        # Build the mapping
        ba_to_rb = {}
        for row in ws.iter_rows(min_row=2, values_only=True):
            ba_part = str(row[ba_col_idx]).strip() if row[ba_col_idx] else None
            if not ba_part or ba_part.lower() in ['none', 'nan', 'n/a']:
                continue

            rb_parts = []
            for rb_idx in rb_col_indices:
                rb_part = str(row[rb_idx]).strip() if row[rb_idx] else None
                if rb_part and rb_part.lower() not in ['none', 'nan', 'n/a', '']:
                    rb_parts.append(rb_part)

            if rb_parts:
                # Duplicate BA rows merge instead of overwriting, so
                # similar parts from earlier rows are not lost.
                merged = ba_to_rb.setdefault(ba_part, [])
                for rb_part in rb_parts:
                    if rb_part not in merged:
                        merged.append(rb_part)

        wb.close()
        return ba_to_rb

    except Exception:
        return {}


def build_rb_to_similar_parts_mapping(mapping_path):
    """
    Build a mapping from each RB part to all other RB parts that share the same BA part number.
    This is used to find similar/replacement parts.

    Args:
        mapping_path: Path to the BA vs RB mapping Excel file

    Returns:
        dict: {rb_part: [similar_rb_part1, similar_rb_part2, ...]}
    """
    ba_to_rb = build_ba_to_rb_mapping(mapping_path)

    # Build reverse mapping: each RB part maps to all other RB parts with same BA number
    rb_to_similar = {}
    for ba_part, rb_parts in ba_to_rb.items():
        for rb_part in rb_parts:
            # Similar parts are all RB parts for this BA number, excluding itself
            similar = [p for p in rb_parts if p != rb_part]
            if similar:
                rb_to_similar[rb_part] = similar

    return rb_to_similar

