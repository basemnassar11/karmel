"""Seam 2: ticked Left-behind Entries are removed by the helper after the Removal.

The helper runs unprivileged in test mode on a fixture root with a fake home folder. Systemd
and the desktop-database tool are fakes that log the commands they were given
(`<root>/var/log/karmel-test-commands.log`); nothing here touches the real machine.
"""

import pytest

from karmel.backends.left_behind import find_left_behind
from karmel.core.model import CleanupKind
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.support.apt_root import desktop_entry
from tests.support.helper_run import plan_json, preview_plan, run_helper

SYS = "etc/systemd/system"
GONE = "/usr/lib/systemd/system/app.service"  # a unit the package `app` ships (and removes)


@pytest.fixture
def machine(apt_root, user_home):
    apt_root.add_installed("app")
    apt_root.add_installed("other")
    return apt_root.build(), user_home  # a home Gio can trash in


def trashed(home):
    """Names of what is in the fake home's Trash."""
    folder = home / ".local/share/Trash/files"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def link(root, relative, target):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    return path


def run(machine, steps=(CleanupKind.LEFT_BEHIND,), env=None, plan=None):
    root, home = machine
    plan = plan or preview_plan(root, "app", steps=steps, home=home)
    environ = {"KARMEL_HELPER_TEST_HOME": str(home), **(env or {})}
    return run_helper(root, "remove", stdin=plan_json(plan), env=environ)


def commands(root):
    log = root / "var/log/karmel-test-commands.log"
    return log.read_text().splitlines() if log.exists() else []


def step(result, name="left_behind"):
    return next(s for s in result.result["steps"] if s["name"] == name)


def test_a_confirmed_dangling_service_link_is_disabled_through_systemd_and_systemd_reloaded(machine):
    root, _ = machine
    wants = link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")

    result = run(machine)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert not wants.is_symlink()
    assert commands(root) == ["systemctl disable -- gone.service", "systemctl daemon-reload"]
    assert step(result)["outcome"] == "done"
    assert step(result)["cleaned"] == [str(wants)]


def test_when_systemd_cannot_disable_the_unit_the_dangling_link_itself_is_removed(machine):
    root, _ = machine
    wants = link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")

    result = run(machine, env={"KARMEL_HELPER_TEST_SYSTEMCTL": "fails"})

    assert not wants.is_symlink() and step(result)["outcome"] == "done"
    assert commands(root) == ["systemctl disable -- gone.service", "systemctl daemon-reload"]


def test_an_alias_link_is_removed_without_asking_systemd_to_disable_it(machine):
    root, _ = machine
    alias = link(root, f"{SYS}/display-manager.service", "/usr/lib/systemd/system/gdm3.service")

    result = run(machine)

    assert not alias.is_symlink() and step(result)["cleaned"] == [str(alias)]
    assert commands(root) == ["systemctl daemon-reload"]


def test_a_masked_service_a_package_owned_link_and_a_working_link_all_stay(machine):
    root, _ = machine
    mask = link(root, f"{SYS}/sudo.service", "/dev/null")
    owned = link(root, f"{SYS}/multi-user.target.wants/owned.service", "/usr/lib/systemd/system/owned.service")
    (root / "var/lib/systemd/deb-systemd-helper-enabled/multi-user.target.wants").mkdir(parents=True)
    (root / "var/lib/systemd/deb-systemd-helper-enabled/multi-user.target.wants/owned.service").touch()
    (root / "usr/lib/systemd/system").mkdir(parents=True)
    (root / "usr/lib/systemd/system/ok.service").touch()
    working = link(root, f"{SYS}/multi-user.target.wants/ok.service", "/usr/lib/systemd/system/ok.service")
    gone = link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")

    result = run(machine)

    assert [p.is_symlink() for p in (mask, owned, working, gone)] == [True, True, True, False]
    assert step(result)["cleaned"] == [str(gone)]


def test_nothing_is_changed_when_the_step_is_not_ticked(machine):
    root, _ = machine
    wants = link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")

    result = run(machine, steps=())

    assert wants.is_symlink() and commands(root) == [] and result.result["steps"] == []


# -- what the Preview confirmed is checked again, not trusted -----------------------------

def test_an_entry_that_stopped_dangling_since_the_preview_is_left_alone(machine):
    root, _ = machine
    wants = link(root, f"{SYS}/multi-user.target.wants/back.service", "/usr/lib/systemd/system/back.service")
    plan = preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,), home=machine[1])
    (root / "usr/lib/systemd/system").mkdir(parents=True)
    (root / "usr/lib/systemd/system/back.service").touch()  # the unit came back

    result = run(machine, plan=plan)

    assert wants.is_symlink() and step(result)["cleaned"] == []


