"""Shared test helpers.

The core logic imports Streamlit (for ``st.cache_data``), so tests run
outside a Streamlit server: cache decorators become pass-throughs and
``st.session_state`` is an empty mapping. Tests must not touch the network
or the real ``user_data``/``cache``/``resources`` folders — use ``tmp_path``.
"""

import io


class FakeUpload(io.BytesIO):
    """Minimal stand-in for a Streamlit UploadedFile."""

    def __init__(self, data: bytes, name: str):
        super().__init__(data)
        self.name = name

    @property
    def size(self) -> int:
        return len(self.getvalue())


def csv_upload(text: str, name: str = "parts.csv", encoding: str = "utf-8") -> FakeUpload:
    return FakeUpload(text.encode(encoding), name)
