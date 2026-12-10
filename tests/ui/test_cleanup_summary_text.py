"""The summary after a Removal with Cleanup Steps, and how History words the same steps."""

from datetime import datetime, timezone

from karmel.helper.protocol import StepResult
from karmel.history import HistoryEntry, HistoryStep, HistoryUser
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.history_text import describe_entry
from karmel.ui.operation_text import phase_text, result_text


def done(*steps, removed=("app", "lib"), space_freed=2048):
    return Outcome(OutcomeKind.DONE, removed=removed, space_freed=space_freed, steps=steps)


def test_the_summary_says_what_was_removed_what_each_step_cleaned_and_the_space_freed():
    text = result_text(done(
        StepResult("unused_packages", "done", 1024, cleaned=("old",)),
        StepResult("leftover_config", "done", 0),
        StepResult("package_cache", "done", 4096, cleaned=tuple(f"p{n}.deb" for n in range(9)))))

    assert text.title == "Removed"
    assert text.description.splitlines() == [
        "2 items were removed (app, lib). 2.0 kB was freed.",
        "Unused packages: old (1.0 kB freed)",
        "Leftover configuration: nothing to clean",
        "Package cache: 9 items (4.1 kB freed)",
    ]


def test_a_negative_measurement_is_shown_as_less_than_a_tenth_of_a_megabyte():
    text = result_text(done(StepResult("package_cache", "done", -4096, cleaned=("a.deb",))))

    assert "Package cache: a.deb (less than 0.1 MB freed)" in text.description.splitlines()


def test_a_skipped_step_says_so_with_the_reason_and_the_removal_is_still_done():
    text = result_text(done(StepResult(
        "unused_packages", "skipped", reason="It would remove something the computer needs: sudo.")))

    assert text.title == "Removed"
    assert "Unused packages: skipped. It would remove something the computer needs: sudo." in \
        text.description.splitlines()


def test_a_failed_step_says_so_with_its_reason_and_the_removal_is_still_done():
    text = result_text(done(StepResult("leftover_config", "failed", reason="dpkg: error processing")))

    assert text.title == "Removed"
    assert "Leftover configuration: failed. dpkg: error processing" in text.description.splitlines()


def test_the_cleaning_phase_has_its_own_words():
    assert phase_text("cleaning") == "Cleaning up…"


def test_history_names_cleanup_steps_and_gives_the_reason_of_a_skipped_or_failed_one():
    entry = HistoryEntry(
        id="x", kind="remove", time=datetime(2026, 12, 10, 21, 57, tzinfo=timezone.utc),
        user=HistoryUser(1000, "basem"), items=("app",), orphaned_dependencies=(),
        status="done", space_freed=2048, steps=(
            HistoryStep("remove", "done", 2048),
            HistoryStep("unused_packages", "skipped", 0, reason="It would remove sudo."),
            HistoryStep("leftover_config", "failed", 0, reason="dpkg broke"),
            HistoryStep("package_cache", "done", -4096)))

    assert describe_entry(entry).details == (
        "Remove: done, 2.0 kB freed",
        "Unused packages: skipped. It would remove sudo.",
        "Leftover configuration: failed. dpkg broke",
        "Package cache: done, less than 0.1 MB freed",
    )
