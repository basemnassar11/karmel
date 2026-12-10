"""Snap Removal Preview through the core API, on the real SnapBackend and a fake snapd."""

import pytest

from karmel.backends.base import SimulationCancelled
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


def plan(snapd, name, mode=RemovalMode.REMOVE, **kw):
    backend = SnapBackend(snapd.start().socket)
    items = backend.list_items()
    item = next(i for i in items if i.name == name)
    return plan_removal(backend, item, mode, machine=MachineFacts(), inventory=items, **kw)


def test_remove_says_snapd_deletes_the_data_and_keeps_a_backup_for_31_days(snapd):
    snapd.add_snap("bitwarden", launcher=True)

    p = plan(snapd, "bitwarden")

    assert not p.refused
    assert len(p.warnings) == 1
    assert "~/snap/bitwarden" in p.warnings[0]
    assert "backup snapshot for 31 days" in p.warnings[0]


def test_remove_completely_says_no_backup_is_kept(snapd):
    snapd.add_snap("bitwarden", launcher=True)

    p = plan(snapd, "bitwarden", RemovalMode.REMOVE_COMPLETELY)

    assert len(p.warnings) == 1
    assert "~/snap/bitwarden" in p.warnings[0]
    assert "No backup is kept" in p.warnings[0]
    assert "31 days" not in p.warnings[0]


def test_the_snap_data_folder_is_never_offered_as_a_tickable_leftover(snapd, fs):
    snapd.add_snap("bitwarden", launcher=True)
    fs.file("~/snap/bitwarden/current/data", b"1234")  # snapd deletes this itself
    fs.file("~/.config/bitwarden/settings", b"12")

    p = plan(snapd, "bitwarden", RemovalMode.REMOVE_COMPLETELY, home=fs.home)

    assert [e.path for e in p.leftover_user_data] == [fs.home / ".config/bitwarden"]


def test_space_freed_counts_every_revision_of_the_snap(snapd):
    snapd.add_snap("bitwarden", **{"installed-size": 1000})
    snapd.add_old_revision("bitwarden", "40", size=900)
    snapd.add_snap("other", **{"installed-size": 5})

    assert plan(snapd, "bitwarden").space_freed == 1900


def test_planning_reports_progress_and_can_be_cancelled(snapd):
    snapd.add_snap("bitwarden")
    seen = []
    plan(snapd, "bitwarden", progress=lambda d, t: seen.append((d, t)))
    assert seen and seen[-1][0] == seen[-1][1]

    with pytest.raises(SimulationCancelled):
        plan(snapd, "bitwarden", cancelled=lambda: True)


@pytest.mark.parametrize("name, kind", [("snapd", "snapd"), ("core", "os"), ("core24", "base")])
def test_protected_snaps_are_refused(snapd, name, kind):
    snapd.add_snap(name, type=kind)

    p = plan(snapd, name)

    assert p.refused
    assert [h.item.name for h in p.protected_hits] == [name]


def test_a_snap_providing_content_to_other_snaps_is_refused_naming_them(snapd):
    snapd.add_snap("gtk-theme")
    snapd.add_snap("bitwarden")
    snapd.add_snap("spotify")
    snapd.connect("bitwarden", "content", slot_snap="gtk-theme")
    snapd.connect("spotify", "content", slot_snap="gtk-theme")
    snapd.connect("spotify", "content", slot_snap="gtk-theme")  # duplicate link
    snapd.connect("spotify", "home")  # not content

    p = plan(snapd, "gtk-theme")

    assert p.refused
    assert p.used_by == ("bitwarden", "spotify")
    assert p.protected_hits == ()


def test_a_snap_that_only_consumes_content_is_not_refused(snapd):
    snapd.add_snap("gtk-theme")
    snapd.add_snap("bitwarden")
    snapd.connect("bitwarden", "content", slot_snap="gtk-theme")

    p = plan(snapd, "bitwarden")

    assert not p.refused
    assert p.used_by == ()


def test_old_versions_of_other_snaps_are_a_cleanup_step_listing_each_revision_and_size(snapd):
    snapd.add_snap("bitwarden")
    snapd.add_old_revision("bitwarden", "10", size=77)  # goes with the snap itself
    snapd.add_snap("firefox", revision="9313")
    snapd.add_old_revision("firefox", "9303", size=500)
    snapd.add_old_revision("firefox", "9100", size=400)
    snapd.add_snap("core24", type="base", revision="1200")
    snapd.add_old_revision("core24", "1100", size=300)
    snapd.add_snap("no-old-ones")

    p = plan(snapd, "bitwarden")

    (step,) = p.cleanup_steps
    assert step.kind is CleanupKind.OLD_SNAP_REVISIONS
    assert not step.skipped and step.ticked
    assert [(e.name, e.detail, e.size) for e in step.entries] == [
        ("core24", "Revision 1100", 300),
        ("firefox", "Revision 9100", 400),
        ("firefox", "Revision 9303", 500),
    ]
    assert step.size == 1200


def test_without_old_revisions_there_is_no_cleanup_step(snapd):
    snapd.add_snap("bitwarden")
    snapd.add_snap("firefox")

    assert plan(snapd, "bitwarden").cleanup_steps == ()
