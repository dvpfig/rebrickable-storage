"""Upload validators, HTML sanitising, colour distance and progress maths."""

import pandas as pd
import pytest

from conftest import FakeUpload, csv_upload
from core.auth.security import sanitize_html, validate_csv_file, validate_image_file
from core.data.color_similarity import calculate_color_distance, rgb_to_lab
from core.state.find_wanted_parts import missing_quantities
from core.state.progress import overall_progress

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def test_validate_csv_file_with_explicit_limit():
    ok, _ = validate_csv_file(csv_upload("Part,Color,Quantity\n3001,4,2\n"), max_size_mb=1.0)
    assert ok
    ok, msg = validate_csv_file(csv_upload("x" * 2048, "big.csv"), max_size_mb=0.001)
    assert not ok and "too large" in msg
    ok, msg = validate_csv_file(csv_upload("hello", "parts.txt"), max_size_mb=1.0)
    assert not ok and "extension" in msg


def test_validate_csv_file_default_limit_does_not_crash(monkeypatch):
    """Regression: ui/sections/sets.py calls this without max_size_mb."""
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "1.0")
    ok, _ = validate_csv_file(csv_upload("Part,Color,Quantity\n3001,4,2\n"))
    assert ok


def test_validate_image_file_magic_bytes():
    assert validate_image_file(FakeUpload(PNG_BYTES, "part.png"))[0]
    assert validate_image_file(FakeUpload(JPEG_BYTES, "part.jpg"))[0]
    # extension/content mismatch and non-image content are rejected
    assert not validate_image_file(FakeUpload(JPEG_BYTES, "part.png"))[0]
    assert not validate_image_file(FakeUpload(b"not an image", "part.png"))[0]
    assert not validate_image_file(FakeUpload(PNG_BYTES, "part.gif"))[0]


def test_sanitize_html_escapes():
    assert sanitize_html('<script>alert("x")</script>') == (
        "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;"
    )
    assert sanitize_html(None) == ""


def test_rgb_to_lab_black_and_white():
    assert rgb_to_lab("000000") == pytest.approx((0, 0, 0), abs=0.01)
    lightness, _, _ = rgb_to_lab("#FFFFFF")
    assert lightness == pytest.approx(100, abs=0.1)


def test_color_distance():
    assert calculate_color_distance("FF0000", "FF0000") == pytest.approx(0)
    assert calculate_color_distance("FF0000", "00FF00") > 50
    # transparent vs opaque is never "similar"
    assert calculate_color_distance("FF0000", "FF0000", is_trans1=True) == 1000.0
    assert calculate_color_distance("not-a-color", "FF0000") == 1000.0


def _merged(rows):
    return pd.DataFrame(rows, columns=[
        "Part", "Color", "Location", "Quantity_wanted",
        "Quantity_have", "Quantity_similar", "Found",
    ])


def test_missing_quantities_counts_exact_and_similar():
    merged = _merged([
        ("3001", "4", "Box A", 5, 2, 1, 0),
        ("3001", "4", "Box B", 5, 1, 0, 0),
        ("3002", "1", "❌ Not Found", 3, 0, 0, 0),
    ])
    assert missing_quantities(merged) == {("3001", "4"): 1, ("3002", "1"): 3}
    assert missing_quantities(pd.DataFrame()) == {}


def test_overall_progress_caps_found_at_wanted():
    merged = _merged([
        ("3001", "4", "Box A", 5, 5, 0, 4),
        ("3001", "4", "Box B", 5, 5, 0, 4),   # same line, second location
        ("3002", "1", "❌ Not Found", 3, 0, 0, 0),
    ])
    progress = overall_progress(merged)
    assert progress == {
        "found": 5, "wanted": 8, "lines": 2,
        "lines_done": 1, "not_found_lines": 1,
    }
    # pieces found in owned sets count too, capped per line
    lookup = {"1": {"name": "Red"}, "4": {"name": "Blue"}}
    assert overall_progress(merged, {("3002", "Red", "31147-1"): 10}, lookup)["found"] == 8
    # over-finding one line in sets must not mask another missing line
    masked = _merged([
        ("3001", "4", "Box A", 2, 2, 0, 2),
        ("3002", "1", "❌ Not Found", 2, 0, 0, 0),
    ])
    progress = overall_progress(masked, {("3001", "Blue", "31147-1"): 2}, lookup)
    assert progress["found"] == 2 and progress["lines_done"] == 1
    assert overall_progress(None)["wanted"] == 0
