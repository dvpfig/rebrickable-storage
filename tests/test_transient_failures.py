"""Transient failures must not be recorded as permanent not-found."""
import openpyxl
import pytest
import requests

from core.external import ba_part_mappings as ba
from core.parts import images


class FakeResponse:
    def __init__(self, status_code=200, text="", content=b"", headers=None):
        self.status_code = status_code
        self.text = text
        self.content = content
        self.headers = headers or {}


# ------------------------------------------------------------- BA phase 2

def test_get_rebrickable_parts_raises_on_transient(monkeypatch):
    monkeypatch.setattr(ba.requests, "get", lambda *a, **k: FakeResponse(503))
    with pytest.raises(ba.FetchError):
        ba.get_rebrickable_parts("3001")
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(ba.requests, "get", boom)
    with pytest.raises(ba.FetchError):
        ba.get_rebrickable_parts("3001")


def test_get_rebrickable_parts_empty_only_when_definitive(monkeypatch):
    monkeypatch.setattr(ba.requests, "get", lambda *a, **k: FakeResponse(404))
    assert ba.get_rebrickable_parts("3001") == []
    monkeypatch.setattr(ba.requests, "get",
                        lambda *a, **k: FakeResponse(200, text="<html>no section</html>"))
    assert ba.get_rebrickable_parts("3001") == []


def _workbook(tmp_path):
    path = tmp_path / "base_part_mapping_2026-01-01.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["BA partnum", "BA partname", "RB part_1"])
    ws.append(["3001", "Brick 2x4", None])
    ws.append(["3002", "Brick 2x3", None])
    wb.save(path)
    wb.close()
    return path


def test_phase2_transient_failure_leaves_row_for_retry(tmp_path, monkeypatch):
    path = _workbook(tmp_path)
    def flaky(part, log_callback=None):
        if part == "3001":
            raise ba.FetchError("HTTP 503")
        return ["3002"]
    monkeypatch.setattr(ba, "get_rebrickable_parts", flaky)
    stats = ba.fetch_rebrickable_mappings(path)
    assert stats["failed"] == 1
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    assert ws.cell(row=2, column=3).value is None       # not "N/A": retried next run
    assert ws.cell(row=3, column=3).value == "3002"
    wb.close()


def test_phase1_failed_page_does_not_advance_progress(tmp_path, monkeypatch):
    path = tmp_path / "base_part_mapping_2026-01-01.xlsx"
    monkeypatch.setattr(ba, "TOTAL_PAGES", 2)
    monkeypatch.setattr(ba, "fetch_ba_parts_from_page",
                        lambda page, *a, **k: 5 if page == 1 else None)
    stats = ba.fetch_all_ba_parts(path)
    assert stats["failed"] == 1
    progress = path.with_suffix(".progress.json")
    import json
    assert json.loads(progress.read_text())["last_page_completed"] == 1


# ------------------------------------------------------------------ images

def test_fetch_image_bytes_status(monkeypatch):
    monkeypatch.setattr(images.requests, "get", lambda *a, **k: FakeResponse(404))
    assert images.fetch_image_bytes_status("http://x/1.png") == (None, "missing")
    monkeypatch.setattr(images.requests, "get", lambda *a, **k: FakeResponse(503))
    assert images.fetch_image_bytes_status("http://x/1.png") == (None, "error")
    monkeypatch.setattr(images.requests, "get",
                        lambda *a, **k: FakeResponse(200, content=b"<html>", headers={"Content-Type": "text/html"}))
    assert images.fetch_image_bytes_status("http://x/1.png") == (None, "error")
    monkeypatch.setattr(images.requests, "get",
                        lambda *a, **k: FakeResponse(200, content=b"PNG", headers={"Content-Type": "image/png"}))
    assert images.fetch_image_bytes_status("http://x/1.png") == (b"PNG", "ok")


def test_ba_transient_failure_not_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "fetch_image_bytes_status", lambda *a, **k: (None, "error"))
    unavailable = set()
    _, path, source = images._fetch_single_image(
        "3001", tmp_path, unavailable_images=unavailable)
    assert (path, source) == ("", "ba_error")
    assert unavailable == set()


def test_ba_404_without_api_key_is_ba_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "fetch_image_bytes_status", lambda *a, **k: (None, "missing"))
    _, _, source = images._fetch_single_image("3001", tmp_path, unavailable_images=set())
    assert source == "no_rb_api"


def test_cached_image_wins_over_unavailable_mark(tmp_path):
    cache = tmp_path / "cache"; cache.mkdir()
    (cache / "3001.png").write_bytes(b"PNG")
    user = tmp_path / "user"; user.mkdir()
    images._save_unavailable_images({"3001"}, user)
    images._save_ba_unavailable_images({"3001"}, user)
    results, _ = images.get_cached_images_batch(
        ["3001"], cache, user_data_dir=user)
    assert results == {"3001": str(cache / "3001.png")}
    assert images._load_unavailable_images(user) == set()
    assert images._load_ba_unavailable_images(user) == set()
