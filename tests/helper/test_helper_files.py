"""Seam 2: AppImage and Manual Install Removal through the helper's process boundary.

The helper runs unprivileged in test mode: the system root is a fixture tree, the home folder a
fake one (on a normal filesystem, so Gio can trash), and the cache tools are fakes that log how
they were run. Nothing here touches the real home folder, Trash or system.
"""

import os
import stat

import pytest

from karmel.backends.appimage import AppImageBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.core.model import RemovalMode
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.support.helper_run import file_preview_plan, plan_json, run_helper


@pytest.fixture
def world(fs, user_home):
    """A fixture system tree (fs.root) whose user home is the repo-local fake home."""
    fs.home = user_home  # Gio can only trash on a real filesystem, not under /tmp
    return fs


@pytest.fixture
def tools(tmp_path):
    """Fake update-desktop-database and gtk-update-icon-cache: each appends its arguments to a log."""
    folder = tmp_path / "tools"
    folder.mkdir()
    log = tmp_path / "tools.log"
    for name in ("update-desktop-database", "gtk-update-icon-cache"):
        script = folder / name
        script.write_text(f'#!/bin/sh\necho "{name} $@" >> {log}\n')
        script.chmod(0o755)
    return folder


def run(world, plan, tools=None, **kw):
    env = {"KARMEL_HELPER_TEST_HOME": str(world.home), "XDG_DATA_HOME": str(world.home / ".local/share"),
           "HOME": str(world.home), **({"KARMEL_HELPER_TEST_TOOLS": str(tools)} if tools else {}),
           **kw.pop("env", {})}
    return run_helper(world.root, "remove", stdin=plan_json(plan), env=env, **kw)


def appimages(world):
    return AppImageBackend(world.home, root=world.root)


def manual(world):
    return ManualInstallBackend(world.root, world.home)


def plan_for(world, backend, name, **kw):
    return file_preview_plan(backend, name, home=world.home, **kw)


def trashed(world):
    return sorted(p.name for p in (world.home / ".local/share/Trash/files").glob("*"))


def history(world):
    return read_history(world.root / "var/lib/karmel/history.jsonl")


# -- an AppImage: everything is in the home folder, so everything goes to the Trash -----------------

@pytest.fixture
def krita(world):
    app = world.appimage("~/Applications/Krita.AppImage")
    launcher = world.launcher("~/.local/share/applications/krita.desktop", exec_=str(app), extra="Icon=krita\n")
    autostart = world.launcher("~/.config/autostart/krita.desktop", exec_=str(app))
    icon = world.file("~/.local/share/icons/hicolor/48x48/apps/krita.png")
    world.file("~/.local/share/icons/hicolor/index.theme")
    world.launcher("~/.local/share/applications/other.desktop", exec_="/usr/bin/other")
    return app, launcher, autostart, icon


def test_an_appimage_its_launcher_autostart_entry_and_icon_go_to_the_trash(world, krita, tools):
    app, launcher, autostart, icon = krita

    result = run(world, plan_for(world, appimages(world), "Krita"), tools)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert not any(p.exists() for p in krita)
    assert len(trashed(world)) == 4 and {"Krita.AppImage", "krita.png"} <= set(trashed(world))
    assert sorted(result.result["files_trashed"]) == sorted(str(p) for p in krita)
    assert result.result["files_deleted"] == [] and result.result["files_failed"] == []
    assert result.result["removed"] == ["Krita"]
    assert result.result["trash_note"] == "moved to Trash; empty Trash to free it"


def test_what_goes_to_the_trash_is_not_reported_as_space_freed(world, krita, tools):
    result = run(world, plan_for(world, appimages(world), "Krita"), tools)

    assert result.result["space_freed"] == 0


def test_other_launchers_and_unrelated_icons_stay(world, krita, tools):
    world.file("~/.local/share/icons/hicolor/48x48/apps/unrelated.png")

    run(world, plan_for(world, appimages(world), "Krita"), tools)

    assert (world.home / ".local/share/applications/other.desktop").exists()
    assert (world.home / ".local/share/icons/hicolor/48x48/apps/unrelated.png").exists()


