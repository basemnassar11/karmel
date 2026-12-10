"""Seam 2: a snap Removal through the helper's process boundary, against a fake snapd.

snapd is changed only by POSTs to its REST API (ADR 0003); the fake records every one.
"""

import pytest

from karmel.core.model import CleanupKind, RemovalMode
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.support.helper_run import plan_json, run_helper
from tests.support.snap_helper import run_snap_helper, snap_plan


@pytest.fixture
def snapd(snapd):
    snapd.add_snap("bitwarden", launcher=True)
    snapd.add_snap("other")
    snapd.add_old_revision("other", "41")
    snapd.add_old_revision("other", "40")
    return snapd


def names(snapd):
    return sorted(s["name"] for s in snapd.snaps)


def posts(snapd):
    return [body for _, body in snapd.posts]


# -- the two Removal Modes (ADR 0003) -------------------------------------------------------

def test_remove_keeps_the_backup_snapshot(tmp_path, snapd):
    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert result.code == Exit.OK
    assert result.result["status"] == "done"
    assert result.result["removed"] == ["bitwarden"]
    assert ("/v2/snaps/bitwarden", {"action": "remove"}) in snapd.posts  # no purge: snapshot kept
    assert snapd.snapshots == ["bitwarden"]
    assert "bitwarden" not in names(snapd)


