import pytest

from karmel.helper.protocol import StepResult
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_text import CANCEL_BLOCKED_REASON, cancel_state, phase_text, result_text


@pytest.mark.parametrize("kind", [OutcomeKind.DISMISSED, OutcomeKind.NOT_AUTHORIZED, OutcomeKind.UNAVAILABLE])
def test_no_approval_says_plainly_that_nothing_changed(kind):
    text = result_text(Outcome(kind, "The password dialog was dismissed, so nothing changed."))

    assert text.title == "Nothing changed"
    assert "nothing changed" in text.description.lower()
    assert not text.replan


def test_success_names_what_went_and_the_space_measured():
    text = result_text(Outcome(OutcomeKind.DONE, space_freed=2048, removed=("app", "lib")))

    assert text.title == "Removed"
    assert text.description == "2 items were removed (app, lib). 2.0\u00a0kB was freed."


def test_a_single_item_is_not_pluralised():
    text = result_text(Outcome(OutcomeKind.DONE, space_freed=0, removed=("app",)))

    assert text.description == "1 item was removed (app). No space was freed."


def test_a_changed_system_asks_for_a_fresh_preview():
    text = result_text(Outcome(OutcomeKind.CHANGED, "x"))

    assert text.replan
    assert "nothing was removed" in text.description.lower()


def test_a_busy_lock_offers_to_try_again():
    text = result_text(Outcome(OutcomeKind.LOCK_BUSY, "Another program is installing or removing software."))

    assert text.retry
    assert "Another program" in text.description


def test_a_broken_package_system_says_nothing_changed_and_describes_its_state():
    text = result_text(Outcome(
        OutcomeKind.BROKEN, "The package system is not in a state to change safely. Nothing was changed.",
        state="A package change was interrupted part way through: htop. Run Repair to fix this."))

    assert text.title == "The package system needs repair"
    assert not text.retry and not text.replan
    assert "Nothing was changed" in text.description
    assert "interrupted part way through: htop" in text.description
    assert "Run Repair" in text.description


def test_a_refusal_shows_the_helpers_reason_and_that_nothing_changed():
    text = result_text(Outcome(OutcomeKind.REFUSED, "ghost is not installed."))

    assert "ghost is not installed." in text.description
    assert "nothing changed" in text.description.lower()


def test_a_cancelled_operation_says_nothing_changed():
    assert "nothing was changed" in result_text(Outcome(OutcomeKind.CANCELLED)).description.lower()


@pytest.mark.parametrize("kind", [OutcomeKind.FAILED, OutcomeKind.INTERRUPTED])
def test_a_failure_reports_the_state_the_system_was_left_in(kind):
    text = result_text(Outcome(kind, "It broke.", state="Partly removed. Still installed: lib."))

    assert "It broke." in text.description
    assert "Partly removed. Still installed: lib." in text.description


def test_cancel_is_available_only_before_the_system_changes():
    assert cancel_state(cancellable=True) == (True, "")
    assert cancel_state(cancellable=False) == (False, CANCEL_BLOCKED_REASON)
    assert CANCEL_BLOCKED_REASON == "Stopping now could leave software half-removed"


def test_each_phase_has_a_plain_description():
    assert phase_text("preparing")
    assert phase_text("changing")
    assert phase_text("verifying")
    assert phase_text("something-new") == phase_text("preparing")


def test_trashed_user_data_is_summarised_as_moved_to_trash():
    text = result_text(Outcome(OutcomeKind.DONE, removed=("app",), trashed=("/home/u/.config/app",)))

    assert text.description.endswith("Leftover User Data: moved to Trash; empty Trash to free it.")


def test_a_folder_that_could_not_be_trashed_is_named():
    text = result_text(Outcome(OutcomeKind.DONE, removed=("app",), trash_failed=("/home/u/.cache/app",)))

    assert "Could not move to Trash: /home/u/.cache/app." in text.description
    assert "moved to Trash" not in text.description.replace("Could not move to Trash", "")


def test_files_moved_to_the_trash_are_summarised_apart_from_leftover_data():
    text = result_text(Outcome(OutcomeKind.DONE, removed=("Krita",), files_trashed=("/home/u/Krita.AppImage",)))

    assert text.description == ("1 item was removed (Krita). No space was freed.\n"
                                "Files and launchers: moved to Trash; empty Trash to free it.")


def test_a_launcher_that_could_not_be_removed_is_named_and_the_removal_still_reads_as_done():
    text = result_text(Outcome(OutcomeKind.DONE, removed=("acme",),
                               files_failed=("/home/u/.config/autostart/acme.desktop",)))

    assert text.title == "Removed"
    assert "Could not remove: /home/u/.config/autostart/acme.desktop." in text.description


def test_a_removal_the_user_stopped_between_steps_says_after_which_step():
    text = result_text(Outcome(OutcomeKind.DONE, removed=("app",), stopped_after=2))

    assert "Stopped by you after step 2. The steps after it did not run." in text.description


def test_every_step_the_helper_can_name_has_a_friendly_label_in_summaries_and_History():
    from karmel.helper.protocol import STEPS
    from karmel.ui.history_text import describe_entry
    from karmel.ui.operation_text import STEP_NAMES, step_name

    wire = {n for names in STEPS.values() for n in names} | {
        "keep", "remove", "configure", "fix-broken", "user_data", "install", "mark_automatic",
        "restore_snapshot", "refresh_caches"}

    assert wire <= set(STEP_NAMES)
    assert all("_" not in step_name(n) and step_name(n)[0].isupper() for n in wire)
    assert step_name("something_new") == "Something new"  # even a name this window has not heard of
