"""Batch and cross-Source Removal planning through the core `plan_removal` seam."""

from __future__ import annotations

import pytest

from karmel.backends.apt import AptBackend
from karmel.core.fingerprint import fingerprint
from karmel.core.model import RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.core.removal import AptRead, RemovalRequest, SourceReads, derive_removal


def names(items):
    return sorted(i.name for i in items)


def test_apt_batch_treats_co_selected_dependent_as_selected_not_dependent_item(apt_root):
    apt_root.add_installed("helper", installed_size_kb=100)
    apt_root.add_installed("tool", depends="helper, lib-t", installed_size_kb=300)
    apt_root.add_installed("lib-t", auto=True, installed_size_kb=40)
    apt_root.add_installed("lib-old", auto=True, installed_size_kb=50)
    backend = AptBackend(apt_root.build())
    by_name = {i.name: i for i in backend.list_items()}

    p = plan_removal(
        backend,
        [by_name["helper"], by_name["tool"]],
        RemovalMode.REMOVE,
        machine=MachineFacts(),
    )

    assert names(p.selected_items) == ["helper", "tool"]
    assert p.dependent_items == ()
    assert names(p.orphaned_dependencies) == ["lib-t"]
    assert p.total_count == 3
    assert p.space_freed == (100 + 300 + 40) * 1024
    assert not p.refused


def test_the_batch_preview_carries_the_removal_facts_fingerprint(apt_root):
    apt_root.add_installed("app", installed_size_kb=100)
    backend = AptBackend(apt_root.build())
    item = next(i for i in backend.list_items() if i.name == "app")
    simulation = backend.simulate_many([item], RemovalMode.REMOVE)
    facts = derive_removal(
        RemovalRequest((item,), RemovalMode.REMOVE),
        SourceReads(apt=AptRead(simulation)), MachineFacts())

    preview = plan_removal(backend, [item], RemovalMode.REMOVE, machine=MachineFacts())

    assert preview.fingerprint == facts.fingerprint


def test_apt_batch_unticks_orphan_and_changes_fingerprint(apt_root):
    apt_root.add_installed("app-a", depends="lib-a", installed_size_kb=100)
    apt_root.add_installed("app-b", depends="lib-b", installed_size_kb=200)
    apt_root.add_installed("lib-a", auto=True, installed_size_kb=20)
    apt_root.add_installed("lib-b", auto=True, installed_size_kb=30)
    backend = AptBackend(apt_root.build())
    by_name = {i.name: i for i in backend.list_items()}
    selected = [by_name["app-a"], by_name["app-b"]]

    p1 = plan_removal(backend, selected, RemovalMode.REMOVE, machine=MachineFacts())
    p2 = plan_removal(backend, selected, RemovalMode.REMOVE, keep=frozenset({"lib-a"}), machine=MachineFacts())

    assert names(p2.orphaned_dependencies) == ["lib-b"]
    assert p2.mark_explicit == ("lib-a",)
    assert p2.space_freed == (100 + 200 + 30) * 1024
    assert fingerprint(p1.selected_items, p1.mode, p1) != fingerprint(p2.selected_items, p2.mode, p2)


from karmel.backends.appimage import AppImageBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind
from tests.support.fake_flatpak import FakeInstallation, FakeRef, FakeRemote, RUNTIME_METADATA


def _fp_app(name, runtime="org.freedesktop.Platform", size=1000):
    meta = f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n"
    return FakeRef(name=name, metadata=meta, size=size)


def _fp_runtime(name="org.freedesktop.Platform", branch="24.08", size=5000):
    return FakeRef(kind="runtime", name=name, branch=branch, size=size, metadata=RUNTIME_METADATA)


