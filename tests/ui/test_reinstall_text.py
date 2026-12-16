"""The words of the Reinstall Preview, of how a Reinstall ended, and of the History's Reinstall hints."""

from datetime import datetime, timezone

from karmel.core.reinstall import Offer, plan_reinstall
from karmel.history import HistoryEntry, HistoryStep, HistoryUser
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.history_text import describe_entry
from karmel.ui.reinstall_text import reinstall_confirm_text, reinstall_result_text, reinstall_sections


def entry(source="apt", item="app", **kw):
    base = dict(id="a" * 32, kind="remove", time=datetime(2026, 12, 1, tzinfo=timezone.utc),
                user=HistoryUser(1000, "me"), items=(item,), orphaned_dependencies=(), steps=(),
                status="done", source=source, details={"version": "1.0", "build": "1.0"})
    return HistoryEntry(**{**base, **kw})


class Offers:
    def __init__(self, **offer):
        self._offer = Offer(**{"offered": True, "version": "1.0", "build": "1.0", **offer})

    def offer(self, item, details):
        return self._offer


def test_the_preview_lists_what_is_installed_its_dependencies_and_a_version_difference():
    preview = plan_reinstall(entry(), Offers(version="2.0", build="2.0", dependencies=("lib",)))

    sections = dict(reinstall_sections(preview))

    assert sections["Will be installed"] == ["app 2.0 from the same repositories"]
    assert sections["Installed along with it, and marked as installed automatically"] == ["lib"]
    assert any("2.0" in line and "1.0" in line for line in sections["Please note"])
    assert reinstall_confirm_text(preview).sensitive


def test_a_snap_names_its_channel_and_a_flatpak_its_remote():
    snap = plan_reinstall(entry("snap", "hello"), Offers(where="latest/stable"))
    flatpak = plan_reinstall(entry("flatpak", "app/org.example.Notes/x86_64/stable"), Offers(where="flathub"))

    assert dict(reinstall_sections(snap))["Will be installed"] == ["hello 1.0 from latest/stable"]
    assert dict(reinstall_sections(flatpak))["Will be installed"] == ["org.example.Notes 1.0 from flathub"]


def test_a_flatpak_reinstall_preview_uses_the_recorded_appstream_name():
    preview = plan_reinstall(
        entry("flatpak", "app/org.gnome.Calculator/x86_64/stable",
              details={"version": "1.0", "build": "1.0", "name": "Calculator"}),
        Offers(where="flathub"))

    assert dict(reinstall_sections(preview))["Will be installed"] == ["Calculator 1.0 from flathub"]
    assert reinstall_confirm_text(preview).label == "Reinstall Calculator"


def test_a_refused_reinstall_gives_the_reason_and_cannot_be_confirmed():
    preview = plan_reinstall(entry("manual", "/opt/thing"), None)

    sections = dict(reinstall_sections(preview))
    confirm = reinstall_confirm_text(preview)

    assert "can't be reinstalled" in sections["Karmel will not reinstall this"][0]
    assert "Will be installed" not in sections and not confirm.sensitive


def test_trashed_data_is_noted_in_the_preview():
    trashed = HistoryStep("user_data", "done", home_folder="/home/me/.var/app/org.example.Notes")

    preview = plan_reinstall(entry(steps=(trashed,)), Offers())

    assert dict(reinstall_sections(preview))["Please note"] == [
        "/home/me/.var/app/org.example.Notes: in your Trash, not restored automatically"]


def test_a_finished_reinstall_names_what_went_back_and_a_restored_backup():
    done = Outcome(OutcomeKind.DONE, "Reinstalled.", installed=("hello",), restored=True)

    text = reinstall_result_text(done)

    assert text.title == "Reinstalled" and "hello" in text.description and "backed-up data" in text.description


def test_a_failed_restore_is_shown_with_the_reinstall_that_still_happened():
    done = Outcome(OutcomeKind.DONE, "Reinstalled. The backup could not be restored: cannot restore", installed=("hello",))

    assert "cannot restore" in reinstall_result_text(done).description


def test_how_a_reinstall_can_end_without_a_change_or_with_one():
    assert reinstall_result_text(Outcome(OutcomeKind.CHANGED)).replan
    assert reinstall_result_text(Outcome(OutcomeKind.LOCK_BUSY, "Busy.")).retry
    assert reinstall_result_text(Outcome(OutcomeKind.INTERRUPTED, "Stopped.", state="Partly installed.")).repair
    assert "nothing" in reinstall_result_text(Outcome(OutcomeKind.REFUSED, "No.")).description.lower()


# -- the History row ---------------------------------------------------------------------------

def test_a_finished_apt_snap_or_flatpak_removal_offers_reinstall():
    for source in ("apt", "snap", "flatpak"):
        assert describe_entry(entry(source)).reinstallable


def test_an_appimage_or_manual_install_removal_says_in_the_history_it_cannot_be_reinstalled():
    for source in ("appimage", "manual"):
        text = describe_entry(entry(source))

        assert not text.reinstallable
        assert any("can't be reinstalled" in line for line in text.details)


def test_other_entries_do_not_offer_reinstall():
    assert not describe_entry(entry(kind="repair")).reinstallable
    assert not describe_entry(entry(status="failed")).reinstallable
    assert not describe_entry(entry(source="")).reinstallable  # a record from before sources were noted
