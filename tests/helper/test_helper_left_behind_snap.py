"""Seam 2: the Left-behind Entries step also runs after a snap Removal (any Source).

The fake snapd does not delete the snap's files, so what a snap Removal newly leaves dangling
is tested on the selection rule itself (points_into over a snap's Footprint).
"""

import pytest

from karmel.backends.left_behind import find_left_behind
from karmel.core.model import CleanupKind
from karmel.helper.left_behind_cleanup import apt_footprint, points_into, snap_footprint
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.support.snap_helper import run_snap_helper, snap_plan


@pytest.fixture
def snapd(snapd):
    snapd.add_snap("bitwarden", launcher=True)
    return snapd


def test_confirmed_entries_are_removed_after_a_snap_removal(tmp_path, snapd):
    home = tmp_path / "home"
    gone = home / ".config/autostart/old.desktop"
    gone.parent.mkdir(parents=True)
    gone.write_text("[Desktop Entry]\nType=Application\nName=X\nExec=/opt/gone/prog\n")
    wants = tmp_path / "etc/systemd/system/multi-user.target.wants/gone.service"
    wants.parent.mkdir(parents=True)
    wants.symlink_to("/usr/lib/systemd/system/gone.service")
    plan = snap_plan(snapd, "bitwarden", system_root=tmp_path, home=home)
    assert CleanupKind.LEFT_BEHIND.name.lower() in plan.steps  # ticked by default, as in the Preview

    result = run_snap_helper(tmp_path, snapd, plan, env={"KARMEL_HELPER_TEST_HOME": str(home)})

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert not gone.exists() and not wants.is_symlink()
    (step,) = result.result["steps"]
    assert step["name"] == "left_behind" and step["outcome"] == "done"
    assert sorted(step["cleaned"]) == sorted([str(gone), str(wants)])
    (entry,) = read_history(tmp_path / "var/lib/karmel/history.jsonl")
    assert [s.name for s in entry.steps if s.cleaned] == ["left_behind"]


def test_a_snaps_files_are_what_its_new_dangling_entries_must_point_into(fs):
    fs.launcher("~/.config/autostart/a.desktop", exec_="env X=1 /snap/bin/bitwarden")
    fs.launcher("~/.config/autostart/b.desktop", exec_="/snap/bin/bitwarden.cli")
    fs.launcher("~/.config/autostart/c.desktop", exec_="/snap/bin/other")
    fs.file("~/.config/mimeapps.list", b"[Default Applications]\na/b=bitwarden_bitwarden.desktop;\nc/d=other_other.desktop;\n")
    footprint = snap_footprint("bitwarden", ())

    hits = [(e.path.name, e.detail) for e in find_left_behind(fs.root, fs.home)
            if points_into(e, fs.root, footprint)]

    assert sorted(hits) == [("a.desktop", ""), ("b.desktop", ""), ("mimeapps.list", "a/b: bitwarden_bitwarden.desktop")]


def test_a_link_to_a_merged_usr_spelling_of_the_removed_packages_unit_points_into_its_files(fs):
    fs.dpkg_owns("/usr/lib/systemd/system/app.service")  # the package's .list, as pkg0.list
    fs.symlink("etc/systemd/system/multi-user.target.wants/app.service", "/lib/systemd/system/app.service")
    (entry,) = find_left_behind(fs.root, fs.home)

    assert points_into(entry, fs.root, apt_footprint(fs.root, "pkg0", ()))
    assert not points_into(entry, fs.root, apt_footprint(fs.root, "other", ()))
