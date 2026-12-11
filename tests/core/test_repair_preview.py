"""Seam 1: the Repair Preview refuses a fix that would remove a Protected Item."""

from karmel.backends.apt_repair import simulate_repair
from karmel.core.protected import MachineFacts
from karmel.core.repair import plan_repair
from tests.helper.test_helper_failures import break_dependencies, interrupt_dpkg


def preview(root):
    return plan_repair(simulate_repair(root), MachineFacts())


def test_a_repair_that_only_installs_is_allowed(apt_root):
    apt_root.add_available("ghost-lib", "2.0")
    root = apt_root.build()
    break_dependencies(root)

    p = preview(root)

    assert not p.refused
    assert p.simulation.installs == (("ghost-lib", "2.0"),)


def test_a_repair_that_would_remove_a_protected_item_is_refused(apt_root):
    apt_root.add_installed("systemish", priority="required", depends="ghost-lib")
    p = preview(apt_root.build())

    assert p.refused
    assert [h.item.name for h in p.protected_hits] == ["systemish"]


def test_the_fingerprint_follows_what_the_repair_would_do(apt_root):
    apt_root.add_installed("htop")
    root = apt_root.build()
    interrupt_dpkg(root)
    before = preview(root).fingerprint
    assert preview(root).fingerprint == before

    break_dependencies(root)

    assert preview(root).fingerprint != before
