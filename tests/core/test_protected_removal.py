"""Protected Items and Desktop Metapackages in the Removal Preview (fixture APT root)."""

import pytest

from karmel.backends.apt import AptBackend
from karmel.core import protected
from karmel.core.model import FlatpakFacts, FlatpakKind, InstalledItem, RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from tests.support.apt_root import desktop_entry

KERNEL = "6.8.0-31-generic"


def plan(backend, name, *, machine=MachineFacts(), keep=frozenset(), mode=RemovalMode.REMOVE):
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, mode, keep, machine=machine)


def hit_names(preview):
    return sorted(h.item.name for h in preview.protected_hits)


def test_a_harmless_looking_package_that_drags_out_an_essential_one_is_refused(apt_root):
    apt_root.add_installed("bash-ish", essential=True, priority="required", depends="libtiny")
    apt_root.add_installed("libtiny", auto=True)
    apt_root.add_installed("harmless-app", depends="libtiny")

    p = plan(AptBackend(apt_root.build()), "libtiny")

    assert p.refused
    assert hit_names(p) == ["bash-ish"]
    assert "essential" in p.protected_hits[0].reasons[0].lower()


def test_removing_an_essential_package_itself_is_refused(apt_root):
    apt_root.add_installed("bash-ish", essential=True, priority="required")

    assert hit_names(plan(AptBackend(apt_root.build()), "bash-ish")) == ["bash-ish"]


@pytest.mark.parametrize("priority", ["required", "important"])
def test_required_and_important_priority_packages_are_protected(apt_root, priority):
    apt_root.add_installed("systemish", priority=priority)

    assert hit_names(plan(AptBackend(apt_root.build()), "systemish")) == ["systemish"]


def test_an_ordinary_package_is_not_refused(apt_root):
    apt_root.add_installed("app", depends="lib", priority="optional")
    apt_root.add_installed("lib", auto=True)

    p = plan(AptBackend(apt_root.build()), "app")

    assert not p.refused
    assert p.protected_hits == ()


def test_flatpak_protection_uses_the_app_id_not_the_appstream_display_name():
    karmel_facts = FlatpakFacts(
        "app/io.github.basemnassar11.Karmel/x86_64/stable", FlatpakKind.APP, False, "flathub")
    karmel = InstalledItem(
        "io.github.basemnassar11.Karmel", "1.0", Source.FLATPAK, 0, True,
        display_name="Calculator", flatpak=karmel_facts)
    other = InstalledItem(
        "org.example.Other", "1.0", Source.FLATPAK, 0, True, display_name="Karmel",
        flatpak=FlatpakFacts("app/org.example.Other/x86_64/stable", FlatpakKind.APP, False, "flathub"))

    assert [h.item.name for h in protected.check((karmel,), MachineFacts())] == [
        "io.github.basemnassar11.Karmel"]
    assert protected.check((other,), MachineFacts()) == ()


def test_a_protected_orphaned_dependency_refuses_the_whole_removal(apt_root):
    apt_root.add_installed("app", depends="pkexec")
    apt_root.add_installed("pkexec", auto=True)

    p = plan(AptBackend(apt_root.build()), "app")

    assert p.refused
    assert hit_names(p) == ["pkexec"]


def test_the_running_kernel_is_protected_but_other_kernels_are_not(apt_root):
    apt_root.add_installed(f"linux-image-{KERNEL}")
    apt_root.add_installed(f"linux-modules-{KERNEL}", auto=True)
    apt_root.add_installed("linux-image-6.8.0-30-generic")
    backend = AptBackend(apt_root.build())
    machine = MachineFacts(kernel_release=KERNEL)

    running = plan(backend, f"linux-image-{KERNEL}", machine=machine)
    old = plan(backend, "linux-image-6.8.0-30-generic", machine=machine)

    assert running.refused and "running kernel" in running.protected_hits[0].reasons[0]
    assert not old.refused


