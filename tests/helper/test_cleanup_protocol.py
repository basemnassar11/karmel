"""The "cleanup" plan on the wire: made from a confirmed Preview, and accepted only in exactly that shape."""

import json

import pytest

from karmel.backends.apt import AptBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind
from karmel.core.protected import MachineFacts
from karmel.core.system_cleanup import plan_cleanup
from karmel.helper.protocol import PlanRejected, parse_plan, plan_from_cleanup


@pytest.fixture
def preview(apt_root, snapd, fs):
    apt_root.add_installed("lib-old", auto=True)
    snapd.add_snap("gimp")
    snapd.add_old_revision("gimp", "7")
    fs.launcher("~/.config/autostart/mine.desktop", exec_="/gone/prog")
    return plan_cleanup(AptBackend(apt_root.build()), SnapBackend(snapd.start().socket), None,
                        machine=MachineFacts(), system_root=fs.root, home=fs.home)


def parse(plan):
    return parse_plan(plan.to_line(), "cleanup")


def test_a_confirmed_preview_round_trips_with_its_ticked_steps_revisions_and_entries(preview):
    plan = plan_from_cleanup(preview)

    assert (plan.action, plan.source, plan.items) == ("cleanup", "system", ())
    assert plan.steps == ("unused_packages", "leftover_config", "package_cache",
                          "old_snap_revisions", "left_behind")
    assert plan.old_revisions == (("gimp", "7"),)
    assert [k for k, _, _ in plan.left_behind] == ["AUTOSTART"]
    assert plan.fingerprint == preview.fingerprint
    assert parse(plan) == plan


def test_an_unticked_step_sends_neither_the_step_nor_its_entries(preview):
    plan = plan_from_cleanup(preview, [CleanupKind.UNUSED_PACKAGES])

    assert plan.steps == ("unused_packages",)
    assert plan.old_revisions == () and plan.left_behind == ()
    assert parse(plan) == plan


def test_the_wrong_polkit_action_is_refused(preview):
    with pytest.raises(PlanRejected, match="action"):
        parse_plan(plan_from_cleanup(preview).to_line(), "remove")


@pytest.mark.parametrize("change", [
    {"source": "apt"},
    {"mode": "remove_completely"},
    {"items": ["sudo"]},
    {"mark_explicit": ["sudo"]},
    {"steps": ["unused_packages", "unused_packages"]},
    {"steps": ["rm -rf /"]},
    {"old_revisions": [["gimp", "7"]], "steps": ["unused_packages"]},  # revisions without the step
    {"old_revisions": [["gimp", "7; reboot"]]},
    {"user_data": ["/home/a/.config/x"]},
    {"cleanup_files": ["/home/a/x.desktop"]},
    {"per_user": True},
    {"fingerprint": "nope"},
])
def test_anything_but_a_cleanup_plan_is_rejected(preview, change):
    data = {**plan_from_cleanup(preview).to_dict(), **change}

    with pytest.raises(PlanRejected):
        parse_plan(json.dumps(data).encode(), "cleanup")
