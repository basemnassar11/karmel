"""Removal Preview for AppImages and Manual Installs, on a fixture filesystem tree."""

from karmel.backends.appimage import AppImageBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


def preview(backend, name, mode=RemovalMode.REMOVE):
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, mode, machine=MachineFacts())


def paths(removals):
    return sorted(str(r.path) for r in removals)


def test_appimage_preview_names_the_file_launcher_and_autostart_entry(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    launcher = fs.launcher("~/.local/share/applications/krita.desktop", exec_=f"{app} %U")
    autostart = fs.launcher("~/.config/autostart/krita.desktop", exec_=str(app))
    fs.launcher("~/.local/share/applications/other.desktop", exec_="/usr/bin/other")

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert paths(p.files) == [str(app)]
    assert all(f.to_trash for f in p.files)
    assert paths(p.cleanup_files) == sorted([str(launcher), str(autostart)])
    assert p.refresh_caches is True
    assert p.cannot_remove == ""


def test_an_icon_only_this_launcher_names_is_removed_with_it(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app), extra="Icon=krita\n")
    icon = fs.file("~/.local/share/icons/hicolor/256x256/apps/krita.png")
    fs.file("~/.local/share/icons/hicolor/256x256/apps/unrelated.png")

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert icon in [r.path for r in p.cleanup_files]
    assert not any(r.path.name == "unrelated.png" for r in p.cleanup_files)


def test_a_shared_icon_stays_when_another_launcher_names_it(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app), extra="Icon=suite\n")
    fs.launcher("~/.local/share/applications/other.desktop", exec_="/usr/bin/other", extra="Icon=suite\n")
    fs.file("~/.local/share/icons/suite.svg")

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert not any(r.path.name == "suite.svg" for r in p.cleanup_files)


def test_a_shared_icon_given_by_path_stays_when_a_system_launcher_names_it(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    icon = fs.file("~/.local/share/icons/suite.png")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app), extra=f"Icon={icon}\n")
    fs.launcher("/usr/share/applications/other.desktop", exec_="/usr/bin/other", extra=f"Icon={icon}\n")

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert icon not in [r.path for r in p.cleanup_files]


def test_icons_outside_the_user_icon_folders_are_never_offered(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    pic = fs.file("~/Pictures/krita.png")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app), extra=f"Icon={pic}\n")
    fs.file("/usr/share/icons/hicolor/48x48/apps/krita.png")

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert paths(p.cleanup_files) == [str(fs.home / ".local/share/applications/krita.desktop")]


def test_an_appimage_with_no_launcher_still_gets_a_cache_refresh(fs):
    app = fs.appimage("~/Downloads/tool.AppImage")

    p = preview(AppImageBackend(fs.home, root=fs.root), "tool")

    assert paths(p.files) == [str(app)]
    assert p.cleanup_files == ()
    assert p.refresh_caches is True


def test_trashed_size_counts_the_file_and_what_cleanup_takes(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    launcher = fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app))

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert p.space_freed == 0  # both go to the Trash, which frees nothing until it is emptied
    assert p.trashed_size == app.stat().st_size + launcher.stat().st_size


def test_leftover_user_data_is_ticked_only_under_remove_completely(fs):
    fs.appimage("~/Applications/Krita.AppImage")
    fs.directory("~/.config/Krita")
    backend = AppImageBackend(fs.home, root=fs.root)
    item = backend.list_items()[0]

    for mode, ticked in ((RemovalMode.REMOVE, False), (RemovalMode.REMOVE_COMPLETELY, True)):
        p = plan_removal(backend, item, mode, machine=MachineFacts(), inventory=[item], home=fs.home)
        assert [(e.path.name, e.ticked) for e in p.leftover_user_data] == [("Krita", ticked)]
        assert paths(p.files) == [str(item.file_facts.path)]  # same files either way


# -- Manual Installs ---------------------------------------------------------------------

def manual(fs):
    return ManualInstallBackend(fs.root, fs.home)


def test_an_opt_directory_goes_as_one_directory_with_its_launchers_and_autostart(fs):
    fs.file("/opt/acme/bin/acme", b"binary")
    fs.file("/opt/acme/lib/data", b"data")
    fs.launcher("/usr/share/applications/acme.desktop", exec_="/opt/acme/bin/acme", extra="Icon=acme\n")
    fs.launcher("~/.config/autostart/acme.desktop", exec_="/opt/acme/bin/acme --tray")
    fs.launcher("/usr/share/applications/other.desktop", exec_="/opt/other/bin/other")
    icon = fs.file("/usr/local/share/icons/acme.png")

    p = preview(manual(fs), "acme")

    assert paths(p.files) == [str(fs.root / "opt/acme")]
    assert not p.files[0].to_trash  # outside the home folder: deleted, not trashed
    assert paths(p.cleanup_files) == sorted([
        str(fs.root / "usr/share/applications/acme.desktop"),
        str(fs.home / ".config/autostart/acme.desktop"),
        str(icon),
    ])
    assert [r.to_trash for r in p.cleanup_files if r.path.is_relative_to(fs.home)] == [True]
    assert p.refresh_caches and p.cannot_remove == "" and not p.refused


