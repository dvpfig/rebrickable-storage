"""Fail if a release tag does not match APP_VERSION in core/version.py.

Usage: python scripts/check_release_version.py v0.12.0
Used by the release workflow before any image is built or pushed, so a
mistyped tag can never publish a mislabelled image.
"""
import re
import sys
from pathlib import Path


def app_version(version_file: Path) -> str:
    match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', version_file.read_text())
    if not match:
        raise ValueError(f"No APP_VERSION found in {version_file}")
    return match.group(1)


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    tag = argv[1].lstrip("v")
    version = app_version(Path(__file__).parent.parent / "core" / "version.py")
    if tag != version:
        print(f"Release tag {argv[1]!r} does not match APP_VERSION {version!r}. "
              "Bump core/version.py (and CHANGELOG.md) or fix the tag.")
        return 1
    print(f"Release tag matches APP_VERSION {version}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
