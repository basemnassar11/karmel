"""Seam 2: which paths in a user's home the helper will touch, and the Trash move itself.

Everything runs unprivileged in a fake home folder; nothing here touches the real one.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from karmel.helper.user_files import UnsafePath, check_leftover_path, check_on_disk, trash_paths

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def home(user_home):
    return user_home


def leftover(home, text, names=("app",)):
    return check_leftover_path(text, home, names)


# -- the confirmed Leftover User Data, exactly (pure: no filesystem is read) -------

@pytest.mark.parametrize("sub", ["snap", ".var/app", ".config", ".cache", ".local/share"])
def test_each_data_folder_named_exactly_like_the_item_is_accepted(home, sub):
    assert leftover(home, f"{home}/{sub}/app") == home / sub / "app"


def test_the_launcher_id_and_window_class_names_are_accepted_too(home):
    assert leftover(home, f"{home}/.config/org.x.App", names=("app", "org.x.App"))


@pytest.mark.parametrize("text", [
    "{home}/.config/other",  # someone else's folder
    "{home}/.config/app2",  # a longer name is not an exact match
    "{home}/.config/App",  # case matters
    "{home}/.config/app/",  # one canonical spelling only
    "{home}/.config/app/sub",  # not the folder itself
    "{home}/.config/../.ssh",  # climbing out
    "{home}/.config/app/../../.ssh",
    "{home}/Documents/app",  # not a known data folder
    "{home}/.config",  # a data root itself
    "{home}",
    "{home}/",
    "/etc/app",
    "/root/.config/app",
    "{home}-other/.config/app",  # a sibling that shares the prefix
    "/home/someone-else/.config/app",
    ".config/app",  # relative
    "~/.config/app",
    "",
    "{home}/.config/app\0",
])
def test_anything_else_is_refused(home, text):
    with pytest.raises(UnsafePath):
        leftover(home, text.format(home=home))


# -- what is on disk, checked as the user (no symlink escapes) ---------------------

def test_a_directory_and_a_regular_file_inside_home_pass(home):
    (home / ".config/app").mkdir(parents=True)
    (home / ".config/app/f").write_text("x")
    (home / "plain").write_text("x")

    check_on_disk(home / ".config/app", home)
    check_on_disk(home / ".config/app/f", home)
    check_on_disk(home / "plain", home)


def test_a_symlink_as_the_path_is_refused_even_when_it_points_inside_home(home):
    (home / "real").mkdir()
    (home / "link").symlink_to(home / "real")
    with pytest.raises(UnsafePath):
        check_on_disk(home / "link", home)


def test_a_symlinked_folder_on_the_way_is_refused(home, tmp_path):
    outside = tmp_path / "outside"
    (outside / "app").mkdir(parents=True)
    (home / ".config").symlink_to(outside)  # ~/.config -> somewhere else
    with pytest.raises(UnsafePath):
        check_on_disk(home / ".config/app", home)


def test_a_missing_path_and_special_files_are_refused(home):
    os.mkfifo(home / "fifo")
    for name in ("missing", "fifo"):
        with pytest.raises(UnsafePath):
            check_on_disk(home / name, home)


def test_home_itself_and_paths_outside_it_are_refused(home, tmp_path):
    (tmp_path / "x").write_text("x")
    for path in (home, tmp_path / "x", home / ".." / "x"):
        with pytest.raises(UnsafePath):
            check_on_disk(path, home)


# -- the move to the Trash ---------------------------------------------------------
# GLib caches the data folder on first use, so each case runs in a process of its own.

SNIPPET = ("import json,sys; from pathlib import Path; from karmel.helper.user_files import trash_paths; "
           "print(json.dumps(trash_paths([Path(p) for p in sys.argv[2:]], Path(sys.argv[1]))))")


def trash(home, *paths):
    env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share")}
    run = subprocess.run([sys.executable, "-c", SNIPPET, str(home), *map(str, paths)], env=env,
                         cwd=REPO, capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


def test_a_folder_is_moved_to_the_trash_whole(home):
    (home / ".config/app/sub").mkdir(parents=True)
    (home / ".config/app/sub/f").write_text("keep me")

    outcomes = trash(home, home / ".config/app")

    assert outcomes == {str(home / ".config/app"): ""}
    assert not (home / ".config/app").exists()
    trash_dir = home / ".local/share/Trash"
    assert (trash_dir / "files/app/sub/f").read_text() == "keep me"
    assert f"Path={home}/.config/app" in (trash_dir / "info/app.trashinfo").read_text()


def test_one_unsafe_path_fails_alone_and_the_others_still_move(home, tmp_path):
    (home / "a").write_text("a")
    (home / "link").symlink_to(tmp_path)
    (home / "b").write_text("b")

    outcomes = trash(home, home / "a", home / "link", home / "b")

    assert outcomes[str(home / "a")] == "" and outcomes[str(home / "b")] == ""
    assert outcomes[str(home / "link")] != ""
    assert (home / "link").is_symlink() and tmp_path.exists()  # the link and its target stay
    assert not (home / "a").exists() and not (home / "b").exists()
