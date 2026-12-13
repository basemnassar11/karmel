"""The repository as people see it on GitHub: its licence text and its name. Seam: the files git tracks."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_the_repository_ships_the_gpl_3_licence_text():
    text = (REPO / "LICENSE").read_text()
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Version 3, 29 June 2007" in text


def test_no_tracked_file_still_names_the_repository_by_its_old_name():
    old_name = b"ubuntu-pm-" + b"karmel"  # split, so this file does not match itself
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True,
                             capture_output=True).stdout.decode().split("\0")
    stale = [f for f in tracked if f and (REPO / f).is_file() and old_name in (REPO / f).read_bytes()]
    assert stale == []
