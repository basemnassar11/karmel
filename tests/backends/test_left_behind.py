"""Left-behind Entry detection on a fixture filesystem tree."""

from karmel.backends.left_behind import find_left_behind
from karmel.core.model import LeftBehindKind

SYS = "etc/systemd/system"
USER_SYS = "~/.config/systemd/user"


def found(fs, home=True):
    entries = find_left_behind(fs.root, fs.home if home else None)
    return {(e.kind, str(e.path.relative_to(fs.root))): e for e in entries}


def paths(fs, kind=None):
    return sorted(p for k, p in found(fs) if kind in (None, k))


def test_a_clean_machine_has_none(fs):
    fs.file("usr/lib/systemd/system/ok.service")
    fs.symlink(f"{SYS}/multi-user.target.wants/ok.service", "/usr/lib/systemd/system/ok.service")
    fs.launcher("usr/share/applications/app.desktop")
    fs.launcher("etc/xdg/autostart/app.desktop", exec_="/usr/bin/app")
    fs.file("usr/bin/app", mode=0o755)

    assert find_left_behind(fs.root, fs.home) == ()


# -- systemd enablement links ---------------------------------------------------------

def test_a_link_to_a_missing_unit_is_selected_in_system_and_user_locations(fs):
    fs.symlink(f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")
    fs.symlink(f"{USER_SYS}/default.target.wants/mine.service", "../mine.service")

    assert paths(fs, LeftBehindKind.SYSTEMD_LINK) == [
        "etc/systemd/system/multi-user.target.wants/gone.service",
        "home/user/.config/systemd/user/default.target.wants/mine.service",
    ]


def test_an_alias_link_to_a_missing_unit_is_selected(fs):
    fs.symlink(f"{SYS}/display-manager.service", "/usr/lib/systemd/system/gdm3.service")

    assert paths(fs) == ["etc/systemd/system/display-manager.service"]


def test_a_masked_service_is_never_selected(fs):
    fs.symlink(f"{SYS}/sudo.service", "/dev/null")
    fs.symlink(f"{SYS}/multi-user.target.wants/sudo.service", "../sudo.service")  # wants a masked unit
    fs.symlink(f"{USER_SYS}/foo.service", "/dev/null")

    assert find_left_behind(fs.root, fs.home) == ()


def test_a_link_whose_unit_exists_elsewhere_by_name_is_not_selected(fs):
    fs.file("usr/lib/systemd/system/moved.service")
    fs.symlink(f"{SYS}/multi-user.target.wants/moved.service", "/lib/systemd/system/moved.service")

    assert find_left_behind(fs.root, fs.home) == ()


def test_a_link_a_package_owns_is_never_selected(fs):
    fs.symlink(f"{SYS}/multi-user.target.wants/owned.service", "/usr/lib/systemd/system/owned.service")
    fs.dpkg_owns("/etc/systemd/system/multi-user.target.wants/owned.service")

    assert find_left_behind(fs.root, fs.home) == ()


def test_a_link_tracked_by_deb_systemd_helper_is_never_selected(fs):
    # grub-common.service: made by a maintainer script, so in no dpkg .list file.
    fs.symlink(f"{SYS}/sleep.target.wants/grub-common.service", "/lib/systemd/system/grub-common.service")
    fs.file("var/lib/systemd/deb-systemd-helper-enabled/sleep.target.wants/grub-common.service", b"")
    fs.symlink(f"{SYS}/sleep.target.wants/other.service", "/lib/systemd/system/other.service")

    assert paths(fs) == ["etc/systemd/system/sleep.target.wants/other.service"]


def test_a_user_unit_missing_but_present_in_the_system_dirs_is_not_selected(fs):
    fs.file("usr/lib/systemd/system/shared.service")
    fs.symlink(f"{USER_SYS}/default.target.wants/shared.service", "/nowhere/shared.service")

    assert find_left_behind(fs.root, fs.home) == ()


# -- autostart --------------------------------------------------------------------------

def test_autostart_entries_whose_program_is_missing_are_selected_in_both_locations(fs):
    fs.launcher("etc/xdg/autostart/sys.desktop", exec_="/opt/gone/bin/sys --flag %U")
    fs.launcher("~/.config/autostart/mine.desktop", exec_='"/home/user/apps/gone" arg')
    fs.launcher("~/.config/autostart/path.desktop", exec_="env A=1 nothere")

    assert paths(fs, LeftBehindKind.AUTOSTART) == [
        "etc/xdg/autostart/sys.desktop",
        "home/user/.config/autostart/mine.desktop",
        "home/user/.config/autostart/path.desktop",
    ]


def test_autostart_programs_that_exist_are_kept(fs):
    fs.file("usr/bin/tool", mode=0o755)
    fs.file("home/user/apps/mine", mode=0o755)
    fs.launcher("~/.config/autostart/a.desktop", exec_="tool --x")  # found on PATH
    fs.launcher("~/.config/autostart/b.desktop", exec_="/home/user/apps/mine")
    fs.launcher("~/.config/autostart/c.desktop", exec_="/gone", extra="TryExec=/usr/bin/tool\n")

    assert find_left_behind(fs.root, fs.home) == ()


def test_an_entry_with_no_program_at_all_is_not_selected(fs):
    fs.file("~/.config/autostart/override.desktop", b"[Desktop Entry]\nHidden=true\n")

    assert find_left_behind(fs.root, fs.home) == ()


def test_a_missing_tryexec_alone_selects_nothing_if_exec_exists_but_both_missing_does(fs):
    fs.file("usr/bin/real", mode=0o755)
    fs.launcher("~/.config/autostart/x.desktop", exec_="/usr/bin/real", extra="TryExec=/gone\n")
    fs.launcher("~/.config/autostart/y.desktop", exec_="/gone1", extra="TryExec=/gone2\n")

    assert paths(fs) == ["home/user/.config/autostart/y.desktop"]


def test_a_package_owned_autostart_entry_is_never_selected(fs):
    fs.launcher("etc/xdg/autostart/Fortitray.desktop", exec_="/opt/forticlient/Fortitray")
    fs.dpkg_owns("/etc/xdg/autostart/Fortitray.desktop")

    assert find_left_behind(fs.root, fs.home) == ()


def test_a_dangling_autostart_symlink_is_selected_unless_owned(fs):
    fs.symlink("etc/xdg/autostart/a.desktop", "/opt/gone/a.desktop")
    fs.symlink("etc/xdg/autostart/b.desktop", "/opt/gone/b.desktop")
    fs.dpkg_owns("/etc/xdg/autostart/b.desktop")

    assert paths(fs) == ["etc/xdg/autostart/a.desktop"]


# -- mimeapps.list ----------------------------------------------------------------------

def mimeapps(fs, text, where="~/.config/mimeapps.list"):
    fs.file(where, text.encode())


def test_associations_naming_missing_launchers_are_selected_one_per_missing_id(fs):
    fs.launcher("usr/share/applications/here.desktop")
    fs.launcher("var/lib/snapd/desktop/applications/vlc_vlc.desktop")
    mimeapps(fs, "[Added Associations]\nvideo/mp4=gone.desktop;vlc_vlc.desktop;here.desktop;\n"
                 "[Default Applications]\ntext/x-foo=nope.desktop;\nimage/png=here.desktop;\n")

    entries = find_left_behind(fs.root, fs.home)

    assert [(e.kind, e.detail) for e in entries] == [
        (LeftBehindKind.MIME_ASSOCIATION, "video/mp4: gone.desktop"),
        (LeftBehindKind.MIME_ASSOCIATION, "text/x-foo: nope.desktop"),
    ]
    assert all(e.path == fs.home / ".config/mimeapps.list" for e in entries)


def test_a_launcher_in_a_subfolder_matches_its_dashed_id(fs):
    fs.launcher("usr/share/applications/kde/org.kde.foo.desktop")
    mimeapps(fs, "[Added Associations]\na/b=kde-org.kde.foo.desktop;\n")

    assert find_left_behind(fs.root, fs.home) == ()


def test_the_legacy_user_location_and_system_config_are_read_and_comments_survive(fs):
    mimeapps(fs, "# a comment\n[Added Associations]\na/b=gone.desktop;\n",
             "~/.local/share/applications/mimeapps.list")
    mimeapps(fs, "[Default Applications]\na/b=gone2.desktop;\n", "etc/xdg/gnome-mimeapps.list")

    assert sorted(e.detail for e in find_left_behind(fs.root, fs.home)) == [
        "a/b: gone.desktop", "a/b: gone2.desktop"]


def test_a_package_owned_mimeapps_file_is_never_selected(fs):
    mimeapps(fs, "[Default Applications]\na/b=gone.desktop;\n", "etc/xdg/mimeapps.list")
    fs.dpkg_owns("/etc/xdg/mimeapps.list")

    assert find_left_behind(fs.root, fs.home) == ()


def test_without_a_home_only_system_locations_are_scanned(fs):
    fs.symlink(f"{SYS}/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")
    fs.launcher("~/.config/autostart/mine.desktop", exec_="/gone")

    assert paths(fs, LeftBehindKind.SYSTEMD_LINK) and len(find_left_behind(fs.root, None)) == 1
