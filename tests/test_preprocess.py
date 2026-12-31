"""CSV loading, validation and wanted/collection matching."""

import pandas as pd
import pytest

from conftest import csv_upload
from core.data.preprocess import (
    NO_LOCATION,
    NOT_FOUND,
    NamedBytes,
    load_collection_files,
    load_wanted_files,
    merge_wanted_collection,
    read_csv_text,
    validate_collection_csv,
)


def named(text: str, name: str = "wanted.csv") -> NamedBytes:
    return NamedBytes(text.encode("utf-8"), name)


# ---------------------------------------------------------------------------
# read_csv_text
# ---------------------------------------------------------------------------

def test_read_csv_semicolon_and_bom():
    df = read_csv_text(named("\ufeffPart;Color;Quantity\n3001;4;2\n"))
    assert list(df.columns) == ["Part", "Color", "Quantity"]
    assert df.iloc[0]["Part"] == "3001"


def test_read_csv_windows_1252():
    data = "Part,Color,Quantity,Location\n3001,4,2,Caixa ção\n".encode("cp1252")
    df = read_csv_text(NamedBytes(data, "colecao.csv"))
    assert df.iloc[0]["Location"] == "Caixa ção"


def test_read_csv_keeps_everything_as_text():
    df = read_csv_text(named("Part,Color,Quantity\n003001,04,2\n"))
    assert df.iloc[0]["Part"] == "003001"
    assert df.iloc[0]["Color"] == "04"


# ---------------------------------------------------------------------------
# validate_collection_csv
# ---------------------------------------------------------------------------

def test_validate_collection_ok_with_location():
    ok, error, warnings, rows = validate_collection_csv(
        csv_upload("Part,Color,Quantity,Location\n3001,4,2,Box A\n")
    )
    assert ok and error == "" and warnings == [] and rows == 1


def test_validate_collection_warns_without_location():
    ok, _, warnings, _ = validate_collection_csv(csv_upload("Part,Color,Quantity\n3001,4,2\n"))
    assert ok
    assert any("Location" in w for w in warnings)


def test_validate_collection_rejects_sets_list_with_hint():
    ok, error, _, _ = validate_collection_csv(
        csv_upload("Set Number,Quantity,Includes spares,Inventory ver\n31147-1,1,true,1\n")
    )
    assert not ok
    assert "sets list" in error


def test_validate_collection_rejects_missing_columns_and_empty():
    ok, error, _, _ = validate_collection_csv(csv_upload("Part,Quantity\n3001,2\n"))
    assert not ok and "Color" in error

    ok, error, _, _ = validate_collection_csv(csv_upload("Part,Color,Quantity\n"))
    assert not ok and "no parts" in error


# ---------------------------------------------------------------------------
# load_wanted_files / load_collection_files
# ---------------------------------------------------------------------------

def test_load_wanted_aggregates_duplicates_and_normalises_color():
    wanted = load_wanted_files([
        named("Part,Color,Quantity\n3001,4.0,2\n3001,4,3\n3002,1,1\n", "a.csv"),
        named("Part,Color,Quantity\n3002,1,4\n", "b.csv"),
    ])
    rows = {(r.Part, r.Color): r.Quantity_wanted for r in wanted.itertuples()}
    assert rows == {("3001", "4"): 5, ("3002", "1"): 5}


def test_load_wanted_exclude_spares():
    files = [named("Part,Color,Quantity,Is Spare\n3001,4,2,false\n3001,4,1,true\n")]
    assert load_wanted_files(files, exclude_spares=False).iloc[0]["Quantity_wanted"] == 3
    assert load_wanted_files(files, exclude_spares=True).iloc[0]["Quantity_wanted"] == 2


def test_load_wanted_missing_column_raises():
    with pytest.raises(ValueError, match="missing required columns"):
        load_wanted_files([named("Part,Quantity\n3001,2\n")])


def test_load_collection_aggregates_per_location_and_keeps_notes():
    collection = load_collection_files([
        named(
            "Part,Color,Quantity,Location,Notes\n"
            "3001,4,2,Box A,drawer 1\n"
            "3001,4,3,Box A,\n"
            "3001,4,1,Box B,\n"
            "3002,1,5,,\n",
            "collection.csv",
        )
    ])
    by_loc = {(r.Part, str(r.Location)): r for r in collection.itertuples()}
    assert by_loc[("3001", "Box A")].Quantity == 5
    assert by_loc[("3001", "Box A")].Second_location == "drawer 1"
    assert by_loc[("3001", "Box B")].Quantity == 1
    # blank location becomes NA (rendered as "No location" later)
    no_loc = collection[collection["Part"] == "3002"].iloc[0]
    assert pd.isna(no_loc["Location"])


# ---------------------------------------------------------------------------
# merge_wanted_collection
# ---------------------------------------------------------------------------

def _wanted(rows):
    return pd.DataFrame(rows, columns=["Part", "Color", "Quantity_wanted"])


def _collection(rows):
    return pd.DataFrame(
        rows, columns=["Part", "Color", "Quantity", "Location", "Second_location"]
    )


def test_merge_exact_match_per_location():
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 5)]),
        _collection([
            ("3001", "4", 3, "Box A", ""),
            ("3001", "4", 4, "Box B", ""),
        ]),
    )
    assert sorted(merged["Location"]) == ["Box A", "Box B"]
    assert merged["Available"].all()
    assert sorted(merged["Quantity_have"]) == [3, 4]
    assert (merged["Quantity_wanted"] == 5).all()


def test_merge_not_found_and_other_colour():
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 2), ("9999", "1", 1)]),
        _collection([("3001", "1", 7, "Box A", "")]),  # right part, wrong colour
    )
    other = merged[merged["Part"] == "3001"].iloc[0]
    assert other["Location"] == "Box A"
    assert not other["Available"] and other["Quantity_have"] == 0

    missing = merged[merged["Part"] == "9999"].iloc[0]
    assert missing["Location"] == NOT_FOUND
    assert not missing["Available"]


def test_merge_similar_parts_same_and_other_location():
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 5)]),
        _collection([
            ("3001", "4", 2, "Box A", ""),
            ("3001b", "4", 3, "Box A", ""),   # similar, same location
            ("3001b", "4", 1, "Box B", ""),   # similar, other location
        ]),
        rb_to_similar_mapping={"3001": ["3001b"]},
    )
    by_loc = {r.Location: r for r in merged.itertuples()}
    assert by_loc["Box A"].Quantity_have == 2
    assert by_loc["Box A"].Quantity_similar == 3
    assert by_loc["Box A"].Replacement_parts == "3001b"
    # Similar stock is allocated up to the remaining need (5 - 2 exact = 3,
    # filled from Box A), so Box B's extra similar piece is not promised.
    assert "Box B" not in by_loc


def test_merge_blank_location_becomes_no_location():
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 1)]),
        _collection([("3001", "4", 1, "", "")]),
    )
    assert merged.iloc[0]["Location"] == NO_LOCATION


def test_merge_result_unique_per_part_color_location():
    merged = merge_wanted_collection(
        _wanted([("3001", "4", 5), ("3001", "4", 1)]),
        _collection([("3001", "4", 2, "Box A", ""), ("3001", "4", 1, "Box A", "")]),
    )
    assert len(merged) == 1
    assert merged.iloc[0]["Quantity_wanted"] == 6
    assert merged.iloc[0]["Quantity_have"] == 3
