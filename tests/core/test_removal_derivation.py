"""The pure Removal derivation: hand-built Source reads in, one Removal Facts record out."""

from __future__ import annotations

from pathlib import Path

import pytest

from karmel.core.fingerprint import fingerprint
from karmel.core.model import (
    CleanupEntry, CleanupKind, FileFacts, FileRemoval, FlatpakFacts, FlatpakKind, InstalledItem,
    RemovalMode, Simulation, SnapFacts, Source, item_identity,
)
from karmel.core.protected import MachineFacts
from karmel.core.removal import (
    AptRead, FileRead, FlatpakRead, RemovalRequest, SnapRead, SourceReads, derive_removal,
)


def item(name: str, source=Source.APT, *, size=1000, **kw) -> InstalledItem:
    return InstalledItem(name, "1.0", source, size, True, **kw)


def fp(name: str, *, per_user=False, kind=FlatpakKind.APP, size=1000) -> InstalledItem:
    ref = f"{'app' if kind is FlatpakKind.APP else 'runtime'}/{name}/x86_64/stable"
    return InstalledItem(
        name, "1.0", Source.FLATPAK, size, kind is FlatpakKind.APP,
        flatpak=FlatpakFacts(ref=ref, kind=kind, per_user=per_user, origin="flathub"),
    )


def file_item(name: str, path: str, *, source=Source.APPIMAGE, size=1000) -> InstalledItem:
    return InstalledItem(name, "", source, size, True, file_facts=FileFacts(path, "user"))


def test_cross_source_batch_derives_one_complete_record():
    apt_item = item("vlc")
    orphan = item("libvlc")
    kept = item("keepme")
    dependent = item("dep")
    unused = item("unused-old")
    rc = item("old-config")
    apt_sim = Simulation(
        orphaned_dependencies=(orphan,), kept_dependencies=(kept,), dependent_items=(dependent,),
        space_freed=300, unused_packages=(unused,), leftover_config=(rc,),
        cached_files=(CleanupEntry("a.deb", 10),),
    )
    snap = item(
        "spotify", Source.SNAP, size=2000, channel="stable",
        snap=SnapFacts("app", "", "strict", False, "verified", True, ()),
    )
    snap_sim = Simulation(space_freed=2000)
    runtime = fp("org.freedesktop.Platform", kind=FlatpakKind.RUNTIME, size=5000)
    app = fp("org.example.One")
    app_sim = Simulation(space_freed=1000)
    main = "/home/u/Applications/MyApp.AppImage"
    appimage = file_item("MyApp", main, size=500)
    launcher = Path("/home/u/.local/share/applications/myapp.desktop")
    file_sim = Simulation(
        files=(FileRemoval(Path(main), 500, True),),
        cleanup_files=(FileRemoval(launcher, 50, True),),
        refresh_caches=True,
    )

    facts = derive_removal(
        RemovalRequest((apt_item, snap, app, appimage), RemovalMode.REMOVE_COMPLETELY),
        SourceReads(
            apt=AptRead(apt_sim, ("ubuntu-desktop warning",)),
            snap=SnapRead({item_identity(snap): snap_sim}, (CleanupEntry("other-snap", 100, "Revision 10"),)),
            flatpak=FlatpakRead({item_identity(app): app_sim}, (runtime,)),
            files=FileRead({item_identity(appimage): file_sim}),
        ),
        MachineFacts(),
    )

    assert facts.selected == (apt_item, snap, app, appimage)
    assert facts.orphaned_dependencies == (orphan,)
    assert facts.kept_dependencies == (kept,)
    assert facts.dependent_items == (dependent,)
    assert facts.space_freed == 300 + 2000 + 1000  # trashed files free nothing yet
    assert [step.kind for step in facts.cleanup_steps] == [
        CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE,
        CleanupKind.OLD_SNAP_REVISIONS, CleanupKind.UNUSED_RUNTIMES, CleanupKind.LAUNCHERS_AND_ICONS,
    ]
    assert facts.previewed_apt == {
        "unused_packages": frozenset({"unused-old"}),
        "leftover_config": frozenset({"old-config"}),
    }
    assert facts.apt_expected == {"vlc", "libvlc", "dep"}
    assert facts.kept_names == ("keepme",)
    assert facts.all_names >= {"vlc", "spotify", "org.example.One", "MyApp"}
    assert facts.all_labels == ("APT packages", "spotify", "org.example.One", "MyApp")
    assert [detail["source"] for detail in facts.item_details] == ["apt", "snap", "flatpak", "appimage"]
    assert facts.execution.apt_targets == (apt_item,)
    assert facts.execution.snap_targets == (snap,)
    assert facts.execution.flatpak_system == (app,)
    assert facts.execution.file_targets == (appimage,)
    assert facts.execution.unused_refs == (runtime,)
    assert facts.warnings[0] == "ubuntu-desktop warning"
    assert "spotify" in facts.warnings[1] and "No backup is kept" in facts.warnings[1]
    assert facts.protected_hits == ()
    assert facts.fingerprint == fingerprint(facts.selected, facts.mode, facts)


