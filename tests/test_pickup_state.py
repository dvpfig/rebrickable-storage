"""Pickup found-count widget keys are scoped to one pickup list generation."""
from core.infrastructure.session import found_input_key, short_key


def test_found_input_key_changes_with_generation():
    a = found_input_key(0, "3001", "4", "Box A1", 0)
    b = found_input_key(1, "3001", "4", "Box A1", 0)
    assert a != b


def test_found_input_key_stable_within_generation():
    assert found_input_key(3, "3001", 4, "Box A1", 2) == found_input_key(3, "3001", 4, "Box A1", 2)
    # mark/clear-all callbacks build the same key via short_key directly
    assert found_input_key(3, "3001", 4, "Box A1", 2) == short_key(
        "found_input", 3, "3001", 4, "Box A1", 2)
