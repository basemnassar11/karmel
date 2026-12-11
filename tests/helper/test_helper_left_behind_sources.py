"""Seam 2: the Left-behind Entries step runs after a Removal from any Source (snap, Flatpak, AppImage).

The fake snapd does not delete the snap's files, so what a snap Removal will leave dangling
is tested on the scan itself (find_left_behind with a snap's Footprint as `gone`).
"""

import dataclasses

import pytest

from karmel.backends.left_behind import find_left_behind
from karmel.core.model import CleanupKind
from karmel.backends.footprint import apt_footprint, snap_footprint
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


def newly_dangling(fs, footprint):
    """What removing the footprint's files would leave dangling that is not dangling now."""
    return [e for e in find_left_behind(fs.root, fs.home, gone=footprint) if e not in find_left_behind(fs.root, fs.home)]


def test_a_snaps_files_are_what_its_new_dangling_entries_must_point_into(fs):
    fs.launcher("~/.config/autostart/a.desktop", exec_="env X=1 /snap/bin/bitwarden")
    fs.launcher("~/.config/autostart/b.desktop", exec_="/snap/bin/bitwarden.cli")
    fs.launcher("~/.config/autostart/c.desktop", exec_="/snap/bin/other")
    for program in ("bitwarden", "bitwarden.cli", "other"):
        fs.file(f"/snap/bin/{program}", mode=0o755)  # all there now
    fs.file("~/.local/share/applications/bitwarden_bitwarden.desktop")
    fs.file("~/.local/share/applications/other_other.desktop")
    fs.file("~/.config/mimeapps.list", b"[Default Applications]\na/b=bitwarden_bitwarden.desktop;\nc/d=other_other.desktop;\n")
    footprint = snap_footprint("bitwarden", ())

    hits = [(e.path.name, e.detail) for e in newly_dangling(fs, footprint)]

    assert sorted(hits) == [("a.desktop", ""), ("b.desktop", ""), ("mimeapps.list", "a/b: bitwarden_bitwarden.desktop")]


def test_a_link_to_a_merged_usr_spelling_of_the_removed_packages_unit_points_into_its_files(fs):
    fs.dpkg_owns("/usr/lib/systemd/system/app.service")  # the package's .list, as pkg0.list
    fs.file("/usr/lib/systemd/system/app.service")
    fs.symlink("lib", "usr/lib")  # merged /usr: /lib is /usr/lib
    fs.symlink("etc/systemd/system/multi-user.target.wants/app.service", "/lib/systemd/system/app.service")
    assert find_left_behind(fs.root, fs.home) == ()  # the unit is there

    assert len(newly_dangling(fs, apt_footprint(fs.root, "pkg0", ()))) == 1
    assert newly_dangling(fs, apt_footprint(fs.root, "other", ())) == []


# -- the other Sources: the same step runs after a Flatpak, AppImage or Manual Install Removal ---

def with_left_behind_step(plan):
    return dataclasses.replace(plan, steps=(*plan.steps, "left_behind"))


def test_the_step_runs_after_a_flatpak_removal(tmp_path, apt_root, user_home):
    from tests.helper.test_helper_flatpak import Machine, app

    machine = Machine(tmp_path, apt_root, system=[app("a.Sys")])
    mimeapps = user_home / ".config/mimeapps.list"
    mimeapps.parent.mkdir(parents=True)
    mimeapps.write_text("[Default Applications]\nx/y=a.Sys.desktop;\n")

    result = machine.run(machine.plan("a.Sys", scan=user_home), home=user_home)

    assert result.code == Exit.OK and mimeapps.read_text() == "[Default Applications]\n"
    (step,) = [s for s in result.result["steps"] if s["name"] == "left_behind"]
    assert step["cleaned"] == [f"{mimeapps} (x/y: a.Sys.desktop)"]


def test_the_step_runs_after_an_appimage_removal(fs, user_home):
    from tests.helper.test_helper_files import appimages, run
    from tests.support.helper_run import file_preview_plan

    fs.home = user_home
    fs.appimage("~/Applications/Krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(user_home / "Applications/Krita.AppImage"))
    mimeapps = user_home / ".config/mimeapps.list"
    mimeapps.parent.mkdir(parents=True)
    mimeapps.write_text("[Default Applications]\nx/y=krita.desktop;\n")  # fine until the launcher goes
    plan = file_preview_plan(appimages(fs), "Krita", home=user_home, system_root=fs.root)

    result = run(fs, plan)

    assert result.code == Exit.OK and mimeapps.read_text() == "[Default Applications]\n"
    assert [s["name"] for s in result.result["steps"]] == ["left_behind"]
