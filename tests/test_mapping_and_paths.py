"""Custom RB->BA mapping wildcards and safe upload filenames."""

import pandas as pd
import pytest

from core.infrastructure.paths import safe_filename
from core.parts.custom_mapping import (
    apply_custom_mapping,
    build_custom_mapping_dict,
    match_wildcard_pattern,
)


@pytest.mark.parametrize("part,pattern,expected", [
    ("973c12", "973?**", True),      # ? = one letter, ** = digits
    ("97312", "973?**", False),      # ? must be a letter
    ("973c1", "973?*", True),        # * = exactly one digit
    ("973c12", "973?*", False),
    ("3626apr1234", "3626?pr****", True),
    ("3001", "3001", True),
    ("3001b", "3001", False),
    ("3001", "300?", False),         # ? does not match a digit
])
def test_match_wildcard_pattern(part, pattern, expected):
    assert match_wildcard_pattern(part, pattern) is expected


def test_custom_mapping_exact_beats_pattern_and_falls_back():
    df = pd.DataFrame([
        {"BA partnum": "BA-EXACT", "RB pattern 1": "973c12"},
        {"BA partnum": "BA-PATTERN", "RB pattern 1": "973?**"},
        {"BA partnum": "", "RB pattern 1": "3001"},          # skipped: no BA part
        {"BA partnum": "BA-OTHER", "RB pattern 2": "3002"},  # pattern columns 1-4
    ])
    mapping = build_custom_mapping_dict(df)
    assert apply_custom_mapping("973c12", mapping) == "BA-EXACT"
    assert apply_custom_mapping("973a99", mapping) == "BA-PATTERN"
    assert apply_custom_mapping("3002", mapping) == "BA-OTHER"
    assert apply_custom_mapping("9999", mapping) == "9999"


@pytest.mark.parametrize("raw,expected", [
    ("parts.csv", "parts.csv"),
    ("../../etc/passwd.csv", "passwd.csv"),
    ("..\\..\\windows\\parts.csv", "parts.csv"),
    (".hidden.csv", "hidden.csv"),
    ("my parts (final).csv", "my parts (final).csv"),
    ("a/b/c.csv", "c.csv"),
    ("", "upload.csv"),
    ("...", "upload.csv"),
])
def test_safe_filename(raw, expected):
    assert safe_filename(raw) == expected


def test_safe_filename_truncates_long_names():
    assert len(safe_filename("x" * 300 + ".csv")) == 120
