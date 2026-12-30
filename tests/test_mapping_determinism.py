"""Mapping lookups must not depend on row order; similar stock is allocated."""
import io

import openpyxl
import pandas as pd

from core.data.preprocess import merge_wanted_collection
from core.parts.mapping import (
    EnhancedMapping,
    build_ba_to_rb_mapping,
    read_ba_mapping_from_excel_bytes,
)


def test_prefix_fallback_order_independent_and_unambiguous_only():
    forward = {"3001a": "3001", "3001b": "3001", "3002a": "3002x", "3002b": "3002y"}
    backward = dict(reversed(list(forward.items())))
    for base in (forward, backward):
        mapping = EnhancedMapping(base)
        assert mapping.get("3001pr0001", "3001pr0001") == "3001"   # unambiguous
        # 3002 prefix maps to two BA parts: not guessed, either order
        # (print suffix stripped, bare number returned)
        assert mapping.get("3002pr0001", "3002pr0001") == "3002"


def _xlsx_bytes(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["BA partnum", "BA partname", "RB part_1", "RB part_2"])
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_conflicting_mapping_rows_keep_first(tmp_path):
    data = _xlsx_bytes([["3001", "Brick", "3001a", None],
                        ["9999", "Other", "3001a", None]])
    assert read_ba_mapping_from_excel_bytes(data) == {"3001a": "3001"}


def test_duplicate_ba_rows_merge_similar_parts(tmp_path):
    path = tmp_path / "mapping.xlsx"
    path.write_bytes(_xlsx_bytes([["3001", "Brick", "3001a", None],
                                  ["3001", "Brick", "3001b", None]]))
    assert build_ba_to_rb_mapping(path) == {"3001": ["3001a", "3001b"]}


def _wanted(rows):
    return pd.DataFrame(rows, columns=["Part", "Color", "Quantity_wanted"])


def _collection(rows):
    return pd.DataFrame(rows, columns=["Part", "Color", "Quantity",
                                       "Location", "Second_location"])


def test_similar_stock_not_promised_twice():
    # Both wanted lines could use the 2 similar pieces in Box A; only the
    # first line (wanted order) gets them allocated.
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 2), ("3002", "4", 2)]),
        _collection([("3009", "4", 2, "Box A", "")]),
        rb_to_similar_mapping={"3001": ["3009"], "3002": ["3009"]},
    )
    similar = {(r.Part): r.Quantity_similar for r in merged.itertuples()}
    assert similar["3001"] == 2
    assert similar.get("3002", 0) == 0


def test_exact_stock_reserved_before_similar_allocation():
    # 3001b stock is exact for the second line, so it is not also promised
    # as similar to the first.
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 2), ("3001b", "4", 2)]),
        _collection([("3001b", "4", 2, "Box A", "")]),
        rb_to_similar_mapping={"3001": ["3001b"], "3001b": ["3001"]},
    )
    row_3001 = merged[merged["Part"] == "3001"].iloc[0]
    assert row_3001["Quantity_similar"] == 0
    row_3001b = merged[merged["Part"] == "3001b"].iloc[0]
    assert row_3001b["Quantity_have"] == 2
