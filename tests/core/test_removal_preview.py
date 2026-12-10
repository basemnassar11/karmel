"""Removal planning through the core API, on the real APT resolver (fixture APT root)."""

import pytest

from karmel.backends.apt import AptBackend
from karmel.backends.base import SimulationCancelled
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


def names(items):
    return sorted(i.name for i in items)


@pytest.fixture
def machine(apt_root):
    """app-a needs lib-a (and lib-a needs lib-b); lib-old was unused before anything."""
    apt_root.add_installed("app-a", depends="lib-a", installed_size_kb=500)
    apt_root.add_installed("lib-a", auto=True, depends="lib-b", installed_size_kb=200)
    apt_root.add_installed("lib-b", auto=True, installed_size_kb=100)
    apt_root.add_installed("lib-old", auto=True, installed_size_kb=50)   # Unused Package
    apt_root.add_installed("other", installed_size_kb=10)
    return AptBackend(apt_root.build())


def preview(backend, name, mode=RemovalMode.REMOVE, keep=frozenset(), **kw):
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, mode, keep, machine=MachineFacts(), **kw)


def test_orphaned_dependencies_exclude_packages_that_were_already_unused(machine):
    p = preview(machine, "app-a")

    assert p.item.name == "app-a"
    assert names(p.orphaned_dependencies) == ["lib-a", "lib-b"]
    assert p.dependent_items == ()


def test_space_freed_is_the_installed_size_of_everything_removed(machine):
    p = preview(machine, "app-a")

    assert p.space_freed == (500 + 200 + 100) * 1024


def test_total_count_names_the_item_and_everything_removed_with_it(machine):
    assert preview(machine, "app-a").total_count == 3
    assert preview(machine, "other").total_count == 1


def test_unticking_an_orphan_keeps_it_and_marks_it_explicitly_installed(machine):
    p = preview(machine, "app-a", keep=frozenset({"lib-a"}))

    # lib-a is kept, and lib-b, which only lib-a needs, stays with it.
    assert p.orphaned_dependencies == ()
    assert names(p.kept_dependencies) == ["lib-a"]
    assert p.mark_explicit == ("lib-a",)
    assert p.space_freed == 500 * 1024


def test_unticking_one_of_two_orphans_still_removes_the_other(apt_root):
    apt_root.add_installed("app-a", depends="lib-a, lib-c")
    apt_root.add_installed("lib-a", auto=True)
    apt_root.add_installed("lib-c", auto=True)

    p = preview(AptBackend(apt_root.build()), "app-a", keep=frozenset({"lib-a"}))

    assert names(p.orphaned_dependencies) == ["lib-c"]
    assert p.mark_explicit == ("lib-a",)


def test_a_dependency_another_installed_app_needs_is_not_an_orphan(apt_root):
    apt_root.add_installed("app-a", depends="lib-shared")
    apt_root.add_installed("app-b", depends="lib-shared")
    apt_root.add_installed("lib-shared", auto=True)

    assert preview(AptBackend(apt_root.build()), "app-a").orphaned_dependencies == ()


def test_dependent_items_are_listed_apart_from_orphans(apt_root):
    apt_root.add_installed("helper", installed_size_kb=100)
    apt_root.add_installed("tool", depends="helper", installed_size_kb=300)
    apt_root.add_installed("lib-t", auto=True, installed_size_kb=40)
    apt_root.add_installed("tool-ui", depends="helper, lib-t")

    p = preview(AptBackend(apt_root.build()), "helper")

    assert names(p.dependent_items) == ["tool", "tool-ui"]
    assert names(p.orphaned_dependencies) == ["lib-t"]
    assert p.total_count == 4


def test_remove_and_remove_completely_both_preview(machine):
    for mode in RemovalMode:
        p = preview(machine, "app-a", mode)
        assert p.mode is mode
        assert names(p.orphaned_dependencies) == ["lib-a", "lib-b"]


def test_planning_is_repeatable_so_every_tick_change_can_re_plan(machine):
    first = preview(machine, "app-a")
    second = preview(machine, "app-a", keep=frozenset({"lib-a"}))
    third = preview(machine, "app-a")

    assert third == first
    assert second != first


def test_planning_reports_progress_and_can_be_cancelled(machine):
    seen = []
    preview(machine, "app-a", progress=lambda d, t: seen.append((d, t)))
    assert seen and seen[-1][0] == seen[-1][1]

    with pytest.raises(SimulationCancelled):
        preview(machine, "app-a", cancelled=lambda: True)


def test_the_preview_offers_leftover_user_data_ticked_only_when_removing_completely(machine, fs):
    fs.file("~/.config/app-a/settings", b"1234")
    fs.directory("~/.config/other")  # belongs to another item
    fs.directory("~/.config/unrelated")
    items = machine.list_items()

    def leftovers(mode):
        p = preview(machine, "app-a", mode, inventory=items, home=fs.home)
        return [(e.path, e.size, e.ticked) for e in p.leftover_user_data]

    path = fs.home / ".config/app-a"
    assert leftovers(RemovalMode.REMOVE) == [(path, 4, False)]
    assert leftovers(RemovalMode.REMOVE_COMPLETELY) == [(path, 4, True)]


def test_the_preview_without_a_home_offers_no_leftover_user_data(machine):
    assert preview(machine, "app-a").leftover_user_data == ()