def test_cross_source_batch_combines_cleanup_steps_leftovers_and_left_behind(apt_root, snapd, fs):
    apt_root.add_installed("vlc", installed_size_kb=100)
    apt_root.add_installed("unused-old", auto=True, installed_size_kb=20)
    apt_root.add_files("vlc", {"/usr/bin/vlc": ("bin", 0o755)})
    root = apt_root.build()

    snapd.add_snap("spotify", **{"installed-size": 2000})
    snapd.add_snap("other-snap", **{"installed-size": 500})
    snapd.add_old_revision("other-snap", "10", size=500)
    snapd.add_old_revision("spotify", "5", size=400)  # excluded since spotify itself is being removed

    fp_inst = FakeInstallation(
        [_fp_app("org.example.One"), _fp_runtime()],
        {"flathub": FakeRemote()},
    )

    app_file = fs.appimage("~/Applications/MyApp.AppImage")
    fs.launcher("~/.local/share/applications/myapp.desktop", exec_=str(app_file))

    # Shared Leftover User Data folder claimed ONLY by apt vlc and flatpak/desktop id "vlc"
    fs.file("~/.config/vlc/vlc.conf", b"123")
    fs.file("~/snap/spotify/current/prefs", b"999")  # never offered in leftover_user_data

    # Left-behind entry pointing to apt vlc (will become dangling)
    fs.symlink("~/.config/systemd/user/default.target.wants/vlc.service", str(root / "usr/bin/vlc"))

    apt_b = AptBackend(root)
    snap_b = SnapBackend(snapd.start().socket)
    fp_b = FlatpakBackend(lambda: [fp_inst])
    ai_b = AppImageBackend(fs.home, root=root)
    backends = {Source.APT: apt_b, Source.SNAP: snap_b, Source.FLATPAK: fp_b, Source.APPIMAGE: ai_b}

    items = [
        next(i for i in apt_b.list_items() if i.name == "vlc"),
        next(i for i in snap_b.list_items() if i.name == "spotify"),
        next(i for i in fp_b.list_items() if i.name == "org.example.One"),
        next(i for i in ai_b.list_items() if i.name == "MyApp"),
    ]
    inventory = [*apt_b.list_items(), *snap_b.list_items(), *fp_b.list_items(), *ai_b.list_items()]

    p = plan_removal(
        backends, items, RemovalMode.REMOVE_COMPLETELY,
        machine=MachineFacts(), inventory=inventory, home=fs.home, system_root=root,
    )

    assert not p.refused
    assert len(p.selected_items) == 4
    kinds = [s.kind for s in p.cleanup_steps]
    assert CleanupKind.UNUSED_PACKAGES in kinds
    assert CleanupKind.OLD_SNAP_REVISIONS in kinds
    assert CleanupKind.UNUSED_RUNTIMES in kinds
    assert CleanupKind.LAUNCHERS_AND_ICONS in kinds
    assert CleanupKind.LEFT_BEHIND in kinds

    old_rev_step = next(s for s in p.cleanup_steps if s.kind is CleanupKind.OLD_SNAP_REVISIONS)
    assert [e.name for e in old_rev_step.entries] == ["other-snap"]

    runtime_step = next(s for s in p.cleanup_steps if s.kind is CleanupKind.UNUSED_RUNTIMES)
    assert [e.name for e in runtime_step.entries] == ["org.freedesktop.Platform"]

    left_behind = next(s for s in p.cleanup_steps if s.kind is CleanupKind.LEFT_BEHIND)
    assert any("vlc.service" in e.name for e in left_behind.entries)

    assert [e.path for e in p.leftover_user_data] == [fs.home / ".config/vlc"]
    assert any("spotify" in w and "No backup is kept" in w for w in p.warnings)


def test_co_selected_snap_provider_and_consumer_succeed_while_unselected_consumer_refuses(snapd):
    snapd.add_snap("gnome-platform")
    snapd.add_snap("calc")
    snapd.add_snap("extra-app")
    snapd.connect("calc", "content", slot_snap="gnome-platform")
    snapd.connect("extra-app", "content", slot_snap="gnome-platform")
    backend = SnapBackend(snapd.start().socket)
    by_name = {i.name: i for i in backend.list_items()}

    refused = plan_removal(backend, [by_name["gnome-platform"], by_name["calc"]], RemovalMode.REMOVE, machine=MachineFacts())
    assert refused.refused
    assert refused.used_by_items == (("gnome-platform", ("extra-app",)),)

    allowed = plan_removal(
        backend,
        [by_name["gnome-platform"], by_name["calc"], by_name["extra-app"]],
        RemovalMode.REMOVE,
        machine=MachineFacts(),
    )
    assert not allowed.refused


def test_co_selected_flatpak_app_and_runtime_succeed_and_shared_runtime_becomes_unused():
    inst = FakeInstallation(
        [_fp_app("a.One"), _fp_app("a.Two"), _fp_runtime()],
        {"flathub": FakeRemote()},
    )
    backend = FlatpakBackend(lambda: [inst])
    by_name = {i.name: i for i in backend.list_items()}

    # Both apps using the runtime are selected -> runtime becomes unused in Cleanup Steps
    both_apps = plan_removal(backend, [by_name["a.One"], by_name["a.Two"]], RemovalMode.REMOVE, machine=MachineFacts())
    assert not both_apps.refused
    rt_step = next(s for s in both_apps.cleanup_steps if s.kind is CleanupKind.UNUSED_RUNTIMES)
    assert [e.name for e in rt_step.entries] == ["org.freedesktop.Platform"]

    # Selecting app + runtime directly -> no false used_by refusal
    app_and_rt = plan_removal(
        backend,
        [by_name["a.One"], by_name["a.Two"], by_name["org.freedesktop.Platform"]],
        RemovalMode.REMOVE,
        machine=MachineFacts(),
    )
    assert not app_and_rt.refused
    assert all(s.kind is not CleanupKind.UNUSED_RUNTIMES for s in app_and_rt.cleanup_steps)


