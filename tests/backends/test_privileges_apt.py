"""The APT backend reports the privileged parts a deb ships, read from its dpkg file list."""

import stat

from karmel.backends.apt import AptBackend
from karmel.core.trust import TrustLevel, rate
from tests.support.apt_root import UBUNTU_MAIN, Repo

SETUID = 0o755 | stat.S_ISUID
SERVICE = "[Unit]\nDescription=x\n[Service]\nExecStart=/usr/sbin/x\n"
RUNS_AS_ROOT_EXPLICITLY = SERVICE + "User=root\n"
RUNS_AS_USER = SERVICE + "User=www-data\n"
DYNAMIC_USER = SERVICE + "DynamicUser=yes\n"
AUTOSTART = "[Desktop Entry]\nType=Application\nExec=/usr/bin/x\n"
VENDOR = Repo(site="repo.vendor.example", origin="Vendor")


def privileges(apt_root, files, repos=(UBUNTU_MAIN,)):
    apt_root.add_installed("pkg", repos=repos)
    apt_root.add_files("pkg", files)
    (item,) = AptBackend(apt_root.build()).list_items()
    return item


def test_setuid_and_setgid_programs_are_reported(apt_root):
    item = privileges(apt_root, {
        "/usr/bin/sudo": ("", SETUID),
        "/usr/bin/wall": ("", 0o755 | stat.S_ISGID),
        "/usr/bin/ls": ("", 0o755),
    })

    assert item.privileges.setuid_files == ("/usr/bin/sudo", "/usr/bin/wall")


def test_a_service_with_no_user_runs_as_root(apt_root):
    item = privileges(apt_root, {"/usr/lib/systemd/system/x.service": (SERVICE, 0o644)})

    assert item.privileges.root_services == ("/usr/lib/systemd/system/x.service",)


def test_services_in_the_other_system_unit_folders_count_too(apt_root):
    item = privileges(apt_root, {
        "/lib/systemd/system/a.service": (SERVICE, 0o644),
        "/etc/systemd/system/b.service": (RUNS_AS_ROOT_EXPLICITLY, 0o644),
    })

    assert len(item.privileges.root_services) == 2


def test_a_service_run_by_another_user_is_not_a_root_service(apt_root):
    item = privileges(apt_root, {
        "/usr/lib/systemd/system/a.service": (RUNS_AS_USER, 0o644),
        "/usr/lib/systemd/system/b.service": (DYNAMIC_USER, 0o644),
        "/usr/lib/systemd/user/c.service": (SERVICE, 0o644),  # a user service
        "/usr/lib/systemd/system/d.timer": (SERVICE, 0o644),  # not a service
    })

    assert item.privileges.root_services == ()


def test_autostart_entries_are_reported_unless_hidden(apt_root):
    item = privileges(apt_root, {
        "/etc/xdg/autostart/tray.desktop": (AUTOSTART, 0o644),
        "/etc/xdg/autostart/off.desktop": (AUTOSTART + "Hidden=true\n", 0o644),
        "/usr/share/applications/app.desktop": (AUTOSTART, 0o644),
    })

    assert item.privileges.autostart_entries == ("/etc/xdg/autostart/tray.desktop",)


def test_files_the_list_names_but_the_disk_lacks_are_ignored(apt_root):
    apt_root.add_installed("pkg")
    apt_root.add_files("pkg", {"/usr/bin/real": ("", SETUID)})
    root = apt_root.build()
    (root / "usr/bin/real").unlink()

    (item,) = AptBackend(root).list_items()

    assert item.privileges.setuid_files == ()


def test_sudo_from_the_ubuntu_archive_stays_trusted_with_the_setuid_shown(apt_root):
    item = privileges(apt_root, {"/usr/bin/sudo": ("", SETUID)})

    rating = rate(item)

    assert rating.level is TrustLevel.TRUSTED
    assert any("setuid" in e.text and "/usr/bin/sudo" in e.text for e in rating.evidence)


def test_a_third_party_deb_that_ships_a_setuid_program_is_capped_at_likely_safe(apt_root):
    item = privileges(apt_root, {"/usr/bin/helper": ("", SETUID)}, repos=(VENDOR,))

    assert rate(item).level is TrustLevel.LIKELY_SAFE
