"""Seam 2: the ticked Cleanup Steps run after the Removal, in the same approved Operation."""

import pytest

from karmel.core.model import CleanupKind, RemovalMode
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.helper.test_helper_removal import installed, state
from tests.support.helper_run import APT_STEPS, plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib, libkeep")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("libkeep", auto=True)
    apt_root.add_installed("old", auto=True)  # unused before this Operation
    apt_root.add_installed("htop")
    apt_root.add_removed_with_config("long-gone")
    apt_root.add_cached_deb("old_1.0_all.deb", 4096)
    apt_root.add_cached_deb("lib_1.0_all.deb", 2048)
    return apt_root.build()


def status(root):
    return (root / "var/lib/dpkg/status").read_text()


def cached(root):
    return sorted(p.name for p in (root / "var/cache/apt/archives").glob("*.deb"))


def steps_of(result):
    return {s["name"]: s for s in result.result["steps"]}


def history(root):
    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    return entry


def run(root, *, steps=APT_STEPS, env=None, **plan):
    return run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app", steps=steps, **plan)),
                      env=env)


def test_ticked_steps_run_after_the_removal_and_each_reports_what_it_cleaned(root):
    result = run(root)

    assert result.code == Exit.OK
    assert result.result["status"] == "done"
    assert result.result["removed"] == ["app", "lib", "libkeep"]
    assert installed(root) == {"htop": True}
    assert "Package: long-gone" not in status(root)
    assert cached(root) == []
    steps = steps_of(result)
    assert list(steps) == ["unused_packages", "leftover_config", "package_cache"]
    assert {n: (s["outcome"], s["cleaned"]) for n, s in steps.items()} == {
        "unused_packages": ("done", ["old"]),
        "leftover_config": ("done", ["long-gone"]),
        "package_cache": ("done", ["lib_1.0_all.deb", "old_1.0_all.deb"]),
    }
    assert all(isinstance(s["space_freed"], int) for s in steps.values())


def test_the_steps_are_events_and_History_records_each_with_the_operation_done(root):
    result = run(root)

    events = [(e["name"], e["outcome"]) for e in result.events if e["event"] == "step"]
    assert events == [("remove", "done"), ("unused_packages", "done"),
                      ("leftover_config", "done"), ("package_cache", "done")]
    assert [e["phase"] for e in result.events if e["event"] == "phase"] == [
        "preparing", "changing", "verifying", "cleaning"]
    entry = history(root)
    assert entry.status == "done"
    assert [(s.name, s.outcome) for s in entry.steps] == events


def test_an_unticked_step_does_not_run(root):
    result = run(root, steps=(CleanupKind.PACKAGE_CACHE,))

    assert list(steps_of(result)) == ["package_cache"]
    assert "old" in installed(root)
    assert "Package: long-gone" in status(root)


def test_a_plan_with_no_steps_runs_none(root):
    result = run(root, steps=())

    assert result.result["steps"] == []
    assert "old" in installed(root)
    assert len(cached(root)) == 2


def test_unticked_dependencies_survive_the_cleanup(root):
    result = run(root, keep={"libkeep"})

    assert result.code == Exit.OK
    assert installed(root) == {"libkeep": True, "htop": True}
    assert steps_of(result)["unused_packages"]["cleaned"] == ["old"]


def test_leftover_configuration_never_takes_what_this_removal_just_removed(root):
    result = run(root, mode=RemovalMode.REMOVE)

    assert steps_of(result)["leftover_config"]["cleaned"] == ["long-gone"]
    assert "Package: app\nStatus: deinstall ok config-files" in status(root)


def test_a_step_that_would_take_a_protected_item_is_skipped_and_the_rest_run(apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("sudo", auto=True)
    apt_root.add_installed("old", auto=True)
    apt_root.add_cached_deb("old_1.0_all.deb", 4096)
    root = apt_root.build()

    result = run(root)

    assert result.code == Exit.OK and result.result["status"] == "done"
    unused = steps_of(result)["unused_packages"]
    assert unused["outcome"] == "skipped"
    assert "sudo" in unused["reason"]
    assert unused["cleaned"] == [] and unused["space_freed"] == 0
    assert {"sudo", "old"} <= set(installed(root))
    assert steps_of(result)["package_cache"]["outcome"] == "done"
    recorded = next(s for s in history(root).steps if s.name == "unused_packages")
    assert recorded.outcome == "skipped" and "sudo" in recorded.reason


def test_a_failed_step_is_reported_with_its_reason_and_nothing_is_rolled_back(root):
    result = run(root, env={"KARMEL_HELPER_TEST_DPKG": "unused-fails"})

    assert result.code == Exit.OK
    assert result.result["status"] == "done"  # the Removal is still done
    unused = steps_of(result)["unused_packages"]
    assert unused["outcome"] == "failed"
    assert "dpkg" in unused["reason"]
    assert steps_of(result)["package_cache"]["outcome"] == "done"  # later steps still run
    assert "app" not in installed(root)  # nothing rolled back
    assert "old" in installed(root)
    entry = history(root)
    assert entry.status == "done"
    failed = next(s for s in entry.steps if s.name == "unused_packages")
    assert failed.outcome == "failed" and "dpkg" in failed.reason


def test_no_step_runs_when_the_removal_did_not_happen(root):
    result = run(root, env={"KARMEL_HELPER_TEST_DPKG": "does-nothing"})

    assert result.code == Exit.FAILED
    assert "old" in installed(root)
    assert len(cached(root)) == 2


def test_a_step_with_nothing_to_clean_is_done_and_empty(apt_root):
    apt_root.add_installed("app")
    root = apt_root.build()

    result = run(root)

    assert {n: (s["outcome"], s["cleaned"]) for n, s in steps_of(result).items()} == {
        n: ("done", []) for n in ("unused_packages", "leftover_config", "package_cache")}


# -- the plan's steps are validated like everything else on stdin ------------------------

@pytest.mark.parametrize("steps", [
    "package_cache", ["unused_runtimes"], ["package_cache", "package_cache"], [3], ["rm -rf /"], None,
])
def test_a_plan_naming_a_step_the_helper_does_not_know_is_refused(root, steps):
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json({**preview_plan(root, "app").to_dict(), "steps": steps}))

    assert result.code == Exit.REFUSED
    assert state(root) == before


def test_a_plan_without_the_steps_field_is_refused(root):
    plan = preview_plan(root, "app").to_dict()
    del plan["steps"]

    assert run_helper(root, "remove", stdin=plan_json(plan)).code == Exit.REFUSED


def test_the_window_sends_only_the_steps_it_can_name_in_order(root):
    plan = preview_plan(root, "app", steps=(CleanupKind.PACKAGE_CACHE, CleanupKind.UNUSED_RUNTIMES,
                                            CleanupKind.UNUSED_PACKAGES))

    assert plan.steps == ("unused_packages", "package_cache")
