import subprocess
import sys
from pathlib import Path

from core.version import APP_VERSION

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_release_version.py"


def _run(tag):
    return subprocess.run([sys.executable, str(SCRIPT), tag],
                          capture_output=True, text=True)


def test_matching_tag_passes():
    assert _run(f"v{APP_VERSION}").returncode == 0


def test_mismatched_tag_fails():
    result = _run("v9.9.9")
    assert result.returncode == 1
    assert "does not match" in result.stdout
