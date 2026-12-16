from dataclasses import replace
from pathlib import Path

from karmel.core.model import (
    CleanupEntry, CleanupKind, CleanupStep, FileRemoval, FlatpakFacts, FlatpakKind, InstalledItem, LeftoverEntry, Preview,
    ProtectedHit, RemovalMode, Source,
)
from karmel.helper.protocol import parse_plan, plan_from_preview
from karmel.ui.preview_text import (
    cleanup_entry_text, cleanup_step_text, confirm_text, file_lines, leftover_text, preview_header,
    refusal_lines, space_summary, space_text,
)


def item(name, display_name=""):
    return InstalledItem(name, "1", Source.APT, 0, True, display_name=display_name)


def preview(orphans=0, dependents=0, freed=0):
    return Preview(
        item=item("app"), mode=RemovalMode.REMOVE,
        orphaned_dependencies=tuple(item(f"o{i}") for i in range(orphans)),
        kept_dependencies=(),
        dependent_items=tuple(item(f"d{i}") for i in range(dependents)),
        space_freed=freed,
    )


def test_preview_header_uses_the_appstream_name_when_present():
    fp = InstalledItem("org.gnome.Calculator", "1", Source.FLATPAK, 0, True, display_name="Calculator")
    unnamed = InstalledItem("org.example.Notes", "1", Source.FLATPAK, 0, True)

    assert preview_header((fp,)) == ("Calculator", "Flatpak")
    assert preview_header((unnamed,)) == ("org.example.Notes", "Flatpak")


def test_item_naming_refusal_lines_use_the_appstream_name_when_present():
    named = item("org.gnome.Calculator", display_name="Calculator")
    refused = replace(preview(), protected_hits=(ProtectedHit(named, ("It is needed.",)),))
    step = CleanupStep(
        CleanupKind.UNUSED_PACKAGES, (CleanupEntry("x", 0),),
        (ProtectedHit(named, ("It is needed.",)),))

    assert refusal_lines(refused) == ["Calculator: It is needed."]
    assert cleanup_step_text(step) == ("Remove unused packages", "Skipped. Calculator: It is needed.")


def test_confirm_button_names_the_total_and_is_enabled_for_an_apt_item():
    text = confirm_text(preview(orphans=20, dependents=10))

    assert text.label == "Remove 31 items"
    assert text.sensitive is True
    assert text.reason == "An administrator will be asked to approve this"


def test_confirm_button_is_enabled_for_a_snap():
    assert confirm_text(replace(preview(), item=InstalledItem("app", "1", Source.SNAP, 0, True))).sensitive


def test_confirm_button_is_enabled_for_a_flatpak_and_its_plan_is_one_the_helper_accepts():
    for per_user in (True, False):
        facts = FlatpakFacts("app/org.x.App/x86_64/stable", FlatpakKind.APP, per_user, "flathub")
        flatpak = replace(preview(), item=InstalledItem("App", "1", Source.FLATPAK, 0, True, flatpak=facts))

        assert confirm_text(flatpak).sensitive is True
        plan = parse_plan(plan_from_preview(flatpak).to_line(), "remove")
        assert plan.items == (facts.ref,) and plan.per_user is per_user


def test_confirm_button_for_a_single_item():
    assert confirm_text(preview()).label == "Remove 1 item"


def test_a_system_and_user_flatpak_of_one_ref_are_distinct_plan_targets():
    facts = FlatpakFacts("app/org.example.App/x86_64/stable", FlatpakKind.APP, False, "flathub")
    system = InstalledItem("org.example.App", "1", Source.FLATPAK, 0, True, flatpak=facts)
    user = replace(system, flatpak=replace(facts, per_user=True))
    batch = Preview(
        item=system, items=(system, user), mode=RemovalMode.REMOVE,
        orphaned_dependencies=(), kept_dependencies=(), dependent_items=(), space_freed=0,
    )

    plan = plan_from_preview(batch)

    assert plan.targets == (("flatpak", facts.ref, False), ("flatpak", facts.ref, True))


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


def test_unremovable_item_is_refused_with_its_reason():
    stuck = replace(preview(), cannot_remove="Can't be removed safely: no record of what it installed")

    assert refusal_lines(stuck) == ["Can't be removed safely: no record of what it installed"]
    assert confirm_text(stuck).sensitive is False


def test_file_lines_say_what_is_trashed_and_what_is_deleted():
    p = replace(
        preview(),
        files=(FileRemoval(Path("/home/me/Applications/A.AppImage"), 10, to_trash=True),
               FileRemoval(Path("/opt/a"), 10, to_trash=False)),
    )

    assert file_lines(p) == [
        "/home/me/Applications/A.AppImage (moved to Trash; empty Trash to free it)",
        "/opt/a (deleted)",
    ]


