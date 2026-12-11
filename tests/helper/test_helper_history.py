"""Seam 2: the helper's History file, written as each step completes (test mode: under the fixture root)."""

import json
import os
import stat

import pytest

from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.helper.test_helper_failures import break_dependencies, interrupt_dpkg
from tests.support.helper_run import plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib, libkeep")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("libkeep", auto=True)
    apt_root.add_installed("other")
    return apt_root.build()


def history_file(root):
    return root / "var/lib/karmel/history.jsonl"


def lines(root):
    return [json.loads(line) for line in history_file(root).read_text().splitlines()]


def test_a_removal_is_recorded_with_its_steps_and_final_status(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))
    assert result.code == Exit.OK

    (entry,) = read_history(history_file(root))
    assert entry.kind == "remove"
    assert entry.items == ("app",)
    assert entry.orphaned_dependencies == ("lib", "libkeep")
    assert entry.user.uid == os.getuid()
    assert entry.time.tzinfo is not None
    assert entry.status == "done"
    assert [s.name for s in entry.steps] == ["remove"]
    assert entry.steps[0].outcome == "done"
    assert entry.space_freed == entry.steps[0].space_freed
    assert entry.home_folders == ()


def test_the_file_is_readable_by_all_users(root):
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    assert stat.S_IMODE(history_file(root).stat().st_mode) == 0o644


def test_unticked_dependencies_are_a_recorded_step(root):
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app", keep={"libkeep"})))

    (entry,) = read_history(history_file(root))
    assert [s.name for s in entry.steps] == ["keep", "remove"]
    assert entry.orphaned_dependencies == ("lib",)


def test_two_operations_are_two_entries_oldest_first(root):
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "other")))

    assert [e.items for e in read_history(history_file(root))] == [("app",), ("other",)]


def test_a_failed_removal_is_recorded_with_the_reason(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "stops-part-way"})
    assert result.code == Exit.INTERRUPTED

    (entry,) = read_history(history_file(root))
    assert entry.status == "interrupted"
    assert "did not finish" in entry.reason
    assert [(s.name, s.outcome) for s in entry.steps] == [("remove", "failed")]


def test_an_interrupted_removal_records_the_state_it_left(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "dies-mid-package"})

    (entry,) = read_history(history_file(root))
    assert entry.status == "interrupted"
    assert result.result["state"] in entry.reason
    assert "interrupted" in entry.reason.lower() and "Repair" in entry.reason


def test_a_removal_that_did_not_take_effect_records_failed_and_the_state(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "does-nothing"})
    assert result.code == Exit.FAILED

    (entry,) = read_history(history_file(root))
    assert entry.status == "failed"
    assert "still installed" in entry.reason
    assert result.result["state"] in entry.reason


def test_a_broken_package_system_is_recorded_as_failed_with_its_state(root):
    plan = preview_plan(root, "app")
    break_dependencies(root)
    result = run_helper(root, "remove", stdin=plan_json(plan))
    assert result.result["status"] == "broken"

    (entry,) = read_history(history_file(root))
    assert entry.status == "failed" and entry.steps == ()
    assert "Nothing was changed" in entry.reason
    assert result.result["state"] in entry.reason and "needy" in entry.reason


def test_an_interrupted_dpkg_found_before_starting_is_recorded_with_its_state(root):
    plan = preview_plan(root, "app")
    interrupt_dpkg(root, "other")
    result = run_helper(root, "remove", stdin=plan_json(plan))
    assert result.result["status"] == "broken"

    (entry,) = read_history(history_file(root))
    assert entry.status == "failed"
    assert "other" in entry.reason and "interrupted" in entry.reason.lower()


def test_a_busy_lock_is_recorded_as_failed(root):
    (root / "LOCKED").write_text("")
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    (entry,) = read_history(history_file(root))
    assert entry.status == "failed"
    assert entry.steps == ()


def test_stopping_before_the_system_changes_is_recorded_as_stopped_after_step_0(root):
    def cancel(send, event):
        if event.get("phase") == "preparing":
            send(b'{"cancel": true}\n')

    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")), on_event=cancel)

    (entry,) = read_history(history_file(root))
    assert entry.status == "stopped"
    assert entry.stopped_after_step == 0


def test_a_refused_plan_leaves_no_history(root):
    run_helper(root, "remove", stdin=b'{"nonsense": 1}\n')

    assert not history_file(root).exists()


def test_records_are_on_disk_even_if_the_helper_is_killed_mid_operation(root):
    """Kill the helper (SIGKILL) while the removal hangs: what already happened is recorded."""
    def kill_after_keep_step(event):
        return event.get("event") == "step" and event["name"] == "keep"

    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app", keep={"libkeep"})),
               env={"KARMEL_HELPER_TEST_DPKG": "hangs"}, kill_when=kill_after_keep_step)

    kinds = [(r["record"], r.get("name") or r.get("status")) for r in lines(root)]
    assert kinds == [("operation", "running"), ("step", "keep")]
    (entry,) = read_history(history_file(root))
    assert entry.status == "interrupted"
    assert [s.name for s in entry.steps] == ["keep"]


def test_a_torn_last_line_and_junk_are_skipped_when_reading(root):
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))
    with history_file(root).open("a") as f:
        f.write('not json\n{"record": "step", "operation": "x"\n')

    assert [e.status for e in read_history(history_file(root))] == ["done"]


def test_a_missing_file_is_an_empty_history(tmp_path):
    assert read_history(tmp_path / "nothing.jsonl") == []


# -- aborts and refusals are in the History too (nothing changed, but the user asked) ----------------

def test_a_system_that_changed_since_the_preview_is_recorded_as_abandoned(root):
    plan = preview_plan(root, "app")
    plan = plan.to_dict() | {"fingerprint": "0" * 64}  # the system is no longer what the Preview saw

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.result["status"] == "changed"
    (entry,) = read_history(history_file(root))
    assert (entry.status, entry.items, entry.steps) == ("abandoned", ("app",), ())
    assert "changed since the Preview" in entry.reason


def test_a_snap_removal_that_changed_since_the_preview_is_recorded_as_abandoned_too(tmp_path, snapd):
    from tests.support.snap_helper import run_snap_helper, snap_plan

    snapd.add_snap("bitwarden")
    plan = snap_plan(snapd, "bitwarden").to_dict() | {"fingerprint": "0" * 64}

    run_snap_helper(tmp_path, snapd, plan)

    (entry,) = read_history(history_file(tmp_path))
    assert (entry.status, entry.source) == ("abandoned", "snap")


def test_a_refused_removal_is_recorded_with_the_reason(apt_root):
    apt_root.add_installed("sudo")
    root = apt_root.build()

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "sudo")))

    assert result.code == Exit.REFUSED
    (entry,) = read_history(history_file(root))
    assert (entry.status, entry.items) == ("refused", ("sudo",))
    assert entry.reason == result.result["message"]


def test_a_history_that_cannot_be_written_is_said_in_the_result_and_the_removal_still_happens(root):
    (root / "var/lib/karmel").write_text("in the way")  # a file where the History's folder should be

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert "History" in result.result["message"] and "could not be" in result.result["message"]
