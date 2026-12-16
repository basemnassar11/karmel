from datetime import datetime, timezone

from karmel.history import HistoryEntry, HistoryStep, HistoryUser
from karmel.ui.history_text import EMPTY_TEXT, describe_entry


def entry(**kw):
    base = dict(
        id="x", kind="remove", time=datetime(2026, 12, 10, 21, 57, tzinfo=timezone.utc),
        user=HistoryUser(1000, "basem"), items=("app",), orphaned_dependencies=("lib", "libkeep"),
        steps=(HistoryStep("remove", "done", 2048),), status="done", space_freed=2048)
    return HistoryEntry(**{**base, **kw})


def test_a_finished_removal_names_the_item_user_dependencies_and_space():
    text = describe_entry(entry())

    assert text.title == "Removed app"
    assert text.status == "Done"
    assert "basem" in text.subtitle
    assert "2.0\u00a0kB freed" in text.subtitle
    assert text.details == ("Removed along with it: lib, libkeep", "Remove: done, 2.0\u00a0kB freed")


def test_a_flatpak_title_uses_the_recorded_appstream_name_and_old_records_fall_back_to_the_app_id():
    ref = "app/org.gnome.Calculator/x86_64/stable"
    named = entry(source="flatpak", items=(ref,), details={"name": "Calculator"})
    old = entry(source="flatpak", items=(ref,), details={})
    reinstall = entry(kind="reinstall", source="flatpak", items=(ref,), details={"name": "Calculator"})

    assert describe_entry(named).title == "Removed Calculator"
    assert describe_entry(old).title == "Removed org.gnome.Calculator"
    assert describe_entry(reinstall).title == "Reinstalled Calculator"


def test_a_failed_operation_gives_the_reason():
    text = describe_entry(entry(status="failed", reason="dpkg broke"))

    assert text.status == "Failed: dpkg broke"


def test_a_stopped_operation_says_after_which_step():
    assert describe_entry(entry(status="stopped", stopped_after_step=0)).status == \
        "Stopped by you after step 0"


def test_a_cut_off_operation_is_flagged_for_repair():
    assert "Repair" in describe_entry(entry(status="interrupted")).status


def test_a_home_folder_a_step_touched_is_shown():
    steps = (HistoryStep("Leftover data", "done", 10, home_folder="/home/sam/.config/app"),)

    assert "/home/sam/.config/app" in describe_entry(entry(steps=steps)).details[-1]


def test_there_is_text_for_an_empty_history():
    assert EMPTY_TEXT


def test_file_removal_steps_have_plain_names():
    steps = (HistoryStep("remove", "done", 0, "/home/u/Krita.AppImage"),
             HistoryStep("launchers_and_icons", "failed"), HistoryStep("refresh_caches", "done"))

    text = describe_entry(entry(steps=steps, orphaned_dependencies=()))

    assert text.details == (
        "Remove: done (in /home/u/Krita.AppImage)",
        "Remove launcher, autostart entry and icons: failed",
        "Refresh the desktop and icon caches: done")


def test_an_abandoned_or_refused_operation_says_nothing_was_changed():
    assert describe_entry(entry(status="abandoned", steps=())).status == \
        "The system changed since the Preview. Nothing was changed."
    assert describe_entry(entry(status="refused", reason="It is needed.", steps=())).status == \
        "Refused: It is needed. Nothing was changed."
