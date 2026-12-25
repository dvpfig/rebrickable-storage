"""Replacing a reference file in place must be visible without a restart."""
import os
import time

import openpyxl

from core.data.colors import load_colors
from core.parts.mapping import (
    build_rb_to_similar_parts_mapping,
    count_parts_in_mapping,
    load_ba_part_names,
)


def _write_mapping(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["BA partnum", "BA partname", "RB part_1", "RB part_2"])
    for row in rows:
        ws.append(row)
    wb.save(path)
    wb.close()
    # ensure a distinct mtime even on coarse filesystems
    future = time.time() + 2
    os.utime(path, (future, future))


def test_mapping_replacement_is_picked_up(tmp_path):
    path = tmp_path / "base_part_mapping_2026-01-01.xlsx"
    _write_mapping(path, [["3001", "Brick 2x4", "3001", None]])
    assert load_ba_part_names(path) == {"3001": "Brick 2x4"}
    assert build_rb_to_similar_parts_mapping(path) == {}
    assert count_parts_in_mapping(str(path)) == (1, 0)

    _write_mapping(path, [["3001", "Brick 2 x 4", "3001", "3001b"],
                          ["3002", "Brick 2x3", "3002", None]])
    assert load_ba_part_names(path)["3001"] == "Brick 2 x 4"
    assert build_rb_to_similar_parts_mapping(path) == {
        "3001": ["3001b"], "3001b": ["3001"]}
    assert count_parts_in_mapping(str(path)) == (2, 0)


def test_colors_replacement_is_picked_up(tmp_path):
    path = tmp_path / "colors.csv"
    path.write_text("id,name,rgb,is_trans\n4,Red,FF0000,false\n")
    assert list(load_colors(path)["name"]) == ["Red"]
    path.write_text("id,name,rgb,is_trans\n4,Dark Red,800000,false\n")
    future = time.time() + 2
    os.utime(path, (future, future))
    assert list(load_colors(path)["name"]) == ["Dark Red"]
