"""Manual Installs and AppImages report the privileged parts they ship or start."""

import stat

from karmel.backends.appimage import AppImageBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.core.trust import TrustLevel, rate

SETUID = 0o755 | stat.S_ISUID
UNIT = "[Service]\nExecStart={exec_}\n"


def manual(fs):
    return {i.name: i for i in ManualInstallBackend(fs.root, fs.home).list_items()}


def appimages(fs):
    return {i.name: i for i in AppImageBackend(fs.home, root=fs.root).list_items()}


def test_a_setuid_file_inside_an_opt_directory_is_reported(fs):
    fs.file("/opt/acme/bin/run", mode=0o755)
    fs.file("/opt/acme/lib/deep/helper", mode=SETUID)
    fs.file("/opt/acme/lib/group", mode=0o755 | stat.S_ISGID)
    fs.file("/opt/clean/bin/run", mode=0o755)

    items = manual(fs)

    assert items["acme"].privileges.setuid_files == (
        "/opt/acme/lib/deep/helper", "/opt/acme/lib/group")
    assert items["clean"].privileges.setuid_files == ()


def test_a_setuid_tool_in_usr_local_is_reported(fs):
    fs.file("/usr/local/bin/sticky", mode=SETUID)
    fs.file("/usr/local/bin/plain", mode=0o755)

    items = manual(fs)

    assert items["sticky"].privileges.setuid_files == ("/usr/local/bin/sticky",)
    assert items["plain"].privileges.setuid_files == ()


def test_a_setuid_symlink_target_outside_the_install_is_not_followed(fs):
    fs.file("/elsewhere/real", mode=SETUID)
    fs.directory("/opt/acme")
    (fs.root / "opt/acme/link").symlink_to(fs.root / "elsewhere/real")

    assert manual(fs)["acme"].privileges.setuid_files == ()


def test_a_root_service_that_starts_a_program_in_an_opt_directory(fs):
    fs.directory("/opt/acme/bin")
    fs.file("/etc/systemd/system/acme.service", UNIT.format(exec_="/opt/acme/bin/acmed -v").encode())
    fs.file("/etc/systemd/system/other.service", UNIT.format(exec_="/usr/bin/other").encode())
    fs.file("/etc/systemd/system/user.service",
            (UNIT.format(exec_="/opt/acme/bin/x") + "User=ann\n").encode())

    assert manual(fs)["acme"].privileges.root_services == ("/etc/systemd/system/acme.service",)


def test_a_service_start_prefix_character_is_skipped(fs):
    fs.directory("/opt/acme")
    fs.file("/etc/systemd/system/acme.service", UNIT.format(exec_="-/opt/acme/run").encode())

    assert len(manual(fs)["acme"].privileges.root_services) == 1


def test_an_autostart_entry_that_starts_a_program_in_an_opt_directory(fs):
    fs.directory("/opt/acme")
    fs.launcher("~/.config/autostart/acme.desktop", exec_="/opt/acme/acme --tray")
    fs.launcher("/etc/xdg/autostart/acme-system.desktop", exec_="/opt/acme/helper")
    fs.launcher("~/.config/autostart/off.desktop", exec_="/opt/acme/acme", extra="Hidden=true\n")

    entries = manual(fs)["acme"].privileges.autostart_entries

    assert entries == ("/etc/xdg/autostart/acme-system.desktop",
                       "/home/user/.config/autostart/acme.desktop")


def test_an_appimage_with_an_autostart_entry(fs):
    image = fs.appimage("~/Applications/krita.AppImage")
    fs.launcher("~/.config/autostart/krita.desktop", exec_=f'"{image}" %U')
    fs.appimage("~/Applications/quiet.AppImage")

    items = appimages(fs)

    assert items["krita"].privileges.autostart_entries == (
        "/home/user/.config/autostart/krita.desktop",)
    assert items["quiet"].privileges.autostart_entries == ()


def test_an_appimage_started_by_a_root_service(fs):
    image = fs.appimage("~/Applications/daemon.AppImage")
    fs.file("/etc/systemd/system/daemon.service", UNIT.format(exec_=str(image)).encode())

    assert appimages(fs)["daemon"].privileges.root_services == (
        "/etc/systemd/system/daemon.service",)


def test_an_unpackaged_item_with_any_of_them_still_shows_the_evidence(fs):
    fs.file("/opt/acme/helper", mode=SETUID)

    rating = rate(manual(fs)["acme"])

    assert rating.level is TrustLevel.UNVERIFIED
    assert any("ships" in e.text and "/opt/acme/helper" in e.text for e in rating.evidence)
