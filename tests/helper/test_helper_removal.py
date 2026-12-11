"""Seam 2: what the helper does with a plan it accepts, through its process boundary.

The helper runs unprivileged in test mode: its simulation is apt's real resolver on a
fixture root, and its "dpkg" rewrites the fixture's status files.
"""

import pytest

from karmel.backends.apt import AptBackend
from karmel.core.model import RemovalMode
from karmel.helper.protocol import Exit
from tests.support.helper_run import plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib, libkeep")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("libkeep", auto=True)
    apt_root.add_installed("old", auto=True)  # unused before this Operation
    apt_root.add_installed("htop")
    return apt_root.build()


def installed(root) -> dict[str, bool]:
    """Installed package name -> Explicitly Installed, as a fresh read of the fixture sees it."""
    return {i.name: i.explicitly_installed for i in AptBackend(root).list_items()}


def test_a_confirmed_removal_removes_the_item_and_its_orphans_and_reports_success(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    assert result.code == Exit.OK
    assert result.result["status"] == "done"
    assert result.result["removed"] == ["app", "lib", "libkeep"]
    assert installed(root) == {"old": False, "htop": True}


def test_it_reports_phases_and_progress_as_json_lines(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    phases = [(e["phase"], e["cancellable"]) for e in result.events if e["event"] == "phase"]
    assert phases == [("preparing", True), ("changing", False), ("verifying", False)]
    assert any(e["event"] == "progress" and e["done"] == e["total"] for e in result.events)
    assert result.events[-1]["event"] == "result"


def test_unticked_dependencies_are_marked_explicitly_installed_and_survive(root):
    plan = preview_plan(root, "app", keep={"libkeep"})

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.OK
    assert result.result["marked_explicit"] == ["libkeep"]
    assert installed(root) == {"libkeep": True, "old": False, "htop": True}  # kept for good


def test_remove_keeps_system_configuration_and_remove_completely_does_not(root):
    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))
    status = (root / "var/lib/dpkg/status").read_text()
    assert "Package: app\nStatus: deinstall ok config-files" in status

    run_helper(root, "remove", stdin=plan_json(preview_plan(root, "htop", RemovalMode.REMOVE_COMPLETELY)))
    assert "Package: htop" not in (root / "var/lib/dpkg/status").read_text()


# -- the system changed between Preview and execution --------------------------------

def state(root):
    """The package system's files; the History (var/lib/karmel) is the helper's own log, not state."""
    return {p.name: p.read_bytes() for p in (root / "var/lib").rglob("*")
            if p.is_file() and "karmel" not in p.parts}


def test_a_new_dependent_since_the_preview_aborts_with_nothing_changed(root, apt_root):
    plan = preview_plan(root, "app")
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text() + (
        "Package: newcomer\nStatus: install ok installed\nPriority: optional\nSection: misc\n"
        "Installed-Size: 10\nMaintainer: F <f@example.test>\nArchitecture: amd64\nVersion: 1.0\n"
        "Depends: app\nDescription: arrived after the Preview\n\n"))
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "changed"
    assert state(root) == before


def test_a_new_version_since_the_preview_aborts_with_nothing_changed(root):
    plan = preview_plan(root, "app")
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text().replace("Version: 1.0", "Version: 1.1", 1))  # the first stanza is app
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED
    assert state(root) == before


def test_a_dependency_that_stopped_being_an_orphan_aborts_even_when_unticked(root):
    plan = preview_plan(root, "app", keep={"libkeep"})
    extended = root / "var/lib/apt/extended_states"
    extended.write_text(extended.read_text().replace("Package: libkeep\nArchitecture: amd64\nAuto-Installed: 1\n\n", ""))
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED
    assert state(root) == before


# -- cancel ----------------------------------------------------------------------------

def test_a_cancel_request_before_anything_changes_is_honoured(root):
    before = state(root)
    stdin = plan_json(preview_plan(root, "app")) + b'{"cancel": true}\n'

    result = run_helper(root, "remove", stdin=stdin)

    assert result.code == Exit.NOTHING_CHANGED
    assert result.result["status"] == "cancelled"
    assert state(root) == before


def test_unrelated_lines_on_stdin_are_not_cancel_requests(root):
    stdin = plan_json(preview_plan(root, "app")) + b'{"cancel": false}\nnonsense\n{"cancel": 1}\n'

    assert run_helper(root, "remove", stdin=stdin).code == Exit.OK


def test_a_cancel_request_while_the_system_is_changing_is_refused_until_it_finishes(root):
    def cancel_when_changing(send, event):
        if event == {"event": "phase", "phase": "changing", "cancellable": False}:
            send(b'{"cancel": true}\n')

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        on_event=cancel_when_changing)

    assert result.code == Exit.OK
    assert result.result["status"] == "done"
    assert "app" not in installed(root)


# -- failures --------------------------------------------------------------------------

def test_a_busy_package_lock_changes_nothing_and_has_its_own_exit_code(root):
    (root / "LOCKED").write_text("")
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    assert result.code == Exit.LOCK_BUSY
    assert result.result["status"] == "lock_busy"
    assert state(root) == before


def test_success_is_not_reported_unless_the_packages_are_gone(root):
    # The fixture "dpkg" silently does nothing, as a removal that did not take effect would.
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "does-nothing"})

    assert result.code == Exit.FAILED
    assert result.result["status"] == "failed"
    assert result.result["state"] == "Nothing was removed."
    assert installed(root)["app"] is True


def test_a_removal_that_stops_part_way_reports_the_state_it_left(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "stops-part-way"})

    assert result.code == Exit.INTERRUPTED
    assert result.result["status"] == "interrupted"
    assert result.result["state"] == "Partly removed. Still installed: lib, libkeep."
    assert "app" not in installed(root)


def test_a_desktop_metapackages_shared_dependencies_stay_and_become_explicitly_installed(apt_root):
    apt_root.add_installed("ubuntu-desktop", depends="calc-app, shared-lib")
    apt_root.add_installed("calc-app", auto=True, depends="shared-lib")
    apt_root.add_installed("shared-lib", auto=True)
    apt_root.add_installed("other-app", depends="shared-lib")
    root = apt_root.build()

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "ubuntu-desktop")))

    assert result.code == Exit.OK and result.result["marked_explicit"] == ["calc-app", "shared-lib"]
    assert installed(root) == {"calc-app": True, "shared-lib": True, "other-app": True}
