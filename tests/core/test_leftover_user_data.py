"""Leftover User Data: exact name matches in the current user's home, never shared."""

import os
from dataclasses import replace

from karmel.core.leftovers import find_leftover_user_data
from karmel.core.model import FlatpakFacts, FlatpakKind, InstalledItem, RemovalMode, Source, item_identity


def item(name, source=Source.APT, **kw):
    return InstalledItem(name, "1", source, 0, True, **kw)


def found(fs, target, inventory=(), mode=RemovalMode.REMOVE):
    entries = find_leftover_user_data(target, [target, *inventory], fs.home, mode)
    return {str(e.path.relative_to(fs.home)): e for e in entries}


def test_matches_exact_names_in_the_snap_flatpak_and_xdg_folders(fs):
    for folder in ("snap/blender", ".var/app/blender", ".config/blender",
                   ".cache/blender", ".local/share/blender"):
        fs.file(f"~/{folder}/data", b"12345")

    assert sorted(found(fs, item("blender"))) == [
        ".cache/blender", ".config/blender", ".local/share/blender",
        ".var/app/blender", "snap/blender",
    ]


def test_lists_the_full_path_and_the_size_of_the_folder(fs):
    fs.file("~/.config/blender/a", b"123")
    fs.file("~/.config/blender/sub/b", b"45")

    entry = found(fs, item("blender"))[".config/blender"]

    assert entry.path == fs.home / ".config/blender"
    assert entry.size == 5


def test_only_exact_names_match(fs):
    for folder in (".config/blender-extras", ".config/Blender", ".config/blende",
                   ".cache/org.blender", "snap/blender2", ".var/app/blender.x"):
        fs.directory(f"~/{folder}")

    assert found(fs, item("blender")) == {}


def test_launcher_ids_and_window_classes_match_too(fs):
    fs.directory("~/.config/org.example.Tool")
    fs.directory("~/.local/share/ExampleWM")
    target = item("example-tool", launcher_ids=("org.example.Tool",), wm_classes=("ExampleWM",))

    assert sorted(found(fs, target)) == [".config/org.example.Tool", ".local/share/ExampleWM"]


def test_a_folder_that_matches_another_installed_item_is_not_offered(fs):
    fs.directory("~/.config/firefox")
    fs.directory("~/snap/firefox")
    fs.directory("~/.config/firefox-esr")
    apt_firefox = item("firefox")
    snap_firefox = item("firefox", Source.SNAP)

    assert found(fs, apt_firefox, [snap_firefox]) == {}
    assert found(fs, snap_firefox, [apt_firefox]) == {}


def test_a_folder_named_by_another_items_launcher_id_or_window_class_is_not_offered(fs):
    fs.directory("~/.config/shared")
    other = item("other", wm_classes=("shared",))

    assert found(fs, item("shared"), [other]) == {}
    assert found(fs, other, [item("shared")]) == {}


def test_other_items_do_not_hide_folders_they_do_not_match(fs):
    fs.directory("~/.config/blender")

    assert list(found(fs, item("blender"), [item("gimp")])) == [".config/blender"]


def test_untouched_when_nothing_matches_or_home_has_no_such_folders(fs):
    assert found(fs, item("blender")) == {}


def test_plain_files_and_symlinks_are_not_offered(fs, tmp_path):
    fs.file("~/.config/blender", b"just a file")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (fs.home / ".cache").mkdir()
    os.symlink(elsewhere, fs.home / ".cache/blender")

    assert found(fs, item("blender")) == {}


def test_ticked_under_remove_completely_and_unticked_under_remove(fs):
    fs.directory("~/.config/blender")

    assert not found(fs, item("blender"), mode=RemovalMode.REMOVE)[".config/blender"].ticked
    assert found(fs, item("blender"), mode=RemovalMode.REMOVE_COMPLETELY)[".config/blender"].ticked


def test_only_the_given_home_is_looked_in(fs, tmp_path):
    other_home = tmp_path / "other-user"
    (other_home / ".config/blender").mkdir(parents=True)
    fs.directory("~/.config/blender")

    entries = find_leftover_user_data(item("blender"), [], fs.home, RemovalMode.REMOVE)

    assert [e.path for e in entries] == [fs.home / ".config/blender"]


def test_a_flatpaks_appstream_name_is_never_used_to_match_leftover_user_data(fs):
    fs.directory("~/.config/firefox")
    fs.directory("~/.var/app/org.example.Tool")
    target = item("org.example.Tool", Source.FLATPAK, display_name="firefox", flatpak=FlatpakFacts(
        ref="app/org.example.Tool/x86_64/stable", kind=FlatpakKind.APP, per_user=False, origin="flathub"))

    assert sorted(found(fs, target)) == [".var/app/org.example.Tool"]


def test_system_and_user_flatpak_installs_of_one_ref_are_distinct(fs):
    fs.directory("~/.var/app/org.example.App")
    system = item("org.example.App", Source.FLATPAK, flatpak=FlatpakFacts(
        ref="app/org.example.App/x86_64/stable", kind=FlatpakKind.APP, per_user=False, origin="flathub"))
    user = replace(system, flatpak=replace(system.flatpak, per_user=True))

    assert item_identity(system) != item_identity(user)
    assert found(fs, system, [user]) == {}
    assert found(fs, user, [system]) == {}
