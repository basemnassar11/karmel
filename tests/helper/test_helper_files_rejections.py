"""Seam 2: every path the helper must refuse to remove, for AppImages and Manual Installs.

Each case crafts a plan the way an attacker (or a bug) could, then checks the helper refuses
with its "refused" code and that nothing in the fixture, or outside it, was touched.
"""

import shutil

import pytest

from karmel.helper.protocol import Exit
from tests.helper.test_helper_files import (
    acme, appimages, krita, manual, plan_for, run, tools, trashed, world,  # noqa: F401 (fixtures)
)


@pytest.fixture
def secret(world):
    """A file in the home folder that is not an AppImage, and a folder outside home and the fixture."""
    path = world.file("~/Documents/secret.txt", b"private")
    return path


def tree(world, *extra):
    """Every file and folder in the fixture root and home, to compare before and after. Not /var/lib:
    the History (var/lib/karmel) is the helper's own log, and a refusal is recorded there."""
    return sorted({str(p) for base in (world.root, world.home) for p in base.rglob("*")
                   if p.relative_to(base).parts[:2] not in (("var",), ("var", "lib"), ("var", "lib", "karmel"))
                   and p.relative_to(base).parts[:3] != ("var", "lib", "karmel")} | set(extra))


def refused(world, plan, **kw):
    before = tree(world)
    result = run(world, plan, **kw)
    assert result.code == Exit.REFUSED and result.code not in (126, 127)
    assert result.result["status"] == "refused" and result.result["message"]
    assert tree(world) == before
    return result


def crafted(plan, **changes):
    return {**plan.to_dict(), **changes}


# -- AppImages: regular files inside the invoking user's home ---------------------------------------

@pytest.mark.parametrize("target", ["/etc/passwd", "/opt/acme", "/usr/bin/true", "/home", "/"])
def test_an_appimage_plan_naming_a_path_outside_the_home_folder_is_refused(world, krita, target):
    plan = plan_for(world, appimages(world), "Krita")

    refused(world, crafted(plan, items=[target]))


def test_an_appimage_plan_naming_a_file_in_another_users_home_is_refused(world, krita):
    plan = plan_for(world, appimages(world), "Krita")

    refused(world, crafted(plan, items=[str(world.root / "home/other/Applications/x.AppImage")]))


def test_a_home_file_that_is_not_an_appimage_is_refused(world, krita, secret):
    plan = plan_for(world, appimages(world), "Krita")

    refused(world, crafted(plan, items=[str(secret)]))

    assert secret.read_text() == "private"


def test_an_appimage_that_is_now_a_symlink_is_refused_and_its_target_is_untouched(world, krita, tmp_path):
    plan = plan_for(world, appimages(world), "Krita")
    real = tmp_path / "outside.AppImage"
    real.write_bytes(krita[0].read_bytes())
    krita[0].unlink()
    krita[0].symlink_to(real)

    result = run(world, plan)

    assert result.code == Exit.REFUSED
    assert real.exists() and krita[0].is_symlink()


def test_a_home_folder_swapped_for_a_symlink_after_the_preview_is_not_followed(world, krita, tmp_path):
    plan = plan_for(world, appimages(world), "Krita")
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.move(krita[0], outside / "Krita.AppImage")
    (world.home / "Applications").rmdir()
    (world.home / "Applications").symlink_to(outside)

    result = run(world, plan)

    assert result.code == Exit.REFUSED
    assert (outside / "Krita.AppImage").exists()
    assert trashed(world) == []


@pytest.mark.parametrize("cleanup", [
    "/etc/passwd",
    "/usr/share/applications/other.desktop",  # a system launcher for a home item
    "{home}/Documents/secret.txt",
    "{home}/.local/share/applications/sub/x.desktop",  # not directly in the launcher folder
    "{home}/.config/autostart/x.txt",  # not a launcher
    "{home}/.local/share/icons/x.desktop",  # a launcher in the icon folder
    "{home}/Pictures/krita.png",  # an icon outside the icon folders
])
def test_cleanup_files_outside_the_known_folders_are_refused(world, krita, cleanup):
    plan = plan_for(world, appimages(world), "Krita")
    secret = world.file("~/Documents/secret.txt")

    refused(world, crafted(plan, cleanup_files=[cleanup.format(home=world.home)]))

    assert secret.exists()


def test_a_launcher_that_is_not_this_items_is_refused(world, krita):
    plan = plan_for(world, appimages(world), "Krita")
    other = world.home / ".local/share/applications/other.desktop"

    refused(world, crafted(plan, cleanup_files=[*plan.cleanup_files, str(other)]))

    assert other.exists()


