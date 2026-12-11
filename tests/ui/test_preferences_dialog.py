"""The Preferences dialog adds and removes AppImage folders, saves them, and asks for a rescan."""

import shutil
import subprocess
import sys

import pytest

from karmel.preferences import Preferences
from tests.support.helper_run import REPO

pytestmark = pytest.mark.skipif(not shutil.which("xvfb-run"), reason="needs xvfb-run")


def test_adding_and_removing_a_folder_updates_the_list_the_file_and_asks_for_a_rescan(tmp_path):
    prefs = tmp_path / "prefs.json"
    bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []

    run = subprocess.run(["xvfb-run", "-a", *bus, sys.executable, "-m", "tests.support.preferences_driver",
                          str(prefs), str(tmp_path / "Tools")], capture_output=True, text=True, timeout=60, cwd=REPO)

    assert run.returncode == 0, run.stderr
    lines = [line for line in run.stdout.splitlines() if line.startswith(("ADDED", "REMOVED"))]
    assert lines == [f"ADDED ['{tmp_path / 'Tools'}'] 1", "REMOVED [] 2"]
    assert Preferences(prefs).appimage_folders == []