def test_remove_completely_purges_so_no_snapshot_is_kept(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden", RemovalMode.REMOVE_COMPLETELY)

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.OK
    assert ("/v2/snaps/bitwarden", {"action": "remove", "purge": True}) in snapd.posts
    assert snapd.snapshots == []
    assert "bitwarden" not in names(snapd)


def test_it_reports_phases_and_the_progress_of_snapds_change(tmp_path, snapd):
    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    phases = [(e["phase"], e["cancellable"]) for e in result.events if e["event"] == "phase"]
    assert phases == [("preparing", True), ("changing", False), ("verifying", False)]
    assert any(e["event"] == "progress" and e["done"] == e["total"] for e in result.events)


# -- the Cleanup Step: old revisions of other snaps -----------------------------------------

def test_old_revisions_of_other_snaps_are_removed_one_revision_at_a_time(tmp_path, snapd):
    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert result.code == Exit.OK
    revision_posts = [p for p in snapd.posts if "revision" in p[1]]
    assert sorted(revision_posts, key=lambda p: p[1]["revision"]) == [
        ("/v2/snaps/other", {"action": "remove", "revision": "40"}),
        ("/v2/snaps/other", {"action": "remove", "revision": "41"}),
    ]
    assert snapd.old_revisions == []
    assert [s["revision"] for s in snapd.snaps if s["name"] == "other"] == ["42"]  # current one stays
    summary = {s["name"]: s for s in result.result["steps"]}["old_snap_revisions"]  # in the summary, with its space
    assert summary["outcome"] == "done" and sorted(summary["cleaned"]) == ["other 40", "other 41"]
    assert isinstance(summary["space_freed"], int)


def test_an_unticked_cleanup_step_leaves_the_old_revisions(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden", unticked={CleanupKind.OLD_SNAP_REVISIONS})

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.OK
    assert posts(snapd) == [{"action": "remove"}]
    assert len(snapd.old_revisions) == 2


def test_a_plan_naming_a_current_revision_is_abandoned_before_anything_changes(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden").to_dict()
    plan["old_revisions"] = [["other", "42"]]  # the active revision of another snap

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "changed"
    assert snapd.posts == []


def test_a_revision_that_is_no_longer_disabled_is_abandoned_before_anything_changes(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden")
    snapd.old_revisions.pop()  # snapd already dropped one since the Preview

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.NOTHING_CHANGED
    assert snapd.posts == []


def test_a_failing_revision_fails_the_step_but_not_the_removal(tmp_path, snapd):
    snapd.fail = lambda route, body: "cannot remove: disk on fire" if body.get("revision") == "41" else None

    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert result.code == Exit.OK  # the Removal is done; nothing is rolled back
    assert result.result["status"] == "done"
    assert "bitwarden" not in names(snapd)
    steps = {e["name"]: e for e in result.events if e["event"] == "step"}
    assert steps["remove"]["outcome"] == "done"
    failed = steps["old_snap_revisions"]
    assert failed["outcome"] == "failed"
    assert "other 41" in failed["reason"] and "disk on fire" in failed["reason"]
    assert [s["revision"] for s in snapd.old_revisions] == ["41"]  # revision 40 still went
    (entry,) = read_history(tmp_path / "var/lib/karmel/history.jsonl")  # the History says why, and what did go
    record = next(s for s in entry.steps if s.name == "old_snap_revisions")
    assert "disk on fire" in record.reason and record.cleaned == ("other 40",)


# -- History ---------------------------------------------------------------------------------

def test_the_removal_and_its_cleanup_step_are_recorded_in_history(tmp_path, snapd):
    run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    (entry,) = read_history(tmp_path / "var/lib/karmel/history.jsonl")
    assert entry.kind == "remove"
    assert entry.items == ("bitwarden",)
    assert entry.status == "done"
    assert [(s.name, s.outcome) for s in entry.steps] == [
        ("remove", "done"), ("old_snap_revisions", "done")]


# -- refusals: nothing may be POSTed --------------------------------------------------------

def refused(tmp_path, snapd, plan):
    result = run_snap_helper(tmp_path, snapd, plan)
    assert result.code == Exit.REFUSED
    assert snapd.posts == []
    return result


def test_a_snap_that_is_not_installed_is_refused(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden").to_dict()
    plan["items"] = ["ghost"]

    refused(tmp_path, snapd, plan)


def test_a_protected_snap_is_refused(tmp_path, snapd):
    snapd.add_snap("core22", type="base")

    result = refused(tmp_path, snapd, snap_plan(snapd, "core22"))

    assert "core22" in result.result["message"]


def test_a_snap_whose_content_other_snaps_use_is_refused(tmp_path, snapd):
    snapd.connect("other", "content", slot_snap="bitwarden")

    result = refused(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert "other" in result.result["message"]


def test_without_a_reachable_snapd_nothing_happens_and_the_real_snapd_is_not_tried(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden")

    result = run_helper(tmp_path, "remove", stdin=plan_json(plan))

    assert result.code == Exit.REFUSED
    assert snapd.posts == []


@pytest.mark.parametrize("revisions", [
    "42", [["other"]], [["other", "4 1"]], [["other", "41; rm -rf /"]], [["Other", "41"]],
    [["../other", "41"]], [["other", 41]], [["other", "41"], ["other", "41"]],
])
def test_malformed_old_revisions_are_refused(tmp_path, snapd, revisions):
    plan = snap_plan(snapd, "bitwarden").to_dict()
    plan["old_revisions"] = revisions

    refused(tmp_path, snapd, plan)


def test_a_snap_plan_cannot_ask_to_mark_packages_explicit(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden").to_dict()
    plan["mark_explicit"] = ["other"]

    refused(tmp_path, snapd, plan)


def test_a_changed_system_since_the_preview_changes_nothing(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden")
    next(s for s in snapd.snaps if s["name"] == "bitwarden")["installed-size"] = 500 << 20

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "changed"
    assert snapd.posts == []


def test_a_cancel_request_before_anything_changes_is_honoured(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden")
    stdin = plan_json(plan) + b'{"cancel": true}\n'

    result = run_helper(tmp_path, "remove", stdin=stdin,
                        env={"KARMEL_HELPER_TEST_SNAPD": str(snapd.socket)})

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "cancelled"
    assert snapd.posts == []


# -- failures report the state they leave ------------------------------------------------------

def test_a_change_snapd_rejects_is_a_failure_that_says_the_snap_is_still_there(tmp_path, snapd):
    snapd.fail = lambda route, body: 'cannot remove "bitwarden" due to low disk space'

    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert result.code == Exit.FAILED
    assert result.result["status"] == "failed"
    assert "low disk space" in result.result["message"]
    assert "bitwarden" in result.result["state"] and "still installed" in result.result["state"]
    (entry,) = read_history(tmp_path / "var/lib/karmel/history.jsonl")
    assert entry.status == "failed" and "low disk space" in entry.reason
    assert [(s.name, s.outcome) for s in entry.steps] == [("remove", "failed")]
    assert "bitwarden" in names(snapd)


def test_success_is_reported_only_once_the_snap_is_really_gone(tmp_path, snapd):
    snapd.ignores_removal = True  # snapd says Done, but the snap is still there

    result = run_snap_helper(tmp_path, snapd, snap_plan(snapd, "bitwarden"))

    assert result.code == Exit.FAILED
    assert result.result["status"] == "failed"
    assert "still installed" in result.result["state"]
    assert len(snapd.old_revisions) == 2  # the Cleanup Step did not run on a failed Removal


def test_another_change_in_progress_is_a_busy_lock_and_changes_nothing(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden")
    snapd.busy = True

    result = run_snap_helper(tmp_path, snapd, plan)

    assert result.code == Exit.LOCK_BUSY
    assert result.result["status"] == "lock_busy"
    assert "bitwarden" in names(snapd)


# -- the plan the window sends ----------------------------------------------------------------

def test_the_plan_for_a_snap_carries_only_the_ticked_old_revisions(snapd):
    plan = snap_plan(snapd, "bitwarden")

    assert (plan.source, plan.items, plan.mark_explicit) == ("snap", ("bitwarden",), ())
    assert sorted(plan.old_revisions) == [("other", "40"), ("other", "41")]
    assert snap_plan(snapd, "bitwarden", unticked={CleanupKind.OLD_SNAP_REVISIONS}).old_revisions == ()


# -- Leftover User Data on a snap Removal (#39 through the snap path) ------------------------

def test_ticked_leftover_user_data_is_trashed_after_snapd_removes_the_snap(tmp_path, snapd, user_home):
    (user_home / ".config/bitwarden").mkdir(parents=True)
    (user_home / ".config/bitwarden/data").write_text("x")
    plan = snap_plan(snapd, "bitwarden")
    plan = type(plan)(**{**plan.__dict__, "user_data": (str(user_home / ".config/bitwarden"),)})

    result = run_helper(tmp_path, "remove", stdin=plan_json(plan), env={
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket), "KARMEL_HELPER_TEST_HOME": str(user_home),
        "XDG_DATA_HOME": str(user_home / ".local/share"), "HOME": str(user_home)})

    assert result.code == Exit.OK and "bitwarden" not in names(snapd)
    assert result.result["trashed"] == [str(user_home / ".config/bitwarden")]
    assert not (user_home / ".config/bitwarden").exists()


def test_a_snap_plan_naming_the_snap_folder_is_refused(tmp_path, snapd, user_home):
    plan = snap_plan(snapd, "bitwarden")
    plan = type(plan)(**{**plan.__dict__, "user_data": (str(user_home / "snap/bitwarden"),)})

    result = run_helper(tmp_path, "remove", stdin=plan_json(plan), env={
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket), "KARMEL_HELPER_TEST_HOME": str(user_home)})

    assert result.code == Exit.REFUSED and posts(snapd) == []


def test_old_revisions_in_a_plan_whose_step_is_not_ticked_are_refused(tmp_path, snapd):
    plan = snap_plan(snapd, "bitwarden").to_dict()
    plan["steps"] = []

    refused(tmp_path, snapd, plan)
