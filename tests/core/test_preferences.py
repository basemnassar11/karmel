from pathlib import Path

from karmel.backends.appimage import AppImageBackend
from karmel.preferences import Preferences


def test_added_appimage_folders_survive_a_restart(tmp_path):
    file = tmp_path / "config" / "preferences.json"
    prefs = Preferences(file)
    prefs.add_appimage_folder(tmp_path / "Tools")
    prefs.add_appimage_folder(tmp_path / "Tools")  # adding twice keeps one

    assert Preferences(file).appimage_folders == [tmp_path / "Tools"]


def test_a_folder_can_be_removed_again(tmp_path):
    file = tmp_path / "preferences.json"
    prefs = Preferences(file)
    prefs.add_appimage_folder(tmp_path / "a")
    prefs.add_appimage_folder(tmp_path / "b")
    prefs.remove_appimage_folder(tmp_path / "a")

    assert Preferences(file).appimage_folders == [tmp_path / "b"]


def test_missing_or_corrupt_file_means_no_folders(tmp_path):
    assert Preferences(tmp_path / "none.json").appimage_folders == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert Preferences(bad).appimage_folders == []


def test_a_folder_in_preferences_is_scanned_by_the_backend(fs, tmp_path):
    fs.appimage("~/Tools/tool.AppImage")
    prefs = Preferences(tmp_path / "preferences.json")
    prefs.add_appimage_folder(fs.home / "Tools")

    items = AppImageBackend(fs.home, extra_folders=lambda: prefs.appimage_folders).list_items()

    assert [i.name for i in items] == ["tool"]
    assert isinstance(prefs.appimage_folders[0], Path)
