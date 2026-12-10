"""Seam 2: failures are reported with the state the system was left in, never as success.

A broken or interrupted package system is found before anything changes; a removal
that fails part way says what is left, and an interrupted dpkg is named.
"""

import pytest

from karmel.helper.protocol import Exit
from tests.support.helper_run import plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("htop")
    return apt_root.build()


def state(root):
    """The packages' files; the History legitimately records a refusal, so it is left out."""
    return {p.name: p.read_bytes() for p in (root / "var/lib").rglob("*")
            if p.is_file() and p.name != "history.jsonl"}


def break_dependencies(root):
    """Install a package whose dependency is missing: apt calls the system broken."""
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text() + (
        "Package: needy\nStatus: install ok installed\nPriority: optional\nSection: misc\n"
        "Installed-Size: 10\nMaintainer: F <f@example.test>\nArchitecture: amd64\nVersion: 1.0\n"
        "Depends: ghost-lib\nDescription: its dependency is gone\n\n"))


def interrupt_dpkg(root, name="htop"):
    path = root / "var/lib/dpkg/status"
    marker = f"Package: {name}\nStatus: install ok installed"
    text = path.read_text()
    assert marker in text
    path.write_text(text.replace(marker, f"Package: {name}\nStatus: install ok half-configured"))


def test_broken_dependencies_are_found_before_anything_changes_and_described(root):
    plan = preview_plan(root, "app")
    break_dependencies(root)
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.REFUSED
    assert result.result["status"] == "broken"
    assert "needy" in result.result["state"]
    assert "Repair" in result.result["state"]
    assert "Nothing was changed" in result.result["message"]
    assert state(root) == before


def test_an_interrupted_dpkg_is_found_before_anything_changes_and_described(root):
    plan = preview_plan(root, "app")
    interrupt_dpkg(root)
    before = state(root)

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.REFUSED
    assert result.result["status"] == "broken"
    assert "htop" in result.result["state"]
    assert "interrupted" in result.result["state"].lower()
    assert "Repair" in result.result["state"]
    assert state(root) == before


def test_a_dpkg_interrupted_by_this_removal_is_named_in_the_state_it_left(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")),
                        env={"KARMEL_HELPER_TEST_DPKG": "dies-mid-package"})

    assert result.code == Exit.INTERRUPTED
    assert result.result["status"] == "interrupted"
    text = result.result["state"]
    assert "app" in text and "interrupted" in text.lower()
    assert "Repair" in text


def test_a_busy_lock_is_reported_before_the_package_state_is_judged(root):
    # Another program mid-install looks like an interrupted dpkg; the lock is the truth.
    plan = preview_plan(root, "app")
    interrupt_dpkg(root)
    (root / "LOCKED").write_text("")

    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert result.code == Exit.LOCK_BUSY
    assert result.result["status"] == "lock_busy"