def test_an_entry_the_helper_does_not_find_dangling_is_never_touched_whatever_the_plan_says(machine):
    root, home = machine
    precious = root / "etc/passwd"
    precious.parent.mkdir(parents=True, exist_ok=True)
    precious.write_text("root:x:0:0")
    (home / "notes").write_text("mine")
    plan = preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,), home=home).to_dict()
    plan["steps"] = ["left_behind"]
    plan["left_behind"] = [["AUTOSTART", str(precious), ""], ["SYSTEMD_LINK", str(home / "notes"), ""],
                           ["SYSTEMD_LINK", "/etc/passwd", ""], ["MIME_ASSOCIATION", str(precious), "a/b: c.desktop"]]

    result = run(machine, plan=plan)

    assert result.code == Exit.OK and precious.read_text() == "root:x:0:0" and (home / "notes").read_text() == "mine"
    assert step(result)["cleaned"] == []


def test_an_entry_that_only_started_dangling_since_the_preview_is_left_alone_even_when_it_points_into_the_item(apt_root, user_home):
    apt_root.add_installed("app", launcher=desktop_entry())
    apt_root.add_files("app", {"/usr/bin/app": ("x", 0o755)})
    root = apt_root.build()
    plan = preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,), home=user_home)  # nothing is listed
    late = autostart(user_home / ".config/autostart", "late", "/usr/bin/app")  # made after the Preview

    result = run((root, user_home), plan=plan)

    assert result.code == Exit.OK and late.exists() and step(result)["cleaned"] == []


def test_a_dangling_entry_nobody_confirmed_and_unrelated_to_the_item_stays(machine):
    root, _ = machine
    plan = preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,), home=machine[1])
    unrelated = link(root, f"{SYS}/multi-user.target.wants/new.service", "/usr/lib/systemd/system/new.service")

    run(machine, plan=plan)

    assert unrelated.is_symlink()


@pytest.mark.parametrize("entries", [
    "x", [["SYSTEMD_LINK", "/etc/x"]], [["NOPE", "/etc/x", ""]], [["AUTOSTART", "relative", ""]],
    [["AUTOSTART", "/etc/x\0y", ""]], [["AUTOSTART", "/etc/x", ""]] * 2, [[1, 2, 3]], None,
])
def test_malformed_left_behind_entries_in_a_plan_are_refused(machine, entries):
    root, _ = machine
    plan = {**preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,)).to_dict(), "left_behind": entries}

    assert run(machine, plan=plan).code == Exit.REFUSED


def test_entries_without_the_step_ticked_are_refused(machine):
    root, _ = machine
    plan = {**preview_plan(root, "app").to_dict(), "left_behind": [["AUTOSTART", "/etc/x", ""]]}

    assert run(machine, plan=plan).code == Exit.REFUSED


# -- autostart entries and file associations -------------------------------------------------

def autostart(base, name, exec_):
    path = base / f"{name}.desktop"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[Desktop Entry]\nType=Application\nName=X\nExec={exec_}\n")
    return path


def test_a_system_autostart_entry_for_a_missing_program_is_removed_and_the_desktop_cache_refreshed(machine):
    root, _ = machine
    entry = autostart(root / "etc/xdg/autostart", "gone", "/opt/gone/prog")
    healthy = autostart(root / "etc/xdg/autostart", "ok", "/usr/bin/ok")
    (root / "usr/bin").mkdir(parents=True)
    (root / "usr/bin/ok").touch()
    (root / "usr/share/applications").mkdir(parents=True, exist_ok=True)

    result = run(machine)

    assert not entry.exists() and healthy.exists()
    assert step(result)["cleaned"] == [str(entry)]
    assert commands(root) == [f"update-desktop-database {root}/usr/share/applications"]


MIME = """# my choices
[Default Applications]
text/plain=gone.desktop;kept.desktop;
video/mp4=gone.desktop;

[Added Associations]
video/mp4=gone.desktop;kept.desktop;
image/png=kept.desktop;

[Removed Associations]
video/mp4=gone.desktop;
"""


def test_a_missing_launcher_is_taken_out_of_a_file_association_and_nothing_else_in_the_file_changes(machine):
    root, home = machine
    (root / "usr/share/applications").mkdir(parents=True, exist_ok=True)
    (root / "usr/share/applications/kept.desktop").touch()
    system_list = root / "etc/xdg/mimeapps.list"
    system_list.parent.mkdir(parents=True, exist_ok=True)
    system_list.write_text(MIME)
    system_list.chmod(0o640)

    result = run(machine)

    assert system_list.read_text() == """# my choices
[Default Applications]
text/plain=kept.desktop;

[Added Associations]
video/mp4=kept.desktop;
image/png=kept.desktop;

[Removed Associations]
video/mp4=gone.desktop;
"""
    assert system_list.stat().st_mode & 0o777 == 0o640 and not list((root / "etc/xdg").glob(".karmel-*"))
    assert sorted(step(result)["cleaned"]) == sorted([
        f"{system_list} (text/plain: gone.desktop)", f"{system_list} (video/mp4: gone.desktop)"])