# -- Manual Installs: direct children of /opt, launchers in the known folders ----------------------------

@pytest.mark.parametrize("target", [
    "opt/acme/bin", "opt", "usr/local/go", "usr/local/bin/tool", "etc", "usr/share/applications",
    "usr/share/applications/other.desktop/..", "home/user",
])
def test_a_manual_install_that_is_not_a_direct_child_of_opt_is_refused(world, acme, target):
    plan = plan_for(world, manual(world), "acme")

    refused(world, crafted(plan, items=[str(world.root / target)]))


def test_an_opt_directory_that_is_a_symlink_is_refused_and_its_target_untouched(world, acme):
    plan = plan_for(world, manual(world), "acme")
    outside = world.directory("/srv/precious")
    world.file("/srv/precious/keep")
    world.symlink("/opt/link", str(outside))

    refused(world, crafted(plan, items=[str(world.root / "opt/link")]))

    assert (outside / "keep").exists()


def test_an_opt_directory_a_package_owns_is_refused(world, acme):
    plan = plan_for(world, manual(world), "acme")
    world.dpkg_owns("/opt/acme/bin/acme")

    result = refused(world, plan)

    assert "package" in result.result["message"]


def test_a_launcher_a_package_owns_is_refused_even_when_the_plan_names_it(world, acme):
    plan = plan_for(world, manual(world), "acme")
    world.dpkg_owns("/usr/share/applications/acme.desktop")

    refused(world, plan)


def test_a_system_launcher_outside_the_known_folders_is_refused(world, acme):
    plan = plan_for(world, manual(world), "acme")
    sneaky = world.launcher("/usr/lib/acme/acme.desktop", exec_="/opt/acme/bin/acme")

    refused(world, crafted(plan, cleanup_files=[str(sneaky)]))

    assert sneaky.exists()


def test_a_package_icon_folder_is_never_a_place_to_delete_from(world, acme):
    plan = plan_for(world, manual(world), "acme")
    icon = world.file("/usr/share/icons/hicolor/48x48/apps/acme.png")

    refused(world, crafted(plan, cleanup_files=[str(icon)]))

    assert icon.exists()


def test_a_symlinked_system_icon_folder_is_refused(world, acme, tmp_path):
    plan = plan_for(world, manual(world), "acme")
    (world.root / "usr/local/share/icons").rename(tmp_path / "moved-icons")
    (world.root / "usr/local/share/icons").symlink_to(tmp_path / "moved-icons")

    result = run(world, plan)

    assert result.code == Exit.REFUSED
    assert (tmp_path / "moved-icons/hicolor/48x48/apps/acme.png").exists()


def test_a_home_launcher_cannot_make_root_delete_a_system_icon(world):
    world.file("/opt/acme/bin/acme")
    world.launcher("~/.local/share/applications/acme.desktop", exec_="/opt/acme/bin/acme", extra="Icon=acme\n")
    icon = world.file("/usr/local/share/icons/acme.png")
    plan = plan_for(world, manual(world), "acme")

    assert str(icon) not in plan.cleanup_files  # the Preview never offered it
    refused(world, crafted(plan, cleanup_files=[*plan.cleanup_files, str(icon)]))

    assert icon.exists()


def test_a_usr_local_item_is_refused(world):
    tool = world.file("/usr/local/bin/mytool", b"binary", mode=0o755)
    plan = {"version": 1, "action": "remove", "source": "manual", "mode": "remove",
            "items": [str(tool)], "mark_explicit": [], "fingerprint": "0" * 64}

    refused(world, plan)

    assert tool.exists()


# -- leftover user data and the plan's own shape ----------------------------------------------------------

@pytest.mark.parametrize("bad", ["{home}/.config/other", "{home}/Documents", "{home}/.config/Krita/..", "/etc"])
def test_leftover_data_that_is_not_this_items_is_refused(world, krita, bad):
    plan = plan_for(world, appimages(world), "Krita")
    world.directory("~/.config/other")

    refused(world, crafted(plan, user_data=[bad.format(home=world.home)]))


def test_an_apt_plan_cannot_use_the_file_fields(world, krita):
    plan = plan_for(world, appimages(world), "Krita")

    refused(world, crafted(plan, source="apt", items=["app"]))


def test_a_plan_for_a_source_the_helper_cannot_remove_yet_is_refused(world, krita):
    plan = plan_for(world, appimages(world), "Krita")

    refused(world, crafted(plan, source="flatpak"))
