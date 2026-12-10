"""Seam 1: what Repair would do on a fixture APT root, read without changing anything."""

from karmel.backends.apt_repair import simulate_repair
from tests.helper.test_helper_failures import break_dependencies, interrupt_dpkg


def test_a_healthy_system_needs_no_repair(apt_root):
    apt_root.add_installed("app")

    sim = simulate_repair(apt_root.build())

    assert not sim.needed
    assert sim.installs == () and sim.removals == ()


def test_an_interrupted_package_is_listed_and_installs_nothing(apt_root):
    apt_root.add_installed("htop")
    root = apt_root.build()
    interrupt_dpkg(root)

    sim = simulate_repair(root)

    assert sim.needed
    assert sim.interrupted == ("htop",)
    assert sim.installs == () and sim.removals == ()


def test_a_missing_dependency_that_the_archive_has_is_installed(apt_root):
    apt_root.add_available("ghost-lib", "2.0")
    root = apt_root.build()
    break_dependencies(root)

    sim = simulate_repair(root)

    assert sim.broken == ("needy",)
    assert sim.installs == (("ghost-lib", "2.0"),)
    assert sim.removals == ()


def test_a_missing_dependency_the_archive_lacks_removes_the_package_that_needs_it(apt_root):
    root = apt_root.build()
    break_dependencies(root)

    sim = simulate_repair(root)

    assert sim.installs == ()
    assert [i.name for i in sim.removals] == ["needy"]
    assert sim.removals[0].version == "1.0"