@pytest.mark.parametrize("name, machine", [
    ("grub-efi-amd64", MachineFacts()),
    ("polkitd", MachineFacts()),
    ("pkexec", MachineFacts()),
    ("sudo", MachineFacts()),
    ("apt", MachineFacts()),
    ("dpkg", MachineFacts()),
    ("karmel", MachineFacts()),
    ("gdm3", MachineFacts(display_manager=frozenset({"gdm3"}))),
    ("ubuntu-session", MachineFacts(desktop_session=frozenset({"ubuntu-session"}))),
    ("network-manager", MachineFacts(network_stack=frozenset({"network-manager"}))),
    ("snapd", MachineFacts(snaps_installed=True)),
])
def test_each_protected_role_is_refused(apt_root, name, machine):
    apt_root.add_installed(name)

    assert hit_names(plan(AptBackend(apt_root.build()), name, machine=machine)) == [name]


@pytest.mark.parametrize("name", ["lightdm", "wicd", "snapd"])
def test_a_role_that_is_not_active_on_this_machine_is_not_protected(apt_root, name):
    apt_root.add_installed(name)

    # gdm3 and netplan.io are the active ones, and no snap is installed.
    machine = MachineFacts(display_manager=frozenset({"gdm3"}),
                           network_stack=frozenset({"netplan.io"}))
    assert hit_names(plan(AptBackend(apt_root.build()), name, machine=machine)) == []


def test_every_hit_in_the_removal_set_gets_its_own_reason(apt_root):
    apt_root.add_installed("polkit-lib", auto=True)
    apt_root.add_installed("sudo", depends="polkit-lib")
    apt_root.add_installed("pkexec", depends="polkit-lib")

    p = plan(AptBackend(apt_root.build()), "polkit-lib")

    assert hit_names(p) == ["pkexec", "sudo"]
    assert all(h.reasons for h in p.protected_hits)


# -- Desktop Metapackages -----------------------------------------------------

@pytest.fixture
def desktop(apt_root):
    apt_root.add_installed("ubuntu-desktop", depends="calc-app, files-app, lib-gtk")
    apt_root.add_installed("calc-app", auto=True, depends="lib-gtk", launcher=desktop_entry())
    apt_root.add_installed("files-app", auto=True, launcher=desktop_entry())
    apt_root.add_installed("lib-gtk", auto=True)
    apt_root.add_installed("unused-lib", auto=True)  # already unused before the Removal
    return AptBackend(apt_root.build())


def test_removing_ubuntu_desktop_keeps_its_dependencies_and_marks_them_explicit(desktop):
    p = plan(desktop, "ubuntu-desktop")

    assert not p.refused
    assert p.orphaned_dependencies == ()
    assert p.mark_explicit == ("calc-app", "files-app", "lib-gtk")
    assert p.total_count == 1


def test_the_metapackage_warning_says_upgrades_change_and_how_many_apps_are_kept(desktop):
    p = plan(desktop, "ubuntu-desktop")

    assert len(p.warnings) == 1
    assert "2 apps" in p.warnings[0]
    assert "upgrades" in p.warnings[0].lower()


def test_an_ordinary_package_gets_no_metapackage_treatment(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)

    p = plan(AptBackend(apt_root.build()), "app")

    assert [i.name for i in p.orphaned_dependencies] == ["lib"]
    assert p.warnings == ()


def test_removing_ubuntu_desktop_marks_every_installed_dependency_explicit_not_only_the_orphans(apt_root):
    apt_root.add_installed("ubuntu-desktop", depends="calc-app, shared-lib")
    apt_root.add_installed("calc-app", auto=True, depends="shared-lib", launcher=desktop_entry())
    apt_root.add_installed("shared-lib", auto=True)  # something else needs it too: not an orphan
    apt_root.add_installed("other-app", depends="shared-lib")
    backend = AptBackend(apt_root.build())

    p = plan(backend, "ubuntu-desktop")

    assert p.mark_explicit == ("calc-app", "shared-lib")
    assert [i.name for i in p.kept_dependencies] == ["calc-app", "shared-lib"]
