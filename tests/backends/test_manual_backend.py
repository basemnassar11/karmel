import stat

from karmel.backends.manual import ManualInstallBackend
from karmel.core.inventory import scan
from karmel.core.model import Source


def listed(fs):
    return ManualInstallBackend(fs.root, fs.home).list_items()


def by_name(items):
    return {i.name: i for i in items}


def test_each_directory_directly_in_opt_is_a_manual_install(fs):
    fs.directory("/opt/acme")
    fs.file("/opt/acme/bin/run")
    fs.directory("/opt/other")
    fs.file("/opt/loose-file")  # a file is not an install directory

    items = listed(fs)

    assert sorted(i.name for i in items) == ["acme", "other"]
    assert {i.source for i in items} == {Source.MANUAL}
    assert by_name(items)["acme"].file_facts.path == str(fs.root / "opt/acme")


def test_a_directory_in_opt_that_a_package_owns_is_not_manual(fs):
    fs.directory("/opt/google/chrome")
    fs.directory("/opt/mine")
    fs.dpkg_owns("/opt", "/opt/google", "/opt/google/chrome")

    assert [i.name for i in listed(fs)] == ["mine"]


def test_a_directory_in_opt_with_only_deeper_package_files_is_not_manual(fs):
    fs.directory("/opt/vendor")
    fs.dpkg_owns("/opt/vendor/app/bin/run")

    assert listed(fs) == []


def test_software_in_usr_local_is_listed(fs):
    fs.file("/usr/local/bin/mytool", mode=0o755)
    fs.file("/usr/local/sbin/mydaemon", mode=0o755)
    fs.directory("/usr/local/go/bin")
    for standard in ("lib", "share", "etc", "include", "src", "man"):
        fs.directory(f"/usr/local/{standard}")

    assert sorted(i.name for i in listed(fs)) == ["go", "mydaemon", "mytool"]


def test_unowned_launchers_are_listed_in_system_and_user_launcher_directories(fs):
    fs.launcher("/usr/share/applications/owned.desktop")
    fs.launcher("/usr/share/applications/stray.desktop")
    fs.launcher("/usr/local/share/applications/local.desktop")
    fs.launcher("~/.local/share/applications/mine.desktop")
    fs.file("~/.local/share/applications/notes.txt")  # not a launcher
    fs.dpkg_owns("/usr/share/applications/owned.desktop")

    assert sorted(i.name for i in listed(fs)) == ["local", "mine", "stray"]


def test_a_launcher_for_an_appimage_belongs_to_the_appimage(fs):
    image = fs.appimage("~/Applications/krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=f'"{image}" %U')
    fs.launcher("~/.local/share/applications/other.desktop")

    assert [i.name for i in listed(fs)] == ["other"]


def test_file_facts_are_captured(fs):
    fs.directory("/opt/open", mode=0o777)
    fs.file("/usr/local/bin/sticky", mode=0o755 | stat.S_ISUID | stat.S_ISGID)
    fs.file("/usr/local/bin/plain", mode=0o755)

    items = by_name(listed(fs))

    assert items["open"].file_facts.world_writable
    assert items["open"].file_facts.owner
    assert items["sticky"].file_facts.setuid and items["sticky"].file_facts.setgid
    plain = items["plain"].file_facts
    assert not (plain.world_writable or plain.setuid or plain.setgid)


def test_a_setgid_directory_is_not_flagged(fs):
    fs.directory("/opt/shared", mode=0o755 | stat.S_ISGID)

    facts = by_name(listed(fs))["shared"].file_facts

    assert not facts.setgid


def test_visible_launchers_make_applications_and_the_opt_dir_they_start(fs):
    fs.directory("/opt/acme/bin")
    fs.directory("/opt/quiet")
    fs.launcher("~/.local/share/applications/acme.desktop", exec_="/opt/acme/bin/acme %F")
    fs.launcher("~/.local/share/applications/hidden.desktop", extra="NoDisplay=true\n")
    fs.file("/usr/local/bin/mytool", mode=0o755)

    inventory = scan([ManualInstallBackend(fs.root, fs.home)])

    assert sorted(i.name for i in inventory.applications) == ["acme", "acme"]
    assert sorted(i.name for i in inventory.system_components) == ["hidden", "mytool", "quiet"]


def test_an_env_prefix_in_exec_is_skipped_when_matching_an_opt_dir(fs):
    fs.directory("/opt/acme")
    fs.launcher("~/.local/share/applications/acme.desktop", exec_="env FOO=1 /opt/acme/run")

    items = by_name(listed(fs))

    assert items["acme"].has_visible_launcher


def test_the_machine_without_any_of_it_lists_nothing(fs):
    assert listed(fs) == []
    assert ManualInstallBackend(fs.root, fs.home).is_available()


def test_an_unowned_launcher_reports_its_id_and_window_class(fs):
    fs.launcher("~/.local/share/applications/org.example.Tool.desktop",
                extra="StartupWMClass=ExampleTool\n")

    (item,) = listed(fs)

    assert item.launcher_ids == ("org.example.Tool",)
    assert item.wm_classes == ("ExampleTool",)
