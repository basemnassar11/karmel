"""Core Reinstall planning for individual items inside a multi-item History record."""

from __future__ import annotations

from datetime import datetime, timezone

from karmel.core.reinstall import Offer, blocked_reason, entry_for_item, plan_reinstall
from karmel.history import HistoryEntry, HistoryStep, HistoryUser


class Offers:
    def __init__(self, offer):
        self._offer = offer

    def offer(self, item, details):
        self.called = (item, details)
        return self._offer


def _multi_entry(status="done"):
    return HistoryEntry(
        id="b" * 32,
        kind="remove",
        time=datetime(2026, 12, 11, tzinfo=timezone.utc),
        user=HistoryUser(1000, "me"),
        items=("vlc", "spotify", "/home/me/Apps/MyApp.AppImage"),
        orphaned_dependencies=(),
        steps=(
            HistoryStep("user_data", "done", home_folder="/home/me/.config/vlc"),
            HistoryStep("user_data", "done", home_folder="/home/me/.config/spotify"),
        ),
        status=status,
        source="multi",
        item_details=(
            {"item": "vlc", "source": "apt", "details": {"version": "3.0", "build": "3.0"}, "names": ["vlc"]},
            {"item": "spotify", "source": "snap", "details": {"version": "1.2", "build": "1.2", "channel": "latest/stable"}, "names": ["spotify"]},
            {"item": "/home/me/Apps/MyApp.AppImage", "source": "appimage", "details": {"version": ""}, "names": ["MyApp"]},
        ),
    )


def test_multi_entry_allows_per_item_reinstall_for_reinstallable_sources_when_done():
    record = _multi_entry()

    assert blocked_reason(record, "vlc") == ""
    assert blocked_reason(record, "spotify") == ""
    assert "can't be reinstalled" in blocked_reason(record, "/home/me/Apps/MyApp.AppImage")
    assert blocked_reason(_multi_entry(status="stopped"), "vlc") != ""


def test_plan_reinstall_for_item_in_multi_entry_uses_its_details_and_matching_trash_warnings():
    record = _multi_entry()
    backend = Offers(Offer(offered=True, version="3.0", build="3.0"))

    preview = plan_reinstall(record, backend, item="vlc")

    assert not preview.refused
    assert backend.called == ("vlc", {"version": "3.0", "build": "3.0"})
    assert preview.entry.source == "apt"
    assert preview.entry.items == ("vlc",)
    assert len(preview.warnings) == 1
    assert ".config/vlc" in preview.warnings[0]
    assert ".config/spotify" not in preview.warnings[0]
    assert entry_for_item(record, "spotify").source == "snap"
