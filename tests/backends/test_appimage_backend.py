import os
import stat

from karmel.backends.appimage import AppImageBackend
from karmel.core.inventory import scan
from karmel.core.model import Source


def listed(fs, **kw):
    return AppImageBackend(fs.home, **kw).list_items()


def names(items):
    return sorted(i.name for i in items)


def test_appimages_are_found_in_the_standard_folders(fs):
    fs.appimage("~/Applications/Krita-5.2.AppImage")
    fs.appimage("~/Downloads/obsidian.AppImage")
    fs.appimage("~/.local/bin/nvim")  # no extension, still an AppImage

    items = listed(fs)

    assert names(items) == ["Krita-5.2", "nvim", "obsidian"]
    assert {i.source for i in items} == {Source.APPIMAGE}


def test_a_file_needs_the_magic_bytes_not_just_the_extension(fs):
    fs.file("~/Downloads/fake.AppImage", b"just text, not an AppImage")
    fs.file("~/Downloads/plain-binary", b"\x7fELF" + b"\x00" * 30)
    fs.file("~/Downloads/short.AppImage", b"\x7fE")
    fs.appimage("~/Downloads/real.AppImage")

    assert names(listed(fs)) == ["real"]


def test_folders_the_user_added_are_scanned_too(fs):
    fs.appimage("~/Tools/tool.AppImage")

    items = listed(fs, extra_folders=lambda: [fs.home / "Tools"])

    assert names(items) == ["tool"]


def test_symlinks_and_subfolders_are_not_followed(fs):
    real = fs.appimage("~/Tools/real.AppImage")
    (fs.home / "Applications").mkdir()
    os.symlink(real, fs.home / "Applications" / "link.AppImage")
    fs.appimage("~/Downloads/sub/nested.AppImage")

    assert listed(fs) == []


def test_a_missing_folder_is_skipped(fs):
    assert listed(fs) == []


def test_item_reports_size_and_file_facts(fs):
    path = fs.appimage("~/Applications/a.AppImage", mode=0o755)

    [item] = listed(fs)

    assert item.installed_size == path.stat().st_size
    facts = item.file_facts
    assert facts.path == str(path)
    assert facts.owner  # the user that owns the fixture file
    assert not (facts.world_writable or facts.setuid or facts.setgid)


def test_world_writable_and_setuid_setgid_are_captured(fs):
    fs.appimage("~/Applications/ww.AppImage", mode=0o757)
    fs.appimage("~/Applications/su.AppImage", mode=0o755 | stat.S_ISUID)
    fs.appimage("~/Applications/sg.AppImage", mode=0o755 | stat.S_ISGID)

    by_name = {i.name: i.file_facts for i in listed(fs)}

    assert by_name["ww"].world_writable
    assert by_name["su"].setuid and not by_name["su"].setgid
    assert by_name["sg"].setgid and not by_name["sg"].setuid


def test_appimages_are_applications_and_merge_into_the_inventory(fs):
    fs.appimage("~/Applications/a.AppImage")

    inventory = scan([AppImageBackend(fs.home)])

    assert names(inventory.applications) == ["a"]