# -- entries that only start dangling because of the Removal ------------------------------------

def test_entries_the_preview_said_the_removal_would_leave_dangling_are_removed(apt_root, user_home):
    apt_root.add_installed("app", launcher=desktop_entry())
    apt_root.add_files("app", {"/usr/lib/systemd/system/app.service": ("[Unit]", 0o644),
                               "/usr/bin/app": ("x", 0o755)})
    apt_root.add_installed("other")
    root = apt_root.build()
    home = user_home
    machine = (root, home)
    wants = link(root, f"{SYS}/multi-user.target.wants/app.service", "/usr/lib/systemd/system/app.service")
    system_auto = autostart(root / "etc/xdg/autostart", "app", "app")
    mine = autostart(home / ".config/autostart", "app", "/usr/bin/app")
    mimeapps = home / ".config/mimeapps.list"
    mimeapps.write_text("[Default Applications]\nx/y=app.desktop;\n")
    assert find_left_behind(root, home) == ()  # nothing is dangling before: the Preview shows nothing

    result = run(machine)

    assert result.code == Exit.OK
    assert not wants.is_symlink() and not system_auto.exists() and not mine.exists()
    assert mimeapps.read_text() == "[Default Applications]\n"  # the file keeps its own shape
    assert trashed(home) == ["app.desktop"]  # the user's own autostart file went to the Trash
    assert sorted(step(result)["cleaned"]) == sorted([
        str(wants), str(system_auto), str(mine), f"{mimeapps} (x/y: app.desktop)"])
    assert not (home / ".local/share/applications").exists()  # no cache folder, nothing to refresh


# -- entries in the home folder: changed by the child that is the user ------------------------

def test_entries_in_the_home_folder_are_handled_in_the_user_child_and_caches_refreshed(machine):
    root, home = machine
    gone_autostart = autostart(home / ".config/autostart", "gone", "/opt/gone/prog")
    user_link = link(home, ".config/systemd/user/default.target.wants/mine.service", "../mine.service")
    mimeapps = home / ".config/mimeapps.list"
    mimeapps.write_text("[Added Associations]\nvideo/mp4=gone.desktop;\n")
    (home / ".local/share/applications").mkdir(parents=True)
    sibling = autostart(home / ".config/autostart", "other", "/opt/other/prog")

    result = run(machine)

    assert not gone_autostart.exists() and not user_link.is_symlink() and not sibling.exists()
    assert trashed(home) == ["gone.desktop", "mine.service", "other.desktop"]  # moved, never deleted
    assert mimeapps.read_text() == "[Added Associations]\n"
    assert sorted(step(result)["cleaned"]) == sorted([
        str(gone_autostart), str(sibling), str(user_link), f"{mimeapps} (video/mp4: gone.desktop)"])
    assert commands(root) == [f"systemctl --user daemon-reload",
                              f"update-desktop-database {home}/.local/share/applications"]


def test_a_home_entry_the_user_cannot_change_is_reported_and_the_removal_still_succeeds(machine):
    root, home = machine
    stuck = autostart(home / ".config/autostart", "stuck", "/opt/gone/prog")
    fine = autostart(home / ".config/autostart", "fine", "/opt/gone/prog")
    plan = preview_plan(root, "app", steps=(CleanupKind.LEFT_BEHIND,), home=home)
    stuck.parent.chmod(0o555)  # nobody can delete in here, not even its owner
    try:
        result = run(machine, plan=plan)
    finally:
        stuck.parent.chmod(0o755)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert stuck.exists() and fine.exists()  # same folder: both blocked
    assert step(result)["outcome"] == "failed"
    assert str(stuck) in step(result)["reason"] and "Trash" in step(result)["reason"]


def test_a_failed_systemd_reload_fails_the_step_but_not_the_removal(machine):
    root, _ = machine
    link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")

    result = run(machine, env={"KARMEL_HELPER_TEST_SYSTEMCTL": "reload-fails"})

    assert result.result["status"] == "done" and step(result)["outcome"] == "failed"
    assert "did not reload" in step(result)["reason"]


def test_the_full_list_is_in_the_history_with_the_step(machine):
    root, home = machine
    wants = link(root, f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")
    mine = autostart(home / ".config/autostart", "gone", "/opt/gone/prog")

    run(machine)

    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    (record,) = [s for s in entry.steps if s.name == "left_behind"]
    assert record.outcome == "done" and sorted(record.cleaned) == sorted([str(wants), str(mine)])
