"""The words of the Repair Preview and of how a Repair ended."""

import pytest

from karmel.backends.apt_repair import simulate_repair
from karmel.core.protected import MachineFacts
from karmel.core.repair import plan_repair
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_text import result_text
from karmel.ui.repair_text import repair_confirm_text, repair_result_text, repair_sections
from tests.helper.test_helper_failures import break_dependencies, interrupt_dpkg


def preview(root):
    return plan_repair(simulate_repair(root), MachineFacts())


def test_the_preview_lists_what_it_finishes_installs_and_removes(apt_root):
    apt_root.add_installed("htop")
    apt_root.add_available("ghost-lib", "2.0")
    root = apt_root.build()
    interrupt_dpkg(root)
    break_dependencies(root)

    sections = dict(repair_sections(preview(root)))

    assert sections["Finish interrupted changes"] == ["htop"]
    assert sections["Fixing dependencies will install"] == ["ghost-lib 2.0"]
    assert "Fixing dependencies will remove" not in sections


def test_a_fix_that_removes_a_package_says_which_and_which_version(apt_root):
    root = apt_root.build()
    break_dependencies(root)

    sections = dict(repair_sections(preview(root)))

    assert sections["Fixing dependencies will remove"] == ["needy 1.0"]


def test_a_protected_item_in_the_way_is_named_and_the_button_stays_off(apt_root):
    apt_root.add_installed("systemish", priority="required", depends="ghost-lib")
    p = preview(apt_root.build())

    assert dict(repair_sections(p))["Karmel will not repair this"][0].startswith("systemish")
    confirm = repair_confirm_text(p)
    assert not confirm.sensitive and "will not" in confirm.reason


def test_an_allowed_repair_asks_an_administrator_to_approve(apt_root):
    apt_root.add_installed("htop")
    root = apt_root.build()
    interrupt_dpkg(root)

    confirm = repair_confirm_text(preview(root))

    assert confirm.label == "Run Repair" and confirm.sensitive
    assert "administrator" in confirm.reason


def test_a_finished_repair_says_so_and_what_it_removed():
    text = repair_result_text(Outcome(OutcomeKind.DONE, "Repaired.", removed=("needy",)))

    assert text.title == "Repaired"
    assert "needy" in text.description


def test_a_repair_that_did_not_finish_says_where_the_system_stands():
    text = repair_result_text(Outcome(
        OutcomeKind.FAILED, "The repair did not finish: boom.",
        state="A package change was interrupted part way through: htop. Run Repair to fix this."))

    assert text.title == "The repair did not finish"
    assert "boom" in text.description and "htop" in text.description


def test_a_changed_system_asks_for_a_fresh_preview():
    assert repair_result_text(Outcome(OutcomeKind.CHANGED, "x")).replan


@pytest.mark.parametrize("kind", [OutcomeKind.BROKEN, OutcomeKind.INTERRUPTED])
def test_a_removal_that_met_a_broken_system_offers_repair(kind):
    assert result_text(Outcome(kind, "m", state="s")).repair


def test_other_removal_results_do_not_offer_repair():
    assert not result_text(Outcome(OutcomeKind.LOCK_BUSY, "m")).repair
