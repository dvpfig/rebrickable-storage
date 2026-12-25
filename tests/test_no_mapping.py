"""Find Wanted Parts must work (exact matching) with no BA mapping file."""
from core.parts.mapping import (
    build_ba_to_rb_mapping,
    build_rb_to_similar_parts_mapping,
    load_ba_mapping,
    load_ba_part_names,
)


def test_loaders_accept_missing_mapping():
    assert load_ba_part_names(None) == {}
    assert build_ba_to_rb_mapping(None) == {}
    assert build_rb_to_similar_parts_mapping(None) == {}


def test_mapping_without_file_is_identity():
    mapping = load_ba_mapping(None, None)
    assert mapping.get("3001", "3001") == "3001"
    assert mapping.get("3001pb01", "3001pb01") == "3001pb01"
