"""Confirming a Preview in the real dialog, with a fake pkexec and the helper in test mode."""

import shutil
import subprocess
import sys

import pytest

from karmel.backends.apt import AptBackend
from tests.support.helper_run import REPO

pytestmark = pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="xvfb-run is needed")


def run_dialog(mode, root) -> str:
    bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []
    result = subprocess.run(
        ["xvfb-run", "-a", *bus, sys.executable, "-m", "tests.support.dialog_flow_driver", mode, str(root)],
        capture_output=True, text=True, timeout=60, cwd=REPO)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()  # the outcome's description can span lines
    start = next(i for i, line in enumerate(lines) if line.startswith(("OUTCOME", "TIMEOUT")))
    end = next((i for i in range(start + 1, len(lines)) if lines[i] == "OUTCOME_END"), len(lines))
    return "\n".join(lines[start:end])


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    return apt_root.build()


def test_confirming_removes_the_item_and_tells_the_window_to_rescan(root):
    line = run_dialog("ok", root)

    assert line == ("OUTCOME Removed | 2 items were removed (app, lib). No space was freed. | removed callback: True")
    assert AptBackend(root).list_items() == []


def test_a_dismissed_password_dialog_leaves_everything_and_says_so(root):
    line = run_dialog("dismissed", root)

    assert line == ("OUTCOME Nothing changed | The password dialog was dismissed, "
                    "so nothing changed. | removed callback: False")
    assert {i.name for i in AptBackend(root).list_items()} == {"app", "lib"}
