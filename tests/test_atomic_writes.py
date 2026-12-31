"""Atomic writes: no truncated files, zero-byte cache treated as missing."""
import os

import pytest

from core.infrastructure.paths import atomic_write_bytes, atomic_write_text
from core.parts import images


def test_atomic_write_replaces_and_leaves_no_temp(tmp_path):
    target = tmp_path / "sub" / "file.txt"
    atomic_write_text(target, "first")
    atomic_write_text(target, "second")
    assert target.read_text() == "second"
    assert [p.name for p in target.parent.iterdir()] == ["file.txt"]


def test_failed_atomic_write_keeps_previous_content(tmp_path, monkeypatch):
    target = tmp_path / "file.bin"
    atomic_write_bytes(target, b"good")
    real_replace = os.replace
    def boom(src, dst):
        raise OSError("crash before rename")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write_bytes(target, b"partial")
    monkeypatch.setattr(os, "replace", real_replace)
    assert target.read_bytes() == b"good"
    assert [p.name for p in tmp_path.iterdir()] == ["file.bin"]


def test_zero_byte_cache_image_is_refetched(tmp_path, monkeypatch):
    cache = tmp_path / "cache"; cache.mkdir()
    (cache / "3001.png").write_bytes(b"")  # interrupted download leftover
    monkeypatch.setattr(images, "fetch_image_bytes_status",
                        lambda *a, **k: (b"PNGDATA", "ok"))
    results, stats = images.get_cached_images_batch(
        ["3001"], cache, user_data_dir=tmp_path)
    assert results == {"3001": str(cache / "3001.png")}
    assert (cache / "3001.png").read_bytes() == b"PNGDATA"
    assert stats["ba_downloaded"] == 1