def test_bundled_uninstall_scripts_are_never_offered(fs):
    fs.file("/opt/acme/uninstall.sh", b"#!/bin/sh\nrm -rf /\n", mode=0o755)
    fs.file("/opt/acme/bin/acme")

    p = preview(manual(fs), "acme")

    listed = [str(r.path) for r in (*p.files, *p.cleanup_files)]
    assert listed == [str(fs.root / "opt/acme")]


def test_a_launcher_no_package_owns_can_be_removed_and_its_unshared_icon_goes(fs):
    launcher = fs.launcher("~/.local/share/applications/mytool.desktop", exec_="/bin/true", extra="Icon=mytool\n")
    icon = fs.file("~/.local/share/icons/mytool.svg")

    p = preview(manual(fs), "mytool")

    assert paths(p.files) == [str(launcher)]
    assert p.files[0].to_trash
    assert paths(p.cleanup_files) == [str(icon)]


def test_a_launcher_sharing_its_icon_keeps_the_icon(fs):
    fs.launcher("~/.local/share/applications/mytool.desktop", exec_="/bin/true", extra="Icon=shared\n")
    fs.launcher("~/.local/share/applications/mytool2.desktop", exec_="/bin/true", extra="Icon=shared\n")
    fs.file("~/.local/share/icons/shared.svg")

    p = preview(manual(fs), "mytool")

    assert p.cleanup_files == ()


def test_a_launcher_a_package_owns_is_not_removed_with_an_opt_directory(fs):
    fs.file("/opt/acme/bin/acme")
    fs.launcher("/usr/share/applications/acme.desktop", exec_="/opt/acme/bin/acme")
    fs.dpkg_owns("/usr/share/applications/acme.desktop")

    p = preview(manual(fs), "acme")

    assert p.cleanup_files == ()


def test_usr_local_items_are_listed_but_cannot_be_removed(fs):
    fs.file("/usr/local/bin/mytool", b"binary", mode=0o755)
    fs.file("/usr/local/go/bin/go", b"binary", mode=0o755)

    for name in ("mytool", "go"):
        p = preview(manual(fs), name)

        assert p.cannot_remove == "Can't be removed safely: no record of what it installed"
        assert p.refused
        assert p.files == () and p.cleanup_files == () and not p.refresh_caches


def test_launcher_and_icon_cleanup_is_one_ticked_cleanup_step(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    launcher = fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app))

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    [step] = p.cleanup_steps
    assert step.kind is CleanupKind.LAUNCHERS_AND_ICONS
    assert [e.name for e in step.entries] == [str(launcher)]
    assert step.ticked and not step.skipped


def test_nothing_to_clean_up_means_no_cleanup_step(fs):
    fs.appimage("~/Downloads/tool.AppImage")

    assert preview(AppImageBackend(fs.home, root=fs.root), "tool").cleanup_steps == ()


# -- space: only what is deleted is freed; what goes to the Trash is shown apart (#32 gap) ----

def test_files_moved_to_the_trash_are_not_counted_as_space_freed(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app))

    p = preview(AppImageBackend(fs.home, root=fs.root), "Krita")

    assert p.space_freed == 0
    assert p.trashed_size == app.stat().st_size + (fs.home / ".local/share/applications/krita.desktop").stat().st_size


def test_an_opt_directory_frees_its_size_but_its_home_launcher_only_goes_to_the_trash(fs):
    fs.file("/opt/acme/bin/acme", b"x" * 1000)
    fs.launcher("~/.config/autostart/acme.desktop", exec_="/opt/acme/bin/acme")

    p = preview(manual(fs), "acme")

    assert p.space_freed == 1000
    assert p.trashed_size == (fs.home / ".config/autostart/acme.desktop").stat().st_size


def test_a_home_launcher_never_offers_a_system_icon_to_be_deleted_as_root(fs):
    fs.file("/opt/acme/bin/acme")
    fs.launcher("~/.local/share/applications/acme.desktop", exec_="/opt/acme/bin/acme", extra="Icon=acme\n")
    fs.file("/usr/local/share/icons/acme.png")

    p = preview(manual(fs), "acme")

    assert [r.path.name for r in p.cleanup_files] == ["acme.desktop"]


def test_an_autostart_entry_a_package_owns_is_not_removed_with_an_opt_directory(fs):
    fs.file("/opt/acme/bin/acme")
    fs.launcher("/etc/xdg/autostart/acme.desktop", exec_="/opt/acme/bin/acme")
    fs.dpkg_owns("/etc/xdg/autostart/acme.desktop")

    assert preview(manual(fs), "acme").cleanup_files == ()