def test_the_trashed_files_are_in_the_users_trash_with_their_origin_recorded(world, krita):
    run(world, plan_for(world, appimages(world), "Krita"))

    info = (world.home / ".local/share/Trash/info/Krita.AppImage.trashinfo").read_text()
    assert f"Path={world.home}/Applications/Krita.AppImage" in info


def test_unticking_the_launcher_step_keeps_the_launcher_autostart_and_icon(world, krita):
    app, launcher, autostart, icon = krita
    plan = plan_for(world, appimages(world), "Krita", ticked_steps=())

    result = run(world, plan)

    assert result.code == Exit.OK
    assert not app.exists() and launcher.exists() and autostart.exists() and icon.exists()


def test_the_caches_are_refreshed_by_the_user_after_the_removal(world, krita, tools, tmp_path):
    run(world, plan_for(world, appimages(world), "Krita"), tools)

    lines = (tmp_path / "tools.log").read_text().splitlines()
    assert f"update-desktop-database {world.home}/.local/share/applications" in lines
    assert f"gtk-update-icon-cache -f -t {world.home}/.local/share/icons/hicolor" in lines


def test_each_file_is_a_history_step_naming_its_home_folder_path(world, krita, tools):
    result = run(world, plan_for(world, appimages(world), "Krita"), tools)

    (entry,) = history(world)
    steps = [(s.name, s.outcome) for s in entry.steps]
    assert steps == [("remove", "done")] + [("launchers_and_icons", "done")] * 3 + [("refresh_caches", "done")]
    assert entry.steps[0].home_folder == str(krita[0])
    assert entry.status == "done" and result.result["caches_refreshed"] is True


def test_ticked_leftover_user_data_goes_to_the_trash_too(world, krita):
    data = world.directory("~/.config/Krita")
    (data / "state").write_text("mine")
    plan = plan_for(world, appimages(world), "Krita", mode=RemovalMode.REMOVE_COMPLETELY, user_data=[data])

    result = run(world, plan)

    assert not data.exists() and result.result["trashed"] == [str(data)]


# -- a Manual Install: /opt and system launchers are deleted for good, home files go to the Trash ------

@pytest.fixture
def acme(world):
    world.file("/opt/acme/bin/acme", b"x" * 5000)
    world.file("/opt/acme/uninstall.sh", b"#!/bin/sh\ntouch /tmp/karmel-ran-the-bundled-script\n", mode=0o755)
    launcher = world.launcher("/usr/share/applications/acme.desktop", exec_="/opt/acme/bin/acme", extra="Icon=acme\n")
    autostart = world.launcher("~/.config/autostart/acme.desktop", exec_="/opt/acme/bin/acme --tray")
    icon = world.file("/usr/local/share/icons/hicolor/48x48/apps/acme.png")
    world.file("/usr/local/share/icons/hicolor/index.theme")
    world.launcher("/usr/share/applications/other.desktop", exec_="/opt/other/bin/other")
    return world.root / "opt/acme", launcher, autostart, icon


def test_an_opt_directory_and_system_launcher_are_deleted_for_good(world, acme, tools):
    opt, launcher, autostart, icon = acme

    result = run(world, plan_for(world, manual(world), "acme"), tools)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert not opt.exists() and not launcher.exists() and not icon.exists()
    assert sorted(result.result["files_deleted"]) == sorted(str(p) for p in (opt, launcher, icon))
    assert (world.root / "usr/share/applications/other.desktop").exists()


def test_a_home_autostart_entry_of_a_manual_install_goes_to_the_trash_not_for_good(world, acme, tools):
    run(world, plan_for(world, manual(world), "acme"), tools)

    assert not acme[2].exists()
    assert trashed(world) == ["acme.desktop"]


