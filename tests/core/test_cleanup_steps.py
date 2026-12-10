"""APT Cleanup Steps in the Removal Preview (fixture APT root)."""

from karmel.backends.apt import AptBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


def plan(backend, name, *, keep=frozenset(), mode=RemovalMode.REMOVE):
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, mode, keep, machine=MachineFacts())


def step(preview, kind):
    return next(s for s in preview.cleanup_steps if s.kind is kind)


def names(s):
    return sorted(e.name for e in s.entries)


def test_unused_packages_lists_every_autoremovable_package_not_the_orphans(apt_root):
    apt_root.add_installed("app", depends="lib-a")
    apt_root.add_installed("lib-a", auto=True, installed_size_kb=10)
    apt_root.add_installed("lib-old", auto=True, installed_size_kb=20)
    apt_root.add_installed("lib-older", auto=True, installed_size_kb=30)

    p = plan(AptBackend(apt_root.build()), "app")
    unused = step(p, CleanupKind.UNUSED_PACKAGES)

    assert names(unused) == ["lib-old", "lib-older"]
    assert unused.size == 50 * 1024
    assert unused.ticked and not unused.skipped
    assert [i.name for i in p.orphaned_dependencies] == ["lib-a"]


def test_an_unticked_orphaned_dependency_is_not_in_the_unused_packages_step(apt_root):
    apt_root.add_installed("app", depends="lib-a")
    apt_root.add_installed("lib-a", auto=True)
    apt_root.add_installed("lib-old", auto=True)

    p = plan(AptBackend(apt_root.build()), "app", keep=frozenset({"lib-a"}))

    assert names(step(p, CleanupKind.UNUSED_PACKAGES)) == ["lib-old"]


def test_autoremove_taking_a_protected_package_skips_that_step_with_the_reason(apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("sudo", auto=True)
    apt_root.add_installed("lib-old", auto=True)

    p = plan(AptBackend(apt_root.build()), "app")
    unused = step(p, CleanupKind.UNUSED_PACKAGES)

    assert unused.skipped
    assert not unused.ticked
    assert [h.item.name for h in unused.protected_hits] == ["sudo"]
    assert "administrators" in unused.protected_hits[0].reasons[0]
    assert not p.refused  # the Removal itself goes ahead


def test_leftover_configuration_lists_only_packages_already_in_the_rc_state(apt_root):
    apt_root.add_installed("app", depends="lib-a")
    apt_root.add_installed("lib-a", auto=True)
    apt_root.add_removed_with_config("long-gone")

    p = plan(AptBackend(apt_root.build()), "app")

    assert names(step(p, CleanupKind.LEFTOVER_CONFIG)) == ["long-gone"]


def test_leftover_configuration_excludes_this_removals_packages_under_remove(apt_root):
    apt_root.add_installed("app", depends="lib-a")
    apt_root.add_installed("lib-a", auto=True)

    p = plan(AptBackend(apt_root.build()), "app")

    assert names(step(p, CleanupKind.LEFTOVER_CONFIG)) == []


def test_remove_completely_does_not_add_this_removals_packages_either(apt_root):
    apt_root.add_installed("app", depends="lib-a")
    apt_root.add_installed("lib-a", auto=True)
    apt_root.add_removed_with_config("long-gone")

    p = plan(AptBackend(apt_root.build()), "app", mode=RemovalMode.REMOVE_COMPLETELY)

    assert names(step(p, CleanupKind.LEFTOVER_CONFIG)) == ["long-gone"]


def test_purging_a_protected_package_skips_the_leftover_configuration_step(apt_root):
    apt_root.add_installed("app")
    apt_root.add_removed_with_config("sudo")

    p = plan(AptBackend(apt_root.build()), "app")

    assert step(p, CleanupKind.LEFTOVER_CONFIG).skipped


def test_package_cache_lists_the_downloaded_files_and_their_size(apt_root):
    apt_root.add_installed("app")
    apt_root.add_cached_deb("foo_1.0_amd64.deb", 1000)
    apt_root.add_cached_deb("bar_2.0_amd64.deb", 500)

    cache = step(plan(AptBackend(apt_root.build()), "app"), CleanupKind.PACKAGE_CACHE)

    assert names(cache) == ["bar_2.0_amd64.deb", "foo_1.0_amd64.deb"]
    assert cache.size == 1500
    assert cache.ticked


def test_a_step_with_nothing_to_remove_is_still_shown_ticked(apt_root):
    apt_root.add_installed("app")

    p = plan(AptBackend(apt_root.build()), "app")

    assert [s.kind for s in p.cleanup_steps] == [
        CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE]  # no system root given
    assert all(s.entries == () and s.ticked for s in p.cleanup_steps)
