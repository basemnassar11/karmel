"""Seam 2: the Repair Operation through the helper, as an unprivileged subprocess on a fixture root."""

import pytest

from karmel.backends.apt_health import describe_problem
from karmel.helper.protocol import Exit
from karmel.history import read_history
from tests.helper.test_helper_failures import break_dependencies, interrupt_dpkg, state
from tests.support.helper_run import plan_json, repair_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("htop")
    return apt_root.build()


def installed(root, name):
    text = (root / "var/lib/dpkg/status").read_text()
    return f"Package: {name}\nStatus: install ok installed" in text


def history(root):
    return read_history(root / "var/lib/karmel/history.jsonl")


def test_an_interrupted_dpkg_is_finished(root):
    interrupt_dpkg(root)

    result = run_helper(root, "repair", stdin=plan_json(repair_plan(root)))

    assert result.code == Exit.OK, result.events
    assert result.result["status"] == "done"
    assert describe_problem(root) == ""
    assert installed(root, "htop")


def test_a_missing_dependency_the_archive_has_is_installed(apt_root):
    apt_root.add_available("ghost-lib", "2.0")
    root = apt_root.build()
    break_dependencies(root)

    result = run_helper(root, "repair", stdin=plan_json(repair_plan(root)))

    assert result.code == Exit.OK, result.events
    assert installed(root, "ghost-lib") and installed(root, "needy")
    assert describe_problem(root) == ""


def test_a_missing_dependency_the_archive_lacks_removes_the_package_that_needs_it(root):
    break_dependencies(root)

    result = run_helper(root, "repair", stdin=plan_json(repair_plan(root)))

    assert result.code == Exit.OK, result.events
    assert not installed(root, "needy")
    assert installed(root, "app")
    assert describe_problem(root) == ""


def test_the_repair_is_recorded_in_the_history_with_its_steps(root):
    interrupt_dpkg(root)
    break_dependencies(root)

    run_helper(root, "repair", stdin=plan_json(repair_plan(root)))

    (entry,) = history(root)
    assert entry.kind == "repair"
    assert entry.status == "done"
    assert [s.name for s in entry.steps] == ["configure", "fix-broken"]
    assert {s.outcome for s in entry.steps} == {"done"}


def test_a_repair_that_would_remove_a_protected_item_is_refused_and_changes_nothing(apt_root):
    apt_root.add_installed("systemish", priority="required", depends="ghost-lib")
    root = apt_root.build()
    plan = repair_plan_unchecked(root)
    before = state(root)

    result = run_helper(root, "repair", stdin=plan_json(plan))

    assert result.code == Exit.REFUSED
    assert "systemish" in result.result["message"]
    assert state(root) == before


def test_a_system_that_changed_since_the_preview_is_not_repaired(root):
    interrupt_dpkg(root)
    plan = repair_plan(root)
    break_dependencies(root)  # the Preview did not see this
    before = state(root)

    result = run_helper(root, "repair", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "changed"
    assert state(root) == before


def test_a_system_that_no_longer_needs_repair_is_not_touched(root):
    interrupt_dpkg(root)
    plan = repair_plan(root)
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text().replace("half-configured", "installed"))
    before = state(root)

    result = run_helper(root, "repair", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED
    assert state(root) == before


def test_a_busy_lock_changes_nothing(root):
    interrupt_dpkg(root)
    plan = repair_plan(root)
    (root / "LOCKED").write_text("")
    before = state(root)

    result = run_helper(root, "repair", stdin=plan_json(plan))

    assert result.code == Exit.LOCK_BUSY
    assert state(root) == before


def test_a_dpkg_that_fails_leaves_a_failed_record_and_the_state_described(root):
    interrupt_dpkg(root)

    result = run_helper(root, "repair", stdin=plan_json(repair_plan(root)),
                        env={"KARMEL_HELPER_TEST_DPKG": "configure-fails"})

    assert result.code == Exit.FAILED
    assert result.result["status"] == "failed"
    assert "htop" in result.result["state"] and "Repair" in result.result["state"]
    (entry,) = history(root)
    assert entry.status == "failed" and "htop" in entry.reason
    assert [(s.name, s.outcome) for s in entry.steps][0] == ("configure", "failed")


@pytest.mark.parametrize("change", [{"items": ["app"]}, {"mark_explicit": ["app"]}, {"mode": "remove_completely"}])
def test_a_repair_plan_that_names_items_is_refused(root, change):
    interrupt_dpkg(root)
    plan = {**repair_plan(root).to_dict(), **change}

    result = run_helper(root, "repair", stdin=plan_json(plan))

    assert result.code == Exit.REFUSED


def test_a_repair_plan_cannot_be_sent_as_a_removal(root):
    interrupt_dpkg(root)

    result = run_helper(root, "remove", stdin=plan_json(repair_plan(root)))

    assert result.code == Exit.REFUSED


def repair_plan_unchecked(root):
    """A hand-made plan for a Repair the Preview would refuse: the helper must refuse it too."""
    from karmel.backends.apt_repair import simulate_repair
    from karmel.core.repair import RepairPreview
    from karmel.helper.protocol import plan_from_repair
    return plan_from_repair(RepairPreview(simulate_repair(root)))
