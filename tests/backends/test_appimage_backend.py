import os
import stat

import pytest

from karmel.backends.appimage import AppImageBackend
from karmel.backends.base import ScanCancelled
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


def test_nested_appimages_in_folders_the_user_added_are_found(fs):
    fs.appimage("~/Tools/category/tool.AppImage")

    items = listed(fs, extra_folders=lambda: [fs.home / "Tools"])

    assert names(items) == ["tool"]


def test_subfolders_are_searched(fs):
    fs.appimage("~/Downloads/sub/nested.AppImage")

    assert names(listed(fs)) == ["nested"]


def test_deeply_nested_folders_are_searched(fs):
    nested = "/".join(["d"] * 200)
    fs.appimage(f"~/Applications/{nested}/deep.AppImage")

    assert names(listed(fs)) == ["deep"]


def test_hidden_subfolders_are_searched(fs):
    fs.appimage("~/Applications/.hidden/secret.AppImage")

    assert names(listed(fs)) == ["secret"]


def test_symlinks_are_not_followed(fs):
    real = fs.appimage("~/Tools/real.AppImage")
    (fs.home / "Applications").mkdir()
    os.symlink(real, fs.home / "Applications" / "link.AppImage")

    assert listed(fs) == []


def test_symlinked_subfolders_and_cycles_are_not_followed(fs):
    outside = fs.appimage("/outside/secret.AppImage")
    fs.symlink("~/Downloads/escape", str(outside.parent))
    fs.appimage("~/Applications/a.AppImage")
    fs.symlink("~/Applications/cycle", str(fs.home / "Applications"))

    assert names(listed(fs)) == ["a"]


def test_a_configured_folder_that_is_a_symlink_is_still_scanned(fs):
    fs.appimage("~/RealApps/nested/App.AppImage")
    link = fs.symlink("~/Tools", str(fs.home / "RealApps"))

    items = listed(fs, extra_folders=lambda: [link])

    assert [i.file_facts.path for i in items] == [str(link / "nested" / "App.AppImage")]


def test_overlapping_folders_through_a_symlink_are_listed_once(fs):
    real = fs.appimage("~/Applications/Games/Game.AppImage")
    alias = fs.symlink("~/Games", str(real.parent))

    items = listed(fs, extra_folders=lambda: [alias, real.parent])

    assert [i.file_facts.path for i in items] == [str(real)]


def test_the_first_configured_folder_keeps_its_path_spelling(fs):
    real = fs.appimage("~/Shared/app.AppImage")
    alias = fs.symlink("~/Alias", str(real.parent))

    items = listed(fs, extra_folders=lambda: [alias, real.parent])

    assert len(items) == 1
    assert items[0].file_facts.path == str(alias / "app.AppImage")


def test_a_missing_folder_is_skipped(fs):
    assert listed(fs) == []


def test_nested_files_need_the_magic_bytes_not_just_the_extension(fs):
    fs.file("~/Downloads/sub/fake.AppImage", b"just text, not an AppImage")
    fs.file("~/Downloads/sub/plain-binary", b"\x7fELF" + b"\x00" * 30)
    fs.file("~/Downloads/sub/short.AppImage", b"\x7fE")
    fs.appimage("~/Downloads/sub/real.AppImage")

    assert names(listed(fs)) == ["real"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_subfolders_are_skipped(fs):
    locked = fs.directory("~/Downloads/locked")
    fs.appimage("~/Downloads/locked/secret.AppImage")
    os.chmod(locked, 0)
    fs.appimage("~/Downloads/visible/ok.AppImage")
    try:
        assert names(listed(fs)) == ["ok"]
    finally:
        os.chmod(locked, 0o755)


def test_same_basename_appimages_in_different_subfolders_are_separate_items(fs):
    one = fs.appimage("~/Applications/Games/App.AppImage")
    two = fs.appimage("~/Applications/Tools/App.AppImage")

    items = listed(fs)

    assert names(items) == ["App", "App"]
    assert sorted(i.file_facts.path for i in items) == sorted([str(one), str(two)])
    assert all(i.source is Source.APPIMAGE and i.explicitly_installed for i in items)


def test_discovery_order_is_deterministic(fs):
    fs.appimage("~/Applications/c.AppImage")
    fs.appimage("~/Applications/a/2.AppImage")
    fs.appimage("~/Applications/a/1.AppImage")
    fs.appimage("~/Applications/b.AppImage")

    first = [i.name for i in listed(fs)]
    second = [i.name for i in listed(fs)]

    assert first == ["1", "2", "b", "c"]
    assert second == first


def test_cancellation_is_checked_during_nested_traversal(fs):
    depth = 20
    fs.directory(f"~/Applications/{'/'.join(['d'] * depth)}")
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 5

    with pytest.raises(ScanCancelled):
        AppImageBackend(fs.home).list_items(cancelled=cancelled)


def test_progress_reports_each_configured_folder(fs):
    fs.appimage("~/Applications/Games/a.AppImage")
    fs.appimage("~/Tools/t.AppImage")
    folders = [fs.home / "Tools", fs.home / "Applications/Games"]
    seen = []

    items = AppImageBackend(fs.home, extra_folders=lambda: folders).list_items(
        progress=lambda done, total: seen.append((done, total))
    )

    assert names(items) == ["a", "t"]
    assert seen == [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)]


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
    fs.appimage("~/Applications/Games/b.AppImage")

    inventory = scan([AppImageBackend(fs.home)])

    assert names(inventory.applications) == ["a", "b"]
