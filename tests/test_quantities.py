"""Quantity validation and wanted allocation."""
import pandas as pd
import pytest

from core.data.preprocess import (
    NamedBytes,
    load_collection_files,
    load_wanted_files,
    merge_wanted_collection,
    parse_quantities,
)
from core.state.progress import allocated_wanted


def test_parse_quantities_rejects_bad_values():
    for bad in (["2.9"], ["-3"], ["abc"], [""], ["0"]):
        with pytest.raises(ValueError, match="invalid quantities"):
            parse_quantities(pd.Series(bad), "wanted.csv", allow_zero=False)
    assert list(parse_quantities(pd.Series(["4.0", "2"]), "w.csv", allow_zero=False)) == [4, 2]
    assert list(parse_quantities(pd.Series(["0", "3"]), "c.csv", allow_zero=True)) == [0, 3]


def test_loaders_reject_bad_quantities():
    wanted = NamedBytes(b"Part,Color,Quantity\n3001,4,-3\n3001,4,3\n", "w.csv")
    with pytest.raises(ValueError, match="invalid quantities"):
        load_wanted_files([wanted])
    collection = NamedBytes(b"Part,Color,Quantity,Location\n3001,4,2.9,Box A\n", "c.csv")
    with pytest.raises(ValueError, match="invalid quantities"):
        load_collection_files([collection])


def test_zero_quantity_collection_rows_dropped():
    collection = NamedBytes(
        b"Part,Color,Quantity,Location\n3001,4,0,Box A\n3001,4,2,Box B\n", "c.csv")
    df = load_collection_files([collection])
    assert list(df["Location"]) == ["Box B"]


def test_merge_ignores_nonpositive_quantities():
    wanted = pd.DataFrame({"Part": ["3001", "3002"], "Color": ["4", "1"],
                           "Quantity_wanted": [2, 0]})
    collection = pd.DataFrame({
        "Part": ["3001", "3001"], "Color": ["4", "4"], "Quantity": [0, 2],
        "Location": ["Box A", "Box B"], "Second_location": ["", ""]})
    merged = merge_wanted_collection(wanted, collection, {})
    assert set(merged["Part"]) == {"3001"}
    assert list(merged["Location"]) == ["Box B"]


def test_allocated_wanted_sums_to_true_total():
    merged = pd.DataFrame([
        ("3001", "4", "Box A", 5, 3, 0),
        ("3001", "4", "Box B", 5, 4, 0),
        ("3002", "1", "Box A", 2, 1, 0),
        ("3003", "1", "❌ Not Found", 3, 0, 0),
    ], columns=["Part", "Color", "Location", "Quantity_wanted",
                "Quantity_have", "Quantity_similar"])
    allocated = allocated_wanted(merged)
    assert list(allocated) == [3, 2, 2, 3]  # shortfall on the line's last row
    assert allocated.sum() == 10