def test_a_request_that_does_not_match_the_apt_keep_is_rejected():
    app = item("app")

    with pytest.raises(ValueError):
        derive_removal(
            RemovalRequest((app,), RemovalMode.REMOVE, frozenset({"lib"})),
            SourceReads(apt=AptRead(Simulation())), MachineFacts())


def test_snap_used_by_is_subtracted_and_consumers_come_before_providers():
    provider = item("gnome-platform", Source.SNAP, size=3000)
    consumer = item("calc", Source.SNAP)
    reads = SourceReads(snap=SnapRead({
        item_identity(provider): Simulation(space_freed=3000, used_by=("calc",)),
        item_identity(consumer): Simulation(space_freed=1000),
    }))

    allowed = derive_removal(
        RemovalRequest((provider, consumer), RemovalMode.REMOVE), reads, MachineFacts())
    assert allowed.used_by_items == ()
    assert [i.name for i in allowed.execution.snap_targets] == ["calc", "gnome-platform"]

    refused = derive_removal(
        RemovalRequest((provider,), RemovalMode.REMOVE), reads, MachineFacts())
    assert refused.used_by_items == (("gnome-platform", ("calc",)),)
    assert refused.used_by == ("calc",)


def test_flatpak_used_by_is_per_installation_and_apps_come_before_runtimes():
    app = fp("org.example.App")
    runtime = fp("org.freedesktop.Platform", kind=FlatpakKind.RUNTIME, size=5000)
    reads = SourceReads(flatpak=FlatpakRead({
        item_identity(app): Simulation(space_freed=1000),
        item_identity(runtime): Simulation(space_freed=5000, used_by=("org.example.App",)),
    }))

    allowed = derive_removal(
        RemovalRequest((runtime, app), RemovalMode.REMOVE), reads, MachineFacts())
    assert allowed.used_by_items == ()
    assert [i.name for i in allowed.execution.flatpak_system] == [
        "org.example.App", "org.freedesktop.Platform"]

    user_app = fp("org.example.App", per_user=True)
    user_reads = SourceReads(flatpak=FlatpakRead({
        item_identity(user_app): Simulation(space_freed=1000),
        item_identity(runtime): Simulation(space_freed=5000, used_by=("org.example.App",)),
    }))
    refused = derive_removal(
        RemovalRequest((user_app, runtime), RemovalMode.REMOVE), user_reads, MachineFacts())
    assert refused.used_by_items == (("org.freedesktop.Platform", ("org.example.App",)),)


