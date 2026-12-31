"""Circuit breaker for image fetches; colour-cell HTML escaping."""
import core.parts.images as images
from core.data.colors import render_color_cell


class _Resp:
    def __init__(self, status, content=b"", ctype="image/png"):
        self.status_code = status
        self.content = content
        self.headers = {"Content-Type": ctype}


class _Session:
    def __init__(self, resp):
        self.resp = resp
        self.calls = 0

    def get(self, url, headers=None, timeout=None):
        self.calls += 1
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def setup_function():
    images._breaker_state.clear()


def test_breaker_opens_after_consecutive_failures():
    session = _Session(_Resp(503))
    url = "https://example.invalid/x.png"
    for _ in range(images._BREAKER_THRESHOLD):
        assert images.fetch_image_bytes_status(url, session) == (None, "error")
    calls = session.calls
    # Breaker open: no further requests are made during cooldown
    assert images.fetch_image_bytes_status(url, session) == (None, "error")
    assert session.calls == calls


def test_definitive_answers_reset_breaker():
    url = "https://example.invalid/x.png"
    failing = _Session(_Resp(503))
    for _ in range(images._BREAKER_THRESHOLD - 1):
        images.fetch_image_bytes_status(url, failing)
    assert images.fetch_image_bytes_status(url, _Session(_Resp(404))) == (None, "missing")
    # Counter reset: another threshold-1 failures still go through
    for _ in range(images._BREAKER_THRESHOLD - 1):
        images.fetch_image_bytes_status(url, failing)
    assert failing.calls == 2 * (images._BREAKER_THRESHOLD - 1)


def test_color_cell_escapes_name_and_validates_rgb():
    lookup = {1: {"name": '<script>alert(1)</script>', "rgb": 'x;}</style><script>',
                  "is_trans": False}}
    html = render_color_cell(1, lookup)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "background-color:#000000" in html


def test_color_cell_normal():
    lookup = {4: {"name": "Red", "rgb": "C91A09", "is_trans": False}}
    html = render_color_cell(4, lookup)
    assert "<b>Red</b>" in html and "#C91A09" in html
