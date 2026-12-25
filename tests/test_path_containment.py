"""User-supplied names must never escape their directory."""
import zipfile

import pytest

from core.infrastructure.paths import contained_path
from core.labels.lbx_merger import LbxMerger
from core.parts import images
from core.state.progress_manager import ProgressManager


def test_contained_path(tmp_path):
    assert contained_path(tmp_path, "a.png") == (tmp_path / "a.png").resolve()
    assert contained_path(tmp_path, "sub/a.png") is not None
    assert contained_path(tmp_path, "../escape.png") is None
    assert contained_path(tmp_path, "../../etc/passwd") is None
    assert contained_path(tmp_path, "/etc/passwd") is None
    assert contained_path(tmp_path, "sub/../../escape.png") is None


def test_progress_traversal_blocked(tmp_path):
    progress_dir = tmp_path / "progress"
    progress_dir.mkdir()
    victim = tmp_path / "victim.json"
    victim.write_text("{}")
    pm = ProgressManager(progress_dir)
    pm.delete_progress("../victim.json")
    assert victim.exists()
    with pytest.raises(FileNotFoundError):
        pm.load_progress("../victim.json")
    with pytest.raises(ValueError):
        pm.rename_progress("../victim.json", "new name")


def test_image_part_number_traversal_blocked(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    victim_dir = tmp_path / "victim"
    victim_dir.mkdir()
    (victim_dir / "3001.png").write_bytes(b"PNG")
    evil = "../victim/3001"
    results, _ = images.get_cached_images_batch([evil], cache, user_data_dir=tmp_path)
    assert results == {}
    _, path, source = images._fetch_single_image(evil, cache, unavailable_images=set())
    assert (path, source) == ("", "")


def test_lbx_zip_slip_blocked(tmp_path):
    merger = LbxMerger()
    contents = [{
        "xml_files": {"label.xml": "<label/>"},
        "resources": {"../escaped.txt": b"pwned", "ok.png": b"PNG"},
    }]
    # create_merged_label_xml needs real label XML; stub it for this test
    merger.create_merged_label_xml = lambda c: "<label/>"
    output = tmp_path / "merged.lbx"
    assert merger.merge_zip_based_labels(contents, output) is True
    assert not (tmp_path / "escaped.txt").exists()
    with zipfile.ZipFile(output) as z:
        names = z.namelist()
    assert "ok.png" in names
    assert not any("escaped" in n for n in names)