def test_flatpak_display_names_do_not_enter_data_names_labels_or_used_by():
    from dataclasses import replace

    app = replace(fp("org.example.App"), display_name="Friendly Notes")
    runtime = replace(fp("org.freedesktop.Platform", kind=FlatpakKind.RUNTIME), display_name="Platform")
    reads = SourceReads(flatpak=FlatpakRead({
        item_identity(app): Simulation(space_freed=1000),
        item_identity(runtime): Simulation(space_freed=5000, used_by=("org.example.App",)),
    }))

    refused = derive_removal(RemovalRequest((runtime,), RemovalMode.REMOVE), reads, MachineFacts())
    facts = derive_removal(RemovalRequest((app,), RemovalMode.REMOVE), reads, MachineFacts())

    assert refused.used_by_items == (("org.freedesktop.Platform", ("org.example.App",)),)
    assert refused.all_labels == ("org.freedesktop.Platform",)
    assert facts.all_names == {"org.example.App"}
    assert facts.all_labels == ("org.example.App",)


def test_cleanup_files_are_deduplicated_and_counted_once():
    shared = Path("/usr/local/share/icons/shared.png")
    one = file_item("one", "/opt/one", source=Source.MANUAL)
    two = file_item("two", "/opt/two", source=Source.MANUAL)
    reads = SourceReads(files=FileRead({
        item_identity(one): Simulation(
            files=(FileRemoval(Path("/opt/one"), 1000, False),),
            cleanup_files=(FileRemoval(shared, 100, False),),
        ),
        item_identity(two): Simulation(
            files=(FileRemoval(Path("/opt/two"), 1000, False),),
            cleanup_files=(FileRemoval(shared, 100, False),),
        ),
    }))

    facts = derive_removal(RemovalRequest((one, two), RemovalMode.REMOVE), reads, MachineFacts())

    assert [f.path for f in facts.cleanup_files] == [shared]
    assert facts.space_freed == 1000 + 1000 + 100
    step = next(s for s in facts.cleanup_steps if s.kind is CleanupKind.LAUNCHERS_AND_ICONS)
    assert [e.name for e in step.entries] == [str(shared)]
    assert [i.name for i in facts.execution.file_targets] == ["one", "two"]


def test_refusals_aggregate_protected_items_and_cannot_remove():
    core = item("core", apt_essential=True)
    custom = file_item("custom", "/usr/local/bin/custom-tool", source=Source.MANUAL)
    reason = "Can't be removed safely: no record of what it installed"

    facts = derive_removal(
        RemovalRequest((core, custom), RemovalMode.REMOVE),
        SourceReads(
            apt=AptRead(Simulation()),
            files=FileRead({item_identity(custom): Simulation(cannot_remove=reason)}),
        ),
        MachineFacts(),
    )

    assert [hit.item.name for hit in facts.protected_hits] == ["core"]
    assert facts.cannot_remove_items == (("custom", reason),)
    assert facts.cannot_remove == reason


def test_fingerprint_is_stable_and_identity_aware():
    app = fp("org.example.App")
    runtime = fp("org.freedesktop.Platform", kind=FlatpakKind.RUNTIME)
    reads = SourceReads(flatpak=FlatpakRead({
        item_identity(app): Simulation(space_freed=1000),
        item_identity(runtime): Simulation(space_freed=5000),
    }))

    one = derive_removal(RemovalRequest((app, runtime), RemovalMode.REMOVE), reads, MachineFacts())
    other = derive_removal(RemovalRequest((runtime, app), RemovalMode.REMOVE), reads, MachineFacts())

    assert one.fingerprint == other.fingerprint
    assert one.fingerprint == fingerprint(one.selected, one.mode, one)

    user_app = fp("org.example.App", per_user=True)
    both = SourceReads(flatpak=FlatpakRead({
        item_identity(app): Simulation(space_freed=1000),
        item_identity(user_app): Simulation(space_freed=1000),
    }))
    with_user = derive_removal(
        RemovalRequest((app, user_app), RemovalMode.REMOVE), both, MachineFacts())
    assert with_user.fingerprint != one.fingerprint
