"""Pure-Python UI text tests for multi-item Selection Mode, Preview, and History."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from karmel.core.model import FlatpakFacts, FlatpakKind, InstalledItem, Preview, RemovalMode, Source
from karmel.history import HistoryEntry, HistoryUser
from karmel.ui.details_text import selection_summary
from karmel.ui.history_text import describe_entry, describe_entry_items
from karmel.ui.preview_text import preview_header, refusal_lines


def _item(name, source=Source.APT, size=1024):
    return InstalledItem(name, "1.0", source, size, True)


def test_preview_header_and_refusal_lines_for_multi_item_batch():
    items = (_item("vlc", Source.APT, 100), _item("spotify", Source.SNAP, 200), _item("custom", Source.MANUAL, 0))
    title, subtitle = preview_header(items)
    assert title == "Remove 3 items"
    assert subtitle == "APT, Snap, Manual Install"

    preview = Preview(
        item=items[0],
        items=items,
        mode=RemovalMode.REMOVE,
        orphaned_dependencies=(),
        kept_dependencies=(),
        dependent_items=(),
        space_freed=0,
        used_by_items=(("spotify", ("other-snap",)),),
        cannot_remove_items=(("custom", "Can't be removed safely: no record of what it installed"),),
    )
    lines = refusal_lines(preview)
    assert any("custom" in line and "no record" in line for line in lines)
    assert any("spotify" in line and "other-snap" in line for line in lines)


def test_selection_state_distinguishes_a_system_and_user_flatpak():
    from karmel.ui.selection_bar import SelectionState

    facts = FlatpakFacts("app/org.example.App/x86_64/stable", FlatpakKind.APP, False, "flathub")
    system = InstalledItem("org.example.App", "1", Source.FLATPAK, 0, True, flatpak=facts)
    user = replace(system, flatpak=replace(facts, per_user=True))
    state = SelectionState()

    state.toggle(system)

    assert state.is_selected(system)
    assert not state.is_selected(user)
    state.toggle(user)
    assert state.is_selected(system) and state.is_selected(user)
    assert len(state.keys) == 2


def test_selection_summary_counts_items_total_size_and_sources():
    items = (_item("vlc", Source.APT, 1000), _item("htop", Source.APT, 500), _item("spotify", Source.SNAP, 2000))
    summary = selection_summary(items)
    assert summary.title == "3 items selected"
    assert "3.5" in summary.subtitle
    assert summary.by_source == (("APT", "2 items"), ("Snap", "1 item"))


def test_history_entry_items_show_per_item_reinstall_eligibility():
    entry = HistoryEntry(
        id="a" * 32,
        kind="remove",
        time=datetime(2026, 12, 11, tzinfo=timezone.utc),
        user=HistoryUser(1000, "basem"),
        items=("vlc", "app/org.example.App/x86_64/stable", "/home/basem/Apps/Tool.AppImage"),
        orphaned_dependencies=(),
        steps=(),
        status="done",
        source="multi",
        item_details=(
            {"item": "vlc", "source": "apt", "details": {"version": "1.0", "build": "1.0"}},
            {"item": "app/org.example.App/x86_64/stable", "source": "flatpak",
             "details": {"version": "2.0", "build": "c1", "origin": "flathub", "per_user": False}},
            {"item": "/home/basem/Apps/Tool.AppImage", "source": "appimage", "details": {"version": ""}},
        ),
    )
    top = describe_entry(entry)
    assert not top.reinstallable
    assert "vlc" in top.title

    sub_items = describe_entry_items(entry)
    assert len(sub_items) == 3
    assert sub_items[0].reinstallable is True and sub_items[0].label == "vlc" and sub_items[0].source_label == "APT"
    assert sub_items[1].reinstallable is True and sub_items[1].label == "org.example.App"
    assert sub_items[2].reinstallable is False and "can't be reinstalled" in sub_items[2].blocked_reason


def test_history_entry_items_use_recorded_flatpak_appstream_names_when_present():
    ref = "app/org.example.App/x86_64/stable"
    entry = HistoryEntry(
        id="c" * 32,
        kind="remove",
        time=datetime(2026, 12, 11, tzinfo=timezone.utc),
        user=HistoryUser(1000, "basem"),
        items=("vlc", ref),
        orphaned_dependencies=(),
        steps=(),
        status="done",
        source="multi",
        item_details=(
            {"item": "vlc", "source": "apt", "details": {"version": "1.0", "build": "1.0"}},
            {"item": ref, "source": "flatpak",
             "details": {"version": "2.0", "build": "c1", "origin": "flathub", "per_user": False,
                         "name": "Example App"}},
        ),
    )

    top = describe_entry(entry)
    rows = describe_entry_items(entry)

    assert "Example App" in top.title and ref not in top.title
    assert rows[1].label == "Example App" and rows[1].reinstallable


def test_history_entry_items_are_hidden_when_multi_removal_did_not_finish():
    entry = HistoryEntry(
        id="b" * 32,
        kind="remove",
        time=datetime(2026, 12, 11, tzinfo=timezone.utc),
        user=HistoryUser(1000, "basem"),
        items=("vlc", "spotify"),
        orphaned_dependencies=(),
        steps=(),
        status="stopped",
        source="multi",
        item_details=(
            {"item": "vlc", "source": "apt", "details": {"version": "1.0", "build": "1.0"}},
            {"item": "spotify", "source": "snap", "details": {"version": "1.0", "build": "1.0"}},
        ),
    )
    assert describe_entry_items(entry) == ()