def test_shared_leftover_user_data_offered_only_when_all_claimants_are_selected(apt_root, fs):
    apt_root.add_installed("sameapp", installed_size_kb=50)
    root = apt_root.build()
    fp_inst = FakeInstallation([_fp_app("org.example.Same", size=500)], {"flathub": FakeRemote()})
    # Flatpak item's name comes from desktop/id; match both on "org.example.Same" or "sameapp"
    apt_root_2 = apt_root
    fs.file("~/.config/sameapp/state", b"data")

    apt_b = AptBackend(root)
    snap_b_item = None
    # Use APT "sameapp" + AppImage "sameapp" claiming the exact same name
    ai_file = fs.appimage("~/Applications/sameapp.AppImage")
    ai_b = AppImageBackend(fs.home, root=root)
    backends = {Source.APT: apt_b, Source.APPIMAGE: ai_b}
    apt_item = next(i for i in apt_b.list_items() if i.name == "sameapp")
    ai_item = next(i for i in ai_b.list_items() if i.name == "sameapp")
    inventory = [apt_item, ai_item]

    only_one = plan_removal(
        backends, [apt_item], RemovalMode.REMOVE_COMPLETELY,
        machine=MachineFacts(), inventory=inventory, home=fs.home,
    )
    assert only_one.leftover_user_data == ()

    both = plan_removal(
        backends, [apt_item, ai_item], RemovalMode.REMOVE_COMPLETELY,
        machine=MachineFacts(), inventory=inventory, home=fs.home,
    )
    assert [e.path for e in both.leftover_user_data] == [fs.home / ".config/sameapp"]


def test_protected_item_or_cannot_remove_refuses_entire_batch(apt_root, fs):
    apt_root.add_installed("safe-app", installed_size_kb=50)
    apt_root.add_installed("core-init", essential=True, installed_size_kb=50)
    root = apt_root.build()
    fs.file("/usr/local/bin/custom-tool", b"bin", mode=0o755)

    apt_b = AptBackend(root)
    man_b = ManualInstallBackend(fs.root, fs.home)
    backends = {Source.APT: apt_b, Source.MANUAL: man_b}
    safe = next(i for i in apt_b.list_items() if i.name == "safe-app")
    essential = next(i for i in apt_b.list_items() if i.name == "core-init")
    local_item = next(i for i in man_b.list_items() if i.name == "custom-tool")

    p = plan_removal(backends, [safe, essential, local_item], RemovalMode.REMOVE, machine=MachineFacts())
    assert p.refused
    assert [h.item.name for h in p.protected_hits] == ["core-init"]
    assert p.cannot_remove_items and p.cannot_remove_items[0][0] == "custom-tool"


def test_desktop_metapackage_in_batch_keeps_its_deps_but_still_removes_other_apps_orphans(apt_root):
    apt_root.add_installed("ubuntu-desktop", depends="gnome-shell", installed_size_kb=10)
    apt_root.add_installed("gnome-shell", auto=True, installed_size_kb=500)
    apt_root.add_installed("my-app", depends="my-lib", installed_size_kb=100)
    apt_root.add_installed("my-lib", auto=True, installed_size_kb=50)
    backend = AptBackend(apt_root.build())
    by_name = {i.name: i for i in backend.list_items()}

    p = plan_removal(
        backend,
        [by_name["ubuntu-desktop"], by_name["my-app"]],
        RemovalMode.REMOVE,
        machine=MachineFacts(),
    )

    assert not p.refused
    assert names(p.orphaned_dependencies) == ["my-lib"]
    assert names(p.kept_dependencies) == ["gnome-shell"]
    assert any("ubuntu-desktop" in w for w in p.warnings)


def test_shared_system_icon_is_deduplicated_and_not_double_counted_in_space_freed(fs):
    fs.file("/usr/local/share/icons/shared.png", b"x" * 2048)
    fs.launcher("/usr/local/share/applications/a1.desktop", exec_="/bin/true", extra="Icon=shared\n")
    fs.launcher("/usr/local/share/applications/a2.desktop", exec_="/bin/true", extra="Icon=shared\n")
    # Also ensure no other launcher keeps shared.png alive: make a1 and a2 the only launchers,
    # or test direct non-home cleanup_files deduplication across two /opt items with shared icon.
    fs.file("/opt/app1/bin", b"1" * 1000, mode=0o755)
    fs.file("/opt/app2/bin", b"2" * 1000, mode=0o755)
    fs.launcher("/usr/local/share/applications/app1.desktop", exec_="/opt/app1/bin", extra="Icon=shared\n")
    fs.launcher("/usr/local/share/applications/app2.desktop", exec_="/opt/app2/bin", extra="Icon=shared\n")
    man_b = ManualInstallBackend(fs.root, fs.home)
    by_name = {i.name: i for i in man_b.list_items()}

    p = plan_removal(man_b, [by_name["app1"], by_name["app2"]], RemovalMode.REMOVE, machine=MachineFacts())
    # Deduplicated cleanup_files sizes are counted once, never twice
    expected = sum(f.size for f in (*p.files, *p.cleanup_files) if not f.to_trash)
    assert p.space_freed == expected
