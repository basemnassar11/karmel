"""The Reinstall Preview: what a History record plus the Source's offer add up to."""

from dataclasses import replace
from datetime import datetime, timezone

from karmel.core.reinstall import Offer, blocked_reason, display_name, plan_reinstall
from karmel.history import HistoryEntry, HistoryStep, HistoryUser


def entry(source="apt", item="app", status="done", kind="remove", steps=(), **details):
    return HistoryEntry(
        id="a" * 32, kind=kind, time=datetime(2026, 12, 1, tzinfo=timezone.utc), user=HistoryUser(1000, "me"),
        items=(item,), orphaned_dependencies=(), steps=tuple(steps), status=status, source=source,
        details={"version": "1.0", "build": "1.0", **details})


class Offers:
    """A backend that offers what the test says."""

    def __init__(self, offer):
        self._offer = offer

    def offer(self, item, details):
        return self._offer


def preview(record, **offer):
    return plan_reinstall(record, Offers(Offer(offered=True, version="1.0", build="1.0", **offer)))


def test_an_offered_item_can_be_reinstalled_with_no_notes_when_nothing_differs():
    result = preview(entry())

    assert not result.refused and result.warnings == ()


def test_the_preview_notes_a_version_difference():
    result = plan_reinstall(entry(), Offers(Offer(offered=True, version="2.0", build="2.0")))

    assert not result.refused
    assert any("2.0" in w and "1.0" in w for w in result.warnings)


def test_a_flatpak_build_difference_is_noted_without_a_version():
    record = entry("flatpak", "app/org.example.Notes/x86_64/stable", build="c1", version="1.2")

    result = plan_reinstall(record, Offers(Offer(offered=True, build="c2")))

    assert any("different version" in w and "1.2" in w for w in result.warnings)


def test_an_item_the_source_no_longer_offers_is_refused_and_says_so():
    result = plan_reinstall(entry(), Offers(Offer()))

    assert "no longer offered" in result.refused


def test_an_item_installed_again_is_refused():
    result = plan_reinstall(entry(), Offers(Offer(installed=True)))

    assert "installed again already" in result.refused


def test_a_problem_the_source_reports_is_the_refusal():
    result = plan_reinstall(entry(), Offers(Offer(offered=True, problem="It cannot be installed right now: x")))

    assert result.refused == "It cannot be installed right now: x"


def test_app_images_and_manual_installs_are_not_reinstallable_and_say_why():
    for source in ("appimage", "manual"):
        result = plan_reinstall(entry(source), None)

        assert "can't be reinstalled" in result.refused and result.offer is None


def test_display_name_prefers_a_recorded_appstream_name_and_falls_back_to_the_app_id():
    ref = "app/org.gnome.Calculator/x86_64/stable"
    record = entry("flatpak", ref, name="Calculator")

    assert display_name(record) == "Calculator"
    for details in (
        {}, {"name": ""}, {"name": "   "}, {"name": 7}, {"name": ["x"]},
        {"name": "Calculator\nSpoofed"}, {"name": "\nCalculator"}, {"name": "Calculator\x00"},
    ):
        assert display_name(replace(record, details=details)) == "org.gnome.Calculator"


def test_a_flatpak_refusal_uses_the_recorded_appstream_name():
    record = entry("flatpak", "app/org.gnome.Calculator/x86_64/stable", name="Calculator")

    result = plan_reinstall(record, Offers(Offer(installed=True)))

    assert result.refused == "Calculator is installed again already."


def test_an_old_record_without_a_source_is_not_reinstallable():
    assert "does not say where" in blocked_reason(entry(source=""))


def test_only_a_finished_removal_can_be_reinstalled():
    assert blocked_reason(entry(status="failed"))
    assert blocked_reason(entry(kind="reinstall"))
    assert blocked_reason(entry()) == ""


def test_trashed_data_is_noted_as_in_the_trash_not_restored():
    trashed = HistoryStep("user_data", "done", home_folder="/home/me/.config/app")
    failed = HistoryStep("user_data", "failed", home_folder="/home/me/.cache/app")

    result = preview(entry(steps=[trashed, failed]))

    assert result.warnings == ("/home/me/.config/app: in your Trash, not restored automatically",)


def test_a_snap_without_a_backup_snapshot_comes_back_empty_and_with_one_offers_it():
    record = entry("snap", "hello", channel="latest/stable")

    without = preview(record)
    with_snapshot = preview(record, snapshot=3)

    assert any("backup" in w for w in without.warnings) and not without.snapshot_offered
    assert with_snapshot.snapshot_offered and with_snapshot.warnings == ()


def test_the_fingerprint_follows_what_the_source_offers():
    one = preview(entry())

    assert one.fingerprint == preview(entry()).fingerprint
    assert one.fingerprint != plan_reinstall(entry(), Offers(Offer(offered=True, version="2.0", build="2.0"))).fingerprint
    assert one.fingerprint != preview(entry(), dependencies=("lib",)).fingerprint
    assert one.fingerprint != preview(entry(), snapshot=2).fingerprint
