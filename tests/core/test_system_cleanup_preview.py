"""The standalone "Clean up system" Preview through the core API: every Source's Cleanup Steps,
no Removal. APT on a fixture root, snap on a fake snapd, Flatpak on fake libflatpak."""

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind
from karmel.core.protected import MachineFacts
from karmel.core.system_cleanup import cleanup_fingerprint, plan_cleanup
from tests.core.test_flatpak_removal_preview import app, install, runtime


def step(preview, kind):
    return next(s for s in preview.steps if s.kind is kind)


def names(s):
    return sorted(e.name for e in s.entries)


def test_the_apt_steps_cover_everything_unused_now_with_no_removal(apt_root):
    apt_root.add_installed("htop")
    apt_root.add_installed("lib-old", auto=True, installed_size_kb=20)
    apt_root.add_removed_with_config("long-gone")
    apt_root.add_cached_deb("old_1.0_all.deb", 4096)

    p = plan_cleanup(AptBackend(apt_root.build()), None, None, machine=MachineFacts())

    assert [s.kind for s in p.steps] == [
        CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE]
    assert names(step(p, CleanupKind.UNUSED_PACKAGES)) == ["lib-old"]
    assert names(step(p, CleanupKind.LEFTOVER_CONFIG)) == ["long-gone"]
    assert names(step(p, CleanupKind.PACKAGE_CACHE)) == ["old_1.0_all.deb"]
    assert all(s.ticked for s in p.steps)


def test_autoremove_taking_a_protected_package_skips_only_that_step(apt_root):
    apt_root.add_installed("sudo", auto=True)
    apt_root.add_installed("lib-old", auto=True)
    apt_root.add_cached_deb("old_1.0_all.deb", 4096)

    p = plan_cleanup(AptBackend(apt_root.build()), None, None, machine=MachineFacts())

    unused = step(p, CleanupKind.UNUSED_PACKAGES)
    assert unused.skipped and not unused.ticked
    assert [h.item.name for h in unused.protected_hits] == ["sudo"]
    assert step(p, CleanupKind.PACKAGE_CACHE).ticked


def test_snap_old_revisions_of_every_snap_are_a_step_and_never_the_current_one(snapd):
    snapd.add_snap("bitwarden")
    snapd.add_snap("gimp")
    snapd.add_old_revision("bitwarden", "40")
    snapd.add_old_revision("gimp", "7")

    p = plan_cleanup(None, SnapBackend(snapd.start().socket), None, machine=MachineFacts())

    old = step(p, CleanupKind.OLD_SNAP_REVISIONS)
    assert [(e.name, e.revision) for e in old.entries] == [("bitwarden", "40"), ("gimp", "7")]


def test_flatpak_unused_refs_come_from_both_installations_told_apart():
    system = install(app("a.Sys"), runtime(), runtime("org.gnome.Platform"))
    user = install(app("a.Usr", runtime="org.kde.Platform"), runtime("org.kde.Platform"),
                   runtime("org.old.Platform"), per_user=True)

    p = plan_cleanup(None, None, FlatpakBackend(lambda: [system, user]), machine=MachineFacts())

    unused = step(p, CleanupKind.UNUSED_RUNTIMES)
    assert [(e.name, e.detail) for e in unused.entries] == [
        ("org.gnome.Platform", "System installation"), ("org.old.Platform", "User installation")]


def test_left_behind_entries_are_a_step_scanned_from_the_given_root_and_home(fs):
    fs.launcher("~/.config/autostart/mine.desktop", exec_="/gone/prog")

    p = plan_cleanup(None, None, None, machine=MachineFacts(), system_root=fs.root, home=fs.home)

    assert [s.kind for s in p.steps] == [CleanupKind.LEFT_BEHIND]
    assert [e.detail for e in p.steps[0].entries] == ["Autostart entry"]


def test_the_fingerprint_changes_when_any_candidate_changes_and_not_otherwise(apt_root, snapd):
    apt_root.add_installed("lib-old", auto=True)
    snapd.add_snap("gimp")
    apt, snap = AptBackend(apt_root.build()), SnapBackend(snapd.start().socket)

    before = plan_cleanup(apt, snap, None, machine=MachineFacts())
    same = plan_cleanup(apt, snap, None, machine=MachineFacts())
    snapd.add_old_revision("gimp", "7")
    after = plan_cleanup(apt, snap, None, machine=MachineFacts())

    assert cleanup_fingerprint(before.simulation) == cleanup_fingerprint(same.simulation)
    assert cleanup_fingerprint(before.simulation) != cleanup_fingerprint(after.simulation)
