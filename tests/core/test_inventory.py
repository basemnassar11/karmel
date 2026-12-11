import pytest

from karmel.backends.apt import AptBackend
from karmel.backends.base import ScanCancelled, SourceBackend
from karmel.core.inventory import scan
from karmel.core.model import InstalledItem, Source
from tests.support.apt_root import desktop_entry


@pytest.fixture
def machine(apt_root):
    """A fixture machine covering each way a deb can classify."""
    apt_root.add_installed("bash", in_os_install=True)
    apt_root.add_installed("libc6", auto=True, in_os_install=True)
    apt_root.add_installed("gnome-calculator", launcher=desktop_entry(), in_os_install=True)
    apt_root.add_installed("htop")                       # installed after the OS, no launcher
    apt_root.add_installed("libfoo1", auto=True)         # a dependency of something
    apt_root.add_installed("vlc", auto=True, launcher=desktop_entry())  # launcher, but auto
    apt_root.add_installed("tray-helper", launcher=desktop_entry(no_display=True), auto=True)
    return AptBackend(apt_root.build())


def names(items):
    return sorted(i.name for i in items)


def test_applications_are_launcher_apps_and_debs_installed_after_the_os(machine):
    inventory = scan([machine])

    assert names(inventory.applications) == ["gnome-calculator", "htop", "vlc"]


def test_system_components_are_everything_else(machine):
    inventory = scan([machine])

    assert names(inventory.system_components) == ["bash", "libc6", "libfoo1", "tray-helper"]


def test_show_system_packages_toggle_shows_and_hides_system_components(machine):
    inventory = scan([machine])

    assert names(inventory.visible(show_system=False)) == names(inventory.applications)
    assert names(inventory.visible(show_system=True)) == names(inventory.items)
    assert len(inventory.items) == 7


class _Unavailable(SourceBackend):
    source = Source.SNAP

    def is_available(self):
        return False

    def list_items(self, progress=None, cancelled=None):
        raise AssertionError("an unavailable Source must not be listed")

    def simulate(self, item): ...
    def execute(self, item): ...


def test_unavailable_source_is_noted_and_the_rest_carry_on(machine):
    inventory = scan([_Unavailable(), machine])

    assert inventory.unavailable == [Source.SNAP]
    assert len(inventory.items) == 7


def test_cancelling_a_scan_raises(machine):
    with pytest.raises(ScanCancelled):
        scan([machine], cancelled=lambda: True)


def test_progress_is_reported_across_sources(machine):
    seen = []

    scan([machine], progress=lambda done, total: seen.append((done, total)))

    assert seen[-1] == (7, 7)


def test_scan_rates_every_item_so_the_trust_filter_has_something_to_match(machine):
    from karmel.core.model import TrustRating

    # The fixture debs come from no repository, so each is Unverified.
    assert {i.trust_rating for i in scan([machine]).items} == {TrustRating.UNVERIFIED}
