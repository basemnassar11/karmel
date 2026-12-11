"""Seam 2: an APT Reinstall through the helper's process boundary.

A real Removal (through the helper, on a fixture APT root) writes the History; the Reinstall then
reads it. The fixture's repository offers the same packages, so "the Source still offers it".
"""

import pytest

from karmel.backends.apt import AptBackend
from karmel.helper.protocol import Exit
from karmel.history import history_path, read_history
from tests.support.apt_root import UBUNTU_MAIN
from tests.support.helper_run import plan_json, preview_plan, run_helper
from tests.support.reinstall_run import last_removal, reinstall_plan, run_reinstall, steps_of


@pytest.fixture
def root(apt_root):
    """app 1.0 (needs lib, a dependency) and lib 1.0, both offered by the repository; app is removed."""
    apt_root.add_installed("lib", auto=True, repos=(UBUNTU_MAIN,))
    apt_root.add_installed("app", depends="lib", repos=(UBUNTU_MAIN,))
    apt_root.add_installed("htop", repos=(UBUNTU_MAIN,))
    root = apt_root.build()
    removed = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))
    assert removed.code == Exit.OK and removed.result["removed"] == ["app", "lib"]
    return root


def installed(root) -> dict[str, bool]:
    """Installed package name -> Explicitly Installed, as a fresh read of the fixture sees it."""
    return {i.name: i.explicitly_installed for i in AptBackend(root).list_items()}


def plan(root, **kw):
    return reinstall_plan(last_removal(root, "app"), AptBackend(root), **kw)


def test_a_removal_is_recorded_with_where_it_came_from(root):
    entry = last_removal(root, "app")

    assert entry.source == "apt" and entry.details["version"] == "1.0"


def test_a_reinstall_puts_the_item_back_and_its_dependencies_come_back_automatic(root):
    result = run_reinstall(root, plan(root))

    assert result.code == Exit.OK
    assert result.result["status"] == "done" and result.result["installed"] == ["app", "lib"]
    assert installed(root) == {"app": True, "lib": False, "htop": True}  # lib is automatic, app is the user's


def test_a_reinstall_is_recorded_in_the_history(root):
    run_reinstall(root, plan(root))

    entry = [e for e in read_history(history_path(root)) if e.kind == "reinstall"][-1]
    assert (entry.status, entry.items, entry.source) == ("done", ("app",), "apt")
    assert steps_of(root) == [("install", "done"), ("mark_automatic", "done")]
    assert entry.details["reinstall_of"] == last_removal(root, "app").id


def test_it_reports_phases_and_progress(root):
    result = run_reinstall(root, plan(root))

    phases = [(e["phase"], e["cancellable"]) for e in result.events if e["event"] == "phase"]
    assert phases == [("preparing", True), ("downloading", True), ("changing", False), ("verifying", False)]
    assert any(e["event"] == "progress" and e["done"] == e["total"] for e in result.events)


def test_an_item_that_is_installed_again_is_refused(root):
    reinstall = plan(root)
    run_reinstall(root, reinstall)

    result = run_reinstall(root, reinstall)

    assert result.code == Exit.REFUSED
    assert "installed again already" in result.result["message"]


def test_an_item_the_repository_dropped_is_refused_and_nothing_changes(root):
    reinstall = plan(root)
    for lists in (root / "var/lib/apt/lists").glob("*Packages"):
        lists.write_text("")
    before = installed(root)

    result = run_reinstall(root, reinstall)

    assert result.code == Exit.REFUSED and "no longer offered" in result.result["message"]
    assert installed(root) == before


def test_a_new_version_since_the_preview_aborts_with_nothing_changed(root):
    reinstall = plan(root)
    for lists in (root / "var/lib/apt/lists").glob("*Packages"):
        # a different size, so apt's own cache of the lists cannot look current
        lists.write_text(lists.read_text().replace("Version: 1.0", "Version: 1.10"))
    before = installed(root)

    result = run_reinstall(root, reinstall)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert installed(root) == before


def test_the_history_record_must_exist_and_name_this_item(root):
    good = plan(root).to_dict()

    for tampered in ({**good, "history": "f" * 32}, {**good, "items": ["htop"]}, {**good, "source": "snap"}):
        result = run_reinstall(root, tampered)

        assert result.code == Exit.REFUSED, tampered


def test_only_a_finished_removal_can_be_reinstalled(root):
    reinstall = plan(root).to_dict()
    other = run_reinstall(root, reinstall)  # a Reinstall is itself in the History...
    reinstall_id = [e for e in read_history(history_path(root)) if e.kind == "reinstall"][-1].id

    result = run_reinstall(root, {**reinstall, "history": reinstall_id})  # ...but is not a removal

    assert other.code == Exit.OK and result.code == Exit.REFUSED


def test_a_busy_package_lock_changes_nothing(root):
    reinstall = plan(root)
    (root / "LOCKED").write_text("")

    result = run_reinstall(root, reinstall)

    assert result.code == Exit.LOCK_BUSY and "app" not in installed(root)


def test_a_download_that_fails_leaves_nothing_installed(root):
    result = run_reinstall(root, plan(root), env={"KARMEL_HELPER_TEST_DPKG": "download-fails"})

    assert result.code == Exit.FAILED and "download" in result.result["message"]
    assert "app" not in installed(root) and "lib" not in installed(root)


def test_an_installation_that_did_not_take_effect_is_reported_failed(root):
    result = run_reinstall(root, plan(root), env={"KARMEL_HELPER_TEST_DPKG": "does-nothing"})

    assert result.code == Exit.FAILED and result.result["status"] == "failed"
    assert "app" in result.result["message"] and "Nothing was installed" in result.result["state"]
    assert [e for e in read_history(history_path(root)) if e.kind == "reinstall"][-1].status == "failed"


def test_a_cancel_before_the_download_is_honoured(root):
    result = run_reinstall(
        root, plan(root), on_event=lambda send, e: send(b'{"cancel": true}\n') if e.get("phase") == "preparing" else None)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "cancelled"
    assert "app" not in installed(root)


@pytest.mark.parametrize("extra", [{"history": "nope"}, {"history": None}, {"restore_snapshot": True},
                                   {"restore_snapshot": "yes"}, {"steps": ["unused_packages"]},
                                   {"mark_explicit": ["lib"]}, {"user_data": ["/home/x/.config/app"]}])
def test_a_plan_with_anything_else_is_refused_before_anything_is_read(root, extra):
    result = run_reinstall(root, {**plan(root).to_dict(), **extra})

    assert result.code == Exit.REFUSED


def test_a_removal_plan_cannot_smuggle_in_a_history_record(root):
    removal = preview_plan(root, "htop").to_dict()

    result = run_helper(root, "remove", stdin=plan_json({**removal, "history": "a" * 32}))

    assert result.code == Exit.REFUSED and installed(root)["htop"]


def test_a_plan_for_another_action_than_the_one_approved_is_refused(root):
    result = run_helper(root, "remove", stdin=plan_json(plan(root)))

    assert result.code == Exit.REFUSED
