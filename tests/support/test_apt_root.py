"""The fixture APT root itself: apt must see both the status and the Packages lists."""

import apt


def test_apt_loads_the_fixture_status_and_packages_lists(apt_root):
    apt_root.add_installed("htop", "3.3.0-4")
    apt_root.add_available("htop", "3.4.0-1")
    apt_root.add_available("btop", "1.3.0-1")
    root = apt_root.build()

    cache = apt.Cache(rootdir=str(root), memonly=True)

    assert cache["htop"].installed.version == "3.3.0-4"
    assert cache["htop"].candidate.version == "3.4.0-1"
    assert cache["btop"].candidate.version == "1.3.0-1"
    assert cache["btop"].is_installed is False
