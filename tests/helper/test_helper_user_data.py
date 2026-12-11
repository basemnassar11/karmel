"""Seam 2: ticked Leftover User Data is moved to the user's Trash by the helper.

The helper runs unprivileged in test mode with a fake home folder (KARMEL_HELPER_TEST_HOME,
on a normal filesystem so Gio can trash). Nothing here touches the real home folder or Trash.
"""

import pytest

from karmel.backends.apt import AptBackend
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.support.helper_run import APT_STEPS, plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("other")
    return apt_root.build()


@pytest.fixture
def home(user_home):
    for folder in (".config/app", ".cache/app", ".config/other"):
        (user_home / folder).mkdir(parents=True)
        (user_home / folder / "data").write_text(folder)
    return user_home


def run(root, home, plan, **kw):
    env = {"KARMEL_HELPER_TEST_HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"),
           "HOME": str(home), **kw.pop("env", {})}
    return run_helper(root, "remove", stdin=plan_json(plan), env=env, **kw)


def installed(root):
    return {i.name for i in AptBackend(root).list_items()}


def trashed(home):
    return sorted(p.name for p in (home / ".local/share/Trash/files").glob("*"))


def test_ticked_folders_are_moved_to_the_trash_after_the_removal(root, home):
    plan = preview_plan(root, "app", user_data=[home / ".config/app", home / ".cache/app"])

    result = run(root, home, plan)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert installed(root) == {"other"}
    assert not (home / ".config/app").exists() and not (home / ".cache/app").exists()
    assert (home / ".local/share/Trash/files/app/data").exists()
    assert sorted(result.result["trashed"]) == sorted([str(home / ".config/app"), str(home / ".cache/app")])
    assert result.result["trash_note"] == "moved to Trash; empty Trash to free it"
    assert result.result["user_data_failed"] == []


def test_unticked_data_and_other_items_data_stay(root, home):
    run(root, home, preview_plan(root, "app", user_data=[home / ".config/app"]))

    assert (home / ".cache/app/data").exists()  # not ticked
    assert (home / ".config/other/data").exists()  # someone else's
    assert trashed(home) == ["app"]


def test_with_nothing_ticked_nothing_in_home_is_touched_and_no_note_is_made(root, home):
    result = run(root, home, preview_plan(root, "app"))

    assert result.code == Exit.OK
    assert (home / ".config/app/data").exists() and not (home / ".local/share/Trash").exists()
    assert result.result["trashed"] == []


def test_each_trashed_folder_is_a_history_step_naming_the_folder(root, home):
    run(root, home, preview_plan(root, "app", user_data=[home / ".config/app"]))

    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    steps = [(s.name, s.outcome, s.home_folder) for s in entry.steps]
    assert steps == [("remove", "done", ""), ("user_data", "done", str(home / ".config/app"))]
    assert entry.status == "done"


@pytest.mark.parametrize("bad", [
    "{home}/.config/other",  # another item's folder
    "{home}/.config/app/data",  # inside the folder, not the folder
    "{home}/.config/../.ssh",
    "{home}/Documents",
    "/etc",
    "relative/path",
])
def test_a_path_that_is_not_this_items_leftover_data_refuses_the_whole_plan(root, home, bad):
    plan = preview_plan(root, "app").to_dict()
    plan["user_data"] = [bad.format(home=home)]

    result = run(root, home, plan)

    assert result.code == Exit.REFUSED
    assert installed(root) == {"app", "other"}  # nothing was removed
    assert (home / ".config/other/data").exists()


@pytest.mark.parametrize("bad", ["x", {"a": 1}, [1], [None], [""], ["/a\0b"], ["/a"] * 2, ["/a"] * 99])
def test_a_malformed_user_data_field_refuses_the_plan(root, home, bad):
    plan = preview_plan(root, "app").to_dict()
    plan["user_data"] = bad

    assert run(root, home, plan).code == Exit.REFUSED
    assert installed(root) == {"app", "other"}


def test_a_symlink_swapped_in_after_the_preview_is_not_followed(root, home, tmp_path):
    plan = preview_plan(root, "app", user_data=[home / ".config/app"])
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "keep").write_text("keep")
    for child in (home / ".config/app").iterdir():
        child.unlink()
    (home / ".config/app").rmdir()
    (home / ".config/app").symlink_to(precious)

    result = run(root, home, plan)

    assert result.code == Exit.OK  # the removal itself still happened and is not undone
    assert installed(root) == {"other"}
    assert (precious / "keep").read_text() == "keep"
    assert (home / ".config/app").is_symlink()
    (failure,) = result.result["user_data_failed"]
    assert failure["path"] == str(home / ".config/app") and "link" in failure["reason"]
    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    assert entry.status == "done" and [s.outcome for s in entry.steps] == ["done", "failed"]


def test_nothing_is_trashed_when_the_removal_fails(root, home):
    plan = preview_plan(root, "app", user_data=[home / ".config/app"])

    result = run(root, home, plan, env={"KARMEL_HELPER_TEST_DPKG": "does-nothing"})

    assert result.code == Exit.FAILED
    assert (home / ".config/app/data").exists()



def test_an_apt_removal_trashes_the_user_data_after_its_cleanup_steps(apt_root, user_home):
    apt_root.add_installed("app")
    apt_root.add_installed("old", auto=True)
    (user_home / ".config/app").mkdir(parents=True)
    root = apt_root.build()
    plan = preview_plan(root, "app", user_data=[user_home / ".config/app"], steps=APT_STEPS)

    result = run(root, user_home, plan)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert [(s["name"], s["outcome"]) for s in result.result["steps"]][0] == ("unused_packages", "done")
    assert result.result["trashed"] == [str(user_home / ".config/app")]
    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    names = [s.name for s in entry.steps]
    assert names.index("package_cache") < names.index("user_data")
