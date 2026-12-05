"""
Sticker sheets (Rebrickable part category "Stickers").

Set inventories list the sticker sheet of a set as a part (e.g. 19775
"Sticker Sheet for Set 75083-1", colour 9999). Nobody keeps those in a parts
collection, so Find Wanted Parts leaves them out by default.

The list of sticker part numbers is built from Rebrickable's public
``parts.csv.gz`` download (no API key needed) and stored as a small text file
in the shared resources folder. Colour 9999 alone is not used: it also covers
flags, foil sheets, playmats and figures.
"""
import csv
import gzip
import io
import logging
import os
import tempfile
import time
from pathlib import Path

import requests
import streamlit as st

logger = logging.getLogger(__name__)

PARTS_CSV_URL = "https://cdn.rebrickable.com/media/downloads/parts.csv.gz"
STICKER_CATEGORY_IDS = {"58"}  # Rebrickable part_categories.csv: 58 = Stickers
FILE_NAME = "rb_sticker_parts.txt"
_RETRY_AFTER_S = 3600
_last_failed_download = 0.0


def sticker_parts_path(resources_dir: Path) -> Path:
    return Path(resources_dir) / FILE_NAME


def download_sticker_parts(path: Path) -> int:
    """
    Download Rebrickable's parts list and store the sticker part numbers.

    Returns:
        Number of sticker parts written (0 on failure).
    """
    global _last_failed_download
    try:
        response = requests.get(PARTS_CSV_URL, timeout=60)
        response.raise_for_status()
        text = gzip.decompress(response.content).decode("utf-8")
        parts = sorted({
            row["part_num"].strip()
            for row in csv.DictReader(io.StringIO(text))
            if str(row.get("part_cat_id", "")).strip() in STICKER_CATEGORY_IDS and row.get("part_num")
        })
        if not parts:
            raise ValueError("no sticker parts found in parts.csv")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".stickers.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(parts) + "\n")
        os.replace(tmp, path)
        _load_sticker_parts.clear()
        logger.info("Saved %d sticker parts to %s", len(parts), path)
        return len(parts)
    except Exception as e:
        _last_failed_download = time.time()
        logger.warning("Could not download the sticker parts list: %s", e)
        return 0


@st.cache_data(show_spinner=False)
def _load_sticker_parts(path_str: str, mtime: float) -> frozenset:
    with open(path_str, encoding="utf-8") as f:
        return frozenset(line.strip() for line in f if line.strip())


def load_sticker_parts(resources_dir: Path, auto_download: bool = True) -> frozenset:
    """
    Sticker part numbers; downloaded once when the file is missing
    (a failed download is retried after an hour at the earliest).
    """
    path = sticker_parts_path(resources_dir)
    if not path.exists():
        if not auto_download or time.time() - _last_failed_download < _RETRY_AFTER_S:
            return frozenset()
        if not download_sticker_parts(path):
            return frozenset()
    try:
        return _load_sticker_parts(str(path), path.stat().st_mtime)
    except OSError:
        return frozenset()