def test_the_space_freed_is_measured_for_what_was_deleted(world, acme, tools):
    result = run(world, plan_for(world, manual(world), "acme"), tools)

    assert isinstance(result.result["space_freed"], int) and result.result["space_freed"] >= 0
    (entry,) = history(world)
    assert entry.space_freed == result.result["space_freed"]


def test_the_bundled_uninstall_script_is_never_run(world, acme, tools):
    run(world, plan_for(world, manual(world), "acme"), tools)

    assert not os.path.exists("/tmp/karmel-ran-the-bundled-script")


def test_system_caches_are_refreshed_by_the_helper_and_home_ones_by_the_user(world, acme, tools, tmp_path):
    run(world, plan_for(world, manual(world), "acme"), tools)

    lines = (tmp_path / "tools.log").read_text().splitlines()
    assert f"update-desktop-database {world.root}/usr/share/applications" in lines
    assert f"gtk-update-icon-cache -f -t {world.root}/usr/local/share/icons/hicolor" in lines


def test_an_unowned_launcher_alone_can_be_removed(world, tools):
    launcher = world.launcher("/usr/local/share/applications/mytool.desktop", exec_="/bin/true")

    result = run(world, plan_for(world, manual(world), "mytool"), tools)

    assert result.code == Exit.OK and not launcher.exists()


def test_a_home_launcher_of_a_manual_install_goes_to_the_trash(world, tools):
    launcher = world.launcher("~/.local/share/applications/mytool.desktop", exec_="/bin/true")

    result = run(world, plan_for(world, manual(world), "mytool"), tools)

    assert result.code == Exit.OK and not launcher.exists() and trashed(world) == ["mytool.desktop"]


# -- the system changed since the Preview -----------------------------------------------------------

def test_a_launcher_that_appeared_since_the_preview_aborts_with_nothing_changed(world, krita):
    plan = plan_for(world, appimages(world), "Krita")
    world.launcher("~/.config/autostart/krita-new.desktop", exec_=str(krita[0]))

    result = run(world, plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert krita[0].exists() and krita[1].exists()


def test_an_appimage_that_vanished_since_the_preview_aborts_with_nothing_changed(world, krita):
    plan = plan_for(world, appimages(world), "Krita")
    krita[0].unlink()

    result = run(world, plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert krita[1].exists()


def test_a_manual_install_changed_since_the_preview_aborts_with_nothing_changed(world, acme):
    plan = plan_for(world, manual(world), "acme")
    acme[1].unlink()

    result = run(world, plan)

    assert result.code == Exit.NOTHING_CHANGED
    assert acme[0].exists() and acme[3].exists()


def test_a_cancel_request_before_anything_changes_is_honoured(world, krita):
    stdin = plan_json(plan_for(world, appimages(world), "Krita")) + b'{"cancel": true}\n'
    env = {"KARMEL_HELPER_TEST_HOME": str(world.home), "HOME": str(world.home)}

    result = run_helper(world.root, "remove", stdin=stdin, env=env)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "cancelled"
    assert all(p.exists() for p in krita)


def test_it_reports_phases_and_progress(world, krita):
    result = run(world, plan_for(world, appimages(world), "Krita"))

    phases = [(e["phase"], e["cancellable"]) for e in result.events if e["event"] == "phase"]
    assert phases == [("preparing", True), ("changing", False)]
    assert any(e["event"] == "progress" and e["done"] == e["total"] for e in result.events)


def test_a_cleanup_file_that_cannot_be_trashed_is_reported_and_the_removal_still_done(world, krita):
    plan = plan_for(world, appimages(world), "Krita")
    autostart_dir = krita[2].parent
    autostart_dir.chmod(0o555)  # the entry cannot be moved out of a folder the user cannot write to
    try:
        result = run(world, plan)
    finally:
        autostart_dir.chmod(0o755)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert not krita[0].exists() and krita[2].exists()
    (failure,) = result.result["files_failed"]
    assert failure["path"] == str(krita[2]) and failure["reason"]
    (entry,) = history(world)
    assert entry.status == "done" and ("launchers_and_icons", "failed") in [(s.name, s.outcome) for s in entry.steps]
