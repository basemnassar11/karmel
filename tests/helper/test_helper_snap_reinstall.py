"""Seam 2: a snap Reinstall through the helper's process boundary, against a fake snapd.

A real Removal (through the helper) writes the History and makes snapd keep a backup snapshot;
the Reinstall reads both. Nothing here talks to the real snapd: the fake records every POST.
"""

import pytest

from karmel.backends.snap import SnapBackend
from karmel.core.model import RemovalMode
from karmel.helper.protocol import Exit
from karmel.history import history_path, read_history
from tests.support.reinstall_run import last_removal, reinstall_plan, run_reinstall, steps_of
from tests.support.snap_helper import run_snap_helper, snap_plan

STABLE = "latest/stable"


@pytest.fixture
def snapd(snapd, tmp_path):
    """bitwarden 1.0 was installed from stable, then removed (so snapd holds a snapshot); the store has 2.0."""
    snapd.add_snap("bitwarden", channel=STABLE)
    assert run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden")).code == Exit.OK
    snapd.add_store_snap("bitwarden", "2.0", STABLE)
    snapd.posts.clear()
    return snapd


def plan(snapd, tmp_path, **kw):
    return reinstall_plan(last_removal(tmp_path, "bitwarden"), SnapBackend(snapd.socket), **kw)


def run(tmp_path, snapd, the_plan, **kw):
    return run_reinstall(tmp_path, the_plan, env={"KARMEL_HELPER_TEST_SNAPD": str(snapd.socket)}, **kw)


def names(snapd):
    return sorted(s["name"] for s in snapd.snaps)


def test_a_removal_records_the_channel_it_was_tracking(snapd, tmp_path):
    entry = last_removal(tmp_path, "bitwarden")

    assert (entry.source, entry.details["channel"], entry.details["confinement"]) == ("snap", STABLE, "strict")


def test_a_reinstall_installs_from_the_same_channel_through_snapd(snapd, tmp_path):
    result = run(tmp_path, snapd, plan(snapd, tmp_path))

    assert result.code == Exit.OK and result.result["installed"] == ["bitwarden"]
    assert snapd.posts == [("/v2/snaps/bitwarden", {"action": "install", "channel": STABLE})]
    assert names(snapd) == ["bitwarden"] and snapd.snaps[0]["version"] == "2.0"  # the version offered now


def test_the_backup_snapshot_is_restored_only_when_the_plan_ticks_it(snapd, tmp_path):
    result = run(tmp_path, snapd, plan(snapd, tmp_path, restore_snapshot=True))

    assert result.code == Exit.OK and result.result["restored"] is True
    assert snapd.restores == [(1, ["bitwarden"])]
    assert steps_of(tmp_path) == [("install", "done"), ("restore_snapshot", "done")]


def test_without_the_tick_the_snapshot_is_left_alone(snapd, tmp_path):
    run(tmp_path, snapd, plan(snapd, tmp_path))

    assert snapd.restores == [] and steps_of(tmp_path) == [("install", "done")]


def test_a_snapshot_snapd_no_longer_has_cannot_be_ticked(snapd, tmp_path):
    preview = plan(snapd, tmp_path, restore_snapshot=True).to_dict()
    snapd.snapshot_sets.clear()  # it expired between the Preview and the confirmation

    result = run(tmp_path, snapd, preview)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert snapd.posts == [] and names(snapd) == []


def test_a_failed_restore_does_not_undo_the_installation(snapd, tmp_path):
    snapd.fail = lambda route, body: "cannot restore" if route == "/v2/snapshots" else None

    result = run(tmp_path, snapd, plan(snapd, tmp_path, restore_snapshot=True))

    assert result.code == Exit.OK and result.result["restored"] is False
    assert "cannot restore" in result.result["message"] and names(snapd) == ["bitwarden"]
    assert steps_of(tmp_path) == [("install", "done"), ("restore_snapshot", "failed")]
    assert [e for e in read_history(history_path(tmp_path)) if e.kind == "reinstall"][-1].status == "done"


def test_a_snap_installed_again_is_refused_without_a_post(snapd, tmp_path):
    the_plan = plan(snapd, tmp_path)
    snapd.add_snap("bitwarden")

    result = run(tmp_path, snapd, the_plan)

    assert result.code == Exit.REFUSED and "installed again already" in result.result["message"]
    assert snapd.posts == []


def test_a_snap_the_store_dropped_from_the_channel_is_refused(snapd, tmp_path):
    the_plan = plan(snapd, tmp_path)
    snapd.store.clear()

    result = run(tmp_path, snapd, the_plan)

    assert result.code == Exit.REFUSED and "no longer offered" in result.result["message"]
    assert snapd.posts == []


def test_a_new_version_since_the_preview_aborts_with_nothing_changed(snapd, tmp_path):
    the_plan = plan(snapd, tmp_path)
    snapd.add_store_snap("bitwarden", "2.1", STABLE)

    result = run(tmp_path, snapd, the_plan)

    assert result.code == Exit.NOTHING_CHANGED and snapd.posts == []


def test_another_snapd_change_in_progress_is_a_busy_lock(snapd, tmp_path):
    the_plan = plan(snapd, tmp_path)
    snapd.busy = True

    result = run(tmp_path, snapd, the_plan)

    assert result.code == Exit.LOCK_BUSY and names(snapd) == []


def test_an_installation_that_snapd_says_is_done_but_is_not_there_is_reported_failed(snapd, tmp_path):
    snapd.ignores_removal = True

    result = run(tmp_path, snapd, plan(snapd, tmp_path))

    assert result.code == Exit.FAILED and "not installed" in result.result["message"]


def test_a_failed_change_is_reported_with_snapds_words(snapd, tmp_path):
    snapd.fail = lambda route, body: "cannot download"

    result = run(tmp_path, snapd, plan(snapd, tmp_path))

    assert result.code == Exit.FAILED and "cannot download" in result.result["message"]
    assert steps_of(tmp_path) == [("install", "failed")]


def test_a_removed_completely_snap_has_no_snapshot_to_offer(snapd, tmp_path):
    snapd.add_snap("other", channel=STABLE)
    run_snap_helper(tmp_path, snapd, snap_plan(snapd, "other", RemovalMode.REMOVE_COMPLETELY))
    snapd.add_store_snap("other", "3.0", STABLE)

    preview = reinstall_plan(last_removal(tmp_path, "other"), SnapBackend(snapd.socket))

    assert not preview.restore_snapshot
    assert run(tmp_path, snapd, preview).code == Exit.OK and snapd.restores == []


def test_the_plan_cannot_name_an_arbitrary_channel(snapd, tmp_path):
    """The channel comes from the History, never from the plan: a plan has no field for it."""
    result = run(tmp_path, snapd, {**plan(snapd, tmp_path).to_dict(), "channel": "latest/edge"})

    assert result.code == Exit.REFUSED and snapd.posts == []


def test_a_restore_can_only_be_ticked_for_a_snap(snapd, tmp_path):
    result = run_reinstall(tmp_path, {**plan(snapd, tmp_path).to_dict(), "source": "apt", "restore_snapshot": True})

    assert result.code == Exit.REFUSED


def test_a_store_that_cannot_be_reached_refuses_with_its_reason(snapd, tmp_path):
    the_plan = plan(snapd, tmp_path)
    snapd.store_down = True

    result = run(tmp_path, snapd, the_plan)

    assert result.code == Exit.REFUSED and "did not answer" in result.result["message"]
