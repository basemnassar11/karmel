"""Seam 2: a Cleanup Step takes only what the Preview showed (spec #15 > Cleanup Steps).

Anything that became autoremovable, or turned up in the package cache, since the Preview is a
different Operation: it aborts as "changed", or it is left for later.
"""

import pytest

from karmel.backends.apt import AptBackend
from karmel.helper.apt_system import FixtureSystem
from karmel.helper.cleanup import run_steps
from karmel.helper.protocol import Exit
from karmel.core.protected import MachineFacts
from tests.helper.test_helper_removal import installed
from tests.support.helper_run import APT_STEPS, plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("old", auto=True)  # unused before the Preview
    apt_root.add_installed("htop")
    return apt_root


def test_a_package_that_became_unused_since_the_preview_aborts_the_operation_as_changed(root):
    built = root.build()
    plan = preview_plan(built, "app", steps=APT_STEPS)
    root.add_installed("newer", auto=True)  # autoremovable now, not in the Preview
    root.build()

    result = run_helper(built, "remove", stdin=plan_json(plan))

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert set(installed(built)) == {"app", "lib", "old", "htop", "newer"}


def test_a_file_that_reached_the_cache_since_the_preview_aborts_the_operation_as_changed(root):
    root.add_cached_deb("old_1.0_all.deb", 4096)
    built = root.build()
    plan = preview_plan(built, "app", steps=APT_STEPS)
    root.add_cached_deb("fresh_1.0_all.deb", 4096)
    root.build()

    result = run_helper(built, "remove", stdin=plan_json(plan))

    assert result.result["status"] == "changed"


def test_the_unused_packages_step_leaves_anything_the_preview_did_not_show(root):
    root.add_installed("newer", auto=True)
    built = root.build()
    system = FixtureSystem(built, "")

    (result,) = run_steps(["unused_packages"], system, AptBackend(built), MachineFacts(),
                          {"unused_packages": frozenset({"old"})}, lambda r: None, lambda d, t: None)

    assert result.outcome == "done" and result.cleaned == ("old",)
    assert set(installed(built)) == {"app", "lib", "htop", "newer"}