def test_cleanup_step_row_counts_what_it_removes_and_the_size():
    step = CleanupStep(CleanupKind.PACKAGE_CACHE, (CleanupEntry("a.deb", 1000), CleanupEntry("b.deb", 500)))

    assert cleanup_step_text(step) == ("Clear the package cache", "2 items, 1.5\u00a0kB")


def test_a_skipped_cleanup_step_gives_the_reason():
    step = CleanupStep(CleanupKind.UNUSED_PACKAGES, (CleanupEntry("sudo", 0),),
                       (ProtectedHit(item("sudo"), ("It lets administrators run commands.",)),))

    assert cleanup_step_text(step) == (
        "Remove unused packages", "Skipped. sudo: It lets administrators run commands.")


def test_a_runtime_still_in_use_is_refused_naming_the_apps_that_use_it():
    runtime = replace(preview(), item=item("org.example.Platform"), used_by=("a.One", "a.Two"))

    assert confirm_text(runtime).sensitive is False
    assert refusal_lines(runtime) == [
        "org.example.Platform is still used by a.One, a.Two, which would stop working. Remove those first."]


def test_the_unused_runtimes_step_has_its_own_title():
    step = CleanupStep(CleanupKind.UNUSED_RUNTIMES, (CleanupEntry("rt.A", 2048),))

    assert cleanup_step_text(step) == ("Remove unused runtimes", "1 item, 2.0\u00a0kB")
def test_a_snap_others_use_cannot_be_removed_and_the_refusal_names_them():
    used = replace(preview(), item=item("gtk-theme"), used_by=("bitwarden", "spotify"))

    text = confirm_text(used)

    assert used.refused and text.sensitive is False
    assert text.reason == "Karmel will not remove this: other apps need it."
    assert refusal_lines(used) == [
        "gtk-theme is still used by bitwarden, spotify, which would stop working. Remove those first."]


def test_cleanup_entry_row_shows_the_snap_then_its_revision_and_size():
    entry = CleanupEntry("firefox", 2048, "Revision 9303")

    assert cleanup_entry_text(entry) == ("firefox", "Revision 9303 \u00b7 2.0\u00a0kB")


def test_cleanup_entry_without_a_detail_shows_only_the_size():
    assert cleanup_entry_text(CleanupEntry("a.deb", 2048)) == ("a.deb", "2.0\u00a0kB")


def test_the_old_snap_revisions_step_warns_that_those_snaps_cannot_roll_back():
    step = CleanupStep(CleanupKind.OLD_SNAP_REVISIONS, (CleanupEntry("firefox", 1000, "Revision 9303"),))

    title, subtitle = cleanup_step_text(step)

    assert title == "Old versions of other snaps"
    assert subtitle == ("1 item, 1.0\u00a0kB Those snaps cannot roll back to an earlier version "
                        "afterwards.")


def test_left_behind_step_row_counts_entries_and_an_entry_shows_no_size():
    one = CleanupStep(CleanupKind.LEFT_BEHIND, (CleanupEntry("/etc/x", 0, "Service link"),))
    two = CleanupStep(CleanupKind.LEFT_BEHIND, one.entries * 2)

    assert cleanup_step_text(one) == ("Remove left-behind entries", "1 item")
    assert cleanup_step_text(two) == ("Remove left-behind entries", "2 items")
    assert cleanup_entry_text(one.entries[0]) == ("/etc/x", "Service link")


def files_preview(freed, trashed):
    kept = FileRemoval(Path("/home/u/a"), trashed, to_trash=True) if trashed else None
    return replace(preview(freed=freed), files=(kept,) if kept else ())


def test_space_summary_keeps_trashed_files_out_of_the_freed_total_and_says_how_to_free_them():
    text = space_summary(files_preview(freed=2000, trashed=5000))

    assert text == ("About 2.0 kB will be freed. 5.0 kB will be moved to the Trash; "
                    "empty Trash to free it.")


def test_space_summary_for_trash_only_does_not_claim_any_space_is_freed():
    text = space_summary(files_preview(freed=0, trashed=5000))

    assert text == "5.0 kB will be moved to the Trash; empty Trash to free it."


def test_space_summary_without_files_in_the_trash_is_the_plain_estimate():
    assert space_summary(files_preview(freed=2000, trashed=0)) == "About 2.0 kB will be freed"


def test_confirm_is_enabled_for_appimage_and_manual_installs():
    for source in (Source.APPIMAGE, Source.MANUAL):
        assert confirm_text(replace(preview(), item=InstalledItem("x", "", source, 0, True))).sensitive
