"""Set-number normalisation and SetsManager metadata handling."""

import io
import json

import pytest

from core.data.sets import SetsManager, _atomic_write_json, normalize_set_number


@pytest.mark.parametrize("raw,expected", [
    ("31147", "31147-1"),
    ("31147-1", "31147-1"),
    (" 10294-1 ", "10294-1"),
    ("fig-012345-1", "fig-012345-1"),
    (31147, "31147-1"),
])
def test_normalize_set_number(raw, expected):
    assert normalize_set_number(raw) == expected


@pytest.mark.parametrize("raw", ["", "nan", "../31147", "31147/1", "31147 1", "a" * 41])
def test_normalize_set_number_rejects_unsafe(raw):
    with pytest.raises(ValueError):
        normalize_set_number(raw)


def test_atomic_write_json_roundtrip_and_no_temp_left(tmp_path):
    target = tmp_path / "sub" / "data.json"
    _atomic_write_json(target, {"sets": [1, 2], "name": "caixa"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"sets": [1, 2], "name": "caixa"}
    assert list(target.parent.glob("*.tmp")) == []


@pytest.fixture
def manager(tmp_path):
    return SetsManager(tmp_path / "user", tmp_path / "cache" / "set_inventories")


def test_load_sets_from_csv(manager):
    csv = io.BytesIO(
        b"Set Number,Quantity,Includes spares,Inventory ver\n"
        b"31147,2,true,1\n"
        b"10294-1,1,false,2\n"
    )
    sets = manager.load_sets_from_csv(csv, "my-sets.csv")
    assert [(s["set_number"], s["quantity"], s["includes_spares"]) for s in sets] == [
        ("31147-1", 2, True),
        ("10294-1", 1, False),
    ]
    assert all(s["source_csv"] == "my-sets.csv" for s in sets)


def test_load_sets_from_csv_rejects_invalid_rows(manager):
    all_bad = io.BytesIO(
        b"Set Number,Quantity,Includes spares,Inventory ver\n../../etc,1,true,1\n"
    )
    with pytest.raises(ValueError, match="no valid sets"):
        manager.load_sets_from_csv(all_bad, "bad.csv")

    mixed = io.BytesIO(
        b"Set Number,Quantity,Includes spares,Inventory ver\n"
        b"31147-1,1,true,1\n../../etc,1,true,1\n"
    )
    with pytest.raises(ValueError, match="invalid set number"):
        manager.load_sets_from_csv(mixed, "mixed.csv")


def test_load_sets_from_csv_missing_columns(manager):
    csv = io.BytesIO(b"Part,Color,Quantity\n3001,4,2\n")
    with pytest.raises(ValueError, match="Missing columns"):
        manager.load_sets_from_csv(csv, "parts.csv")


def test_metadata_roundtrip(manager):
    assert manager.load_sets_metadata() == []
    sets = [{"set_number": "31147-1", "quantity": 1}]
    manager.save_sets_metadata(sets)
    assert manager.load_sets_metadata() == sets


def test_corrupt_metadata_is_kept_aside_not_overwritten(manager):
    manager.sets_metadata_file.parent.mkdir(parents=True, exist_ok=True)
    manager.sets_metadata_file.write_text("{not json", encoding="utf-8")
    assert manager.load_sets_metadata() == []
    backups = list(manager.sets_metadata_file.parent.glob("collection_sets.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not json"
