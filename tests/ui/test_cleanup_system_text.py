"""The words of "Clean up system": the confirm button, the steps sent, and the summary."""

from karmel.backends.apt import AptBackend
from karmel.core.model import CleanupKind
from karmel.core.protected import MachineFacts
from karmel.core.system_cleanup import plan_cleanup
from karmel.helper.protocol import StepResult
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.cleanup_text import cleanup_confirm_text, cleanup_result_text, cleanup_space_text, ticked_steps


def preview(apt_root, fs=None):
    scan = {"system_root": fs.root, "home": fs.home} if fs else {}
    return plan_cleanup(AptBackend(apt_root.build()), None, None, machine=MachineFacts(), **scan)


def test_the_button_is_off_when_nothing_is_left_to_clean(apt_root):
    p = preview(apt_root)

    confirm = cleanup_confirm_text(p, {})

    assert not confirm.sensitive and confirm.reason == "There is nothing to clean up."


def test_the_button_asks_for_approval_and_goes_off_when_every_step_is_unticked(apt_root):
    apt_root.add_installed("lib-old", auto=True)
    p = preview(apt_root)

    assert cleanup_confirm_text(p, {}).sensitive
    assert cleanup_confirm_text(p, {}).reason == "An administrator will be asked to approve this"
    assert not cleanup_confirm_text(p, {CleanupKind.UNUSED_PACKAGES: False}).sensitive


def test_only_ticked_steps_with_something_in_them_are_sent_and_the_left_behind_step_always(apt_root, fs):
    apt_root.add_installed("lib-old", auto=True)
    apt_root.add_cached_deb("a.deb", 100)
    p = preview(apt_root, fs)

    assert ticked_steps(p, {}) == [CleanupKind.UNUSED_PACKAGES, CleanupKind.PACKAGE_CACHE, CleanupKind.LEFT_BEHIND]
    assert ticked_steps(p, {CleanupKind.PACKAGE_CACHE: False, CleanupKind.LEFT_BEHIND: False}) == [
        CleanupKind.UNUSED_PACKAGES]


def test_a_step_skipped_for_a_protected_item_is_still_sent_so_the_summary_can_say_so(apt_root):
    apt_root.add_installed("sudo", auto=True)

    assert ticked_steps(preview(apt_root), {}) == [CleanupKind.UNUSED_PACKAGES]


def test_the_space_estimate_counts_only_the_ticked_steps(apt_root):
    apt_root.add_installed("lib-old", auto=True, installed_size_kb=10)
    apt_root.add_cached_deb("a.deb", 1000)
    p = preview(apt_root)

    assert cleanup_space_text(p, {}).replace("\xa0", " ") == "About 11.2 kB will be freed"
    assert cleanup_space_text(p, {CleanupKind.UNUSED_PACKAGES: False}).replace("\xa0", " ") == "About 1.0 kB will be freed"


def test_the_summary_is_the_removals_one_with_nothing_removed():
    text = cleanup_result_text(Outcome(OutcomeKind.DONE, space_freed=5120, steps=(
        StepResult("unused_packages", "done", 1024, cleaned=("old",)),
        StepResult("old_snap_revisions", "done", 4096, cleaned=("gimp 7",)),
        StepResult("unused_runtimes", "failed", reason="boom"),
        StepResult("left_behind", "skipped", reason="nothing"))))

    assert text.title == "Cleaned up"
    assert text.description.replace("\xa0", " ").splitlines() == [
        "5.1 kB was freed.",
        "Unused packages: old (1.0 kB freed)",
        "Old versions of other snaps: gimp 7 (4.1 kB freed)",
        "Unused runtimes: failed. boom",
        "Left-behind entries: skipped. nothing",
    ]


def test_a_changed_system_offers_a_fresh_preview_and_a_dismissed_dialog_says_nothing_changed():
    assert cleanup_result_text(Outcome(OutcomeKind.CHANGED)).replan
    dismissed = cleanup_result_text(Outcome(OutcomeKind.DISMISSED, "The password dialog was dismissed."))
    assert dismissed.title == "Nothing changed"
