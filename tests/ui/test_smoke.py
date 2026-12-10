import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(
    shutil.which("xvfb-run") is None, reason="xvfb-run is needed for a headless window"
)


def test_startup_shows_the_window(tmp_path):
    # Run in a private virtual display so the test never opens a window on the desktop.
    result = subprocess.run(
        ["xvfb-run", "-a", sys.executable, "-m", "karmel", "--smoke-test"],
        capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "karmel: window shown" in result.stdout
