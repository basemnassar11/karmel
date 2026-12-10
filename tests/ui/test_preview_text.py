from dataclasses import replace
from pathlib import Path

from karmel.core.model import (
    CleanupEntry, InstalledItem, LeftoverEntry, Preview, ProtectedHit, RemovalMode, Source,
)
from karmel.ui.preview_text import (
    cleanup_entry_text, confirm_text, leftover_text, refusal_lines, space_text,
)


def item(name):
    return InstalledItem(name, "1", Source.APT, 0, True)


def preview(orphans=0, dependents=0, freed=0):
    return Preview(
        item=item("app"), mode=RemovalMode.REMOVE,
        orphaned_dependencies=tuple(item(f"o{i}") for i in range(orphans)),
        kept_dependencies=(),
        dependent_items=tuple(item(f"d{i}") for i in range(dependents)),
        space_freed=freed,
    )


def test_confirm_button_names_the_total_and_is_disabled_for_now():
    text = confirm_text(preview(orphans=20, dependents=10))

    assert text.label == "Remove 31 items"
    assert text.sensitive is False
    assert text.reason == "Removal arrives in a later version"


def test_confirm_button_for_a_single_item():
    assert confirm_text(preview()).label == "Remove 1 item"


def test_space_freed_is_shown_as_an_estimate():
    assert space_text(preview(freed=400 * 1024)) == "About 409.6 kB will be freed"


def test_a_refused_removal_cannot_be_confirmed_and_says_why():
    refused = replace(preview(), protected_hits=(
        ProtectedHit(item("sudo"), ("It lets administrators run commands.",)),
    ))

    text = confirm_text(refused)

    assert text.sensitive is False
    assert text.reason == "Karmel will not remove this: the computer needs something it would take."
    assert refusal_lines(refused) == ["sudo: It lets administrators run commands."]


def test_a_removal_that_is_not_refused_has_no_refusal_lines():
    assert refusal_lines(preview()) == []


def test_leftover_user_data_row_shows_the_full_path_and_size():
    entry = LeftoverEntry(Path("/home/me/.config/app"), 2048, ticked=False)

    assert leftover_text(entry) == ("/home/me/.config/app", "2.0\u00a0kB")


def test_a_snap_others_use_cannot_be_removed_and_the_refusal_names_them():
    used = replace(preview(), item=item("gtk-theme"), used_by=("bitwarden", "spotify"))

    text = confirm_text(used)

    assert used.refused and text.sensitive is False
    assert text.reason == "Karmel will not remove this: other apps need it."
    assert refusal_lines(used) == [
        "gtk-theme provides content that bitwarden, spotify use. They would stop working."]


def test_cleanup_entry_row_shows_the_snap_then_its_revision_and_size():
    entry = CleanupEntry("firefox", "Revision 9303", 2048)

    assert cleanup_entry_text(entry) == ("firefox", "Revision 9303 \u00b7 2.0\u00a0kB")
