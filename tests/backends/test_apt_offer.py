"""What the APT Source offers for a package that was removed (Reinstall's read-only half)."""

from karmel.backends.apt import AptBackend


def test_an_available_package_is_offered_at_the_version_apt_would_install(apt_root):
    apt_root.add_available("app", "2.0", depends="lib")
    apt_root.add_available("lib", "1.5")

    offer = AptBackend(apt_root.build()).offer("app", {})

    assert (offer.offered, offer.installed, offer.version) == (True, False, "2.0")
    assert offer.dependencies == ("lib",)


def test_dependencies_already_installed_are_not_listed(apt_root):
    apt_root.add_installed("lib", "1.0")
    apt_root.add_available("app", "2.0", depends="lib")

    assert AptBackend(apt_root.build()).offer("app", {}).dependencies == ()


def test_an_installed_package_is_reported_installed(apt_root):
    apt_root.add_installed("app", "1.0")
    apt_root.add_available("app", "1.0")

    assert AptBackend(apt_root.build()).offer("app", {}).installed


def test_a_package_no_repository_lists_is_not_offered(apt_root):
    apt_root.add_installed("other")

    assert not AptBackend(apt_root.build()).offer("app", {}).offered


def test_a_package_dpkg_only_remembers_is_not_offered(apt_root):
    apt_root.add_removed_with_config("app", "1.0")  # in dpkg's rc state, in no repository

    offer = AptBackend(apt_root.build()).offer("app", {})

    assert not offer.offered and not offer.installed


def test_a_package_whose_dependencies_cannot_be_met_says_why(apt_root):
    apt_root.add_available("app", "2.0", depends="missing-lib")

    offer = AptBackend(apt_root.build()).offer("app", {})

    assert offer.offered and "cannot be installed" in offer.problem
