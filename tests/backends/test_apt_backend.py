from datetime import datetime, timezone

import pytest

from karmel.backends.apt import AptBackend
from karmel.backends.base import ScanCancelled
from karmel.core.model import Source
from tests.support.apt_root import UBUNTU_MAIN, Repo, desktop_entry


def test_lists_installed_item_facts(apt_root):
    apt_root.add_installed("htop", "3.3.0-4", installed_size_kb=400)
    backend = AptBackend(apt_root.build())

    (item,) = backend.list_items()

    assert item.name == "htop"
    assert item.version == "3.3.0-4"
    assert item.source is Source.APT
    assert item.installed_size == 400 * 1024
    assert item.explicitly_installed is True


def test_dependency_is_not_explicitly_installed(apt_root):
    apt_root.add_installed("libfoo1", auto=True)
    apt_root.add_installed("htop")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert items["libfoo1"].explicitly_installed is False
    assert items["htop"].explicitly_installed is True


def test_removed_package_with_leftover_config_is_not_listed(apt_root):
    apt_root.add_installed("htop")
    root = apt_root.build()
    status = root / "var/lib/dpkg/status"
    status.write_text(
        status.read_text().replace("Status: install ok installed",
                                   "Status: deinstall ok config-files")
    )

    assert AptBackend(root).list_items() == []


def test_visible_launcher_is_reported(apt_root):
    apt_root.add_installed("gedit", launcher=desktop_entry())
    apt_root.add_installed("hidden-helper", launcher=desktop_entry(no_display=True))
    apt_root.add_installed("htop")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert items["gedit"].has_visible_launcher is True
    assert items["hidden-helper"].has_visible_launcher is False
    assert items["htop"].has_visible_launcher is False


def test_packages_in_the_installers_initial_status_are_flagged(apt_root):
    apt_root.add_installed("bash", in_os_install=True)
    apt_root.add_installed("htop")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert items["bash"].in_os_install is True
    assert items["htop"].in_os_install is False


def test_listing_reports_progress(apt_root):
    for n in ("a", "b", "c"):
        apt_root.add_installed(n)
    seen = []

    AptBackend(apt_root.build()).list_items(progress=lambda d, t: seen.append((d, t)))

    assert seen == [(1, 3), (2, 3), (3, 3)]


def test_listing_can_be_cancelled(apt_root):
    for n in ("a", "b", "c"):
        apt_root.add_installed(n)

    with pytest.raises(ScanCancelled):
        AptBackend(apt_root.build()).list_items(cancelled=lambda: True)


def test_execute_is_not_implemented_yet(apt_root):
    apt_root.add_installed("htop")
    backend = AptBackend(apt_root.build())
    (item,) = backend.list_items()

    with pytest.raises(NotImplementedError):
        backend.execute(item)


def test_backend_is_unavailable_without_a_dpkg_database(tmp_path):
    assert AptBackend(tmp_path).is_available() is False


def test_details_facts_are_reported(apt_root):
    apt_root.add_installed(
        "gedit", description="Text editor", launcher=desktop_entry(icon="org.gnome.gedit"),
        installed_at=datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc),
    )

    (item,) = AptBackend(apt_root.build()).list_items()

    assert item.description == "Text editor"
    assert item.icon == "org.gnome.gedit"
    assert item.installed_date == datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc)


def test_missing_details_facts_stay_empty(apt_root):
    apt_root.add_installed("htop")

    (item,) = AptBackend(apt_root.build()).list_items()

    assert item.icon == ""
    assert item.trust_rating is None


def test_reports_the_repositories_offering_the_installed_version(apt_root):
    apt_root.add_installed("htop", repos=(UBUNTU_MAIN, Repo(component="universe")))
    apt_root.add_installed("local-tool")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert {(r.origin, r.archive, r.component, r.signed) for r in items["htop"].apt_repos} == {
        ("Ubuntu", "noble", "main", True), ("Ubuntu", "noble", "universe", True),
    }
    assert items["local-tool"].apt_repos == ()  # only dpkg's own record of it


def test_reports_an_unsigned_repository_as_unsigned(apt_root):
    apt_root.add_installed("tool", repos=(Repo(site="evil.test", origin="Evil", signed=False),))

    (item,) = AptBackend(apt_root.build()).list_items()

    assert [(r.origin, r.site, r.signed) for r in item.apt_repos] == [("Evil", "evil.test", False)]


def test_launcher_ids_and_window_classes_come_from_the_packages_launchers(apt_root):
    apt_root.add_installed(
        "gedit", launcher=desktop_entry(wm_class="Gedit"), launcher_id="org.gnome.gedit")
    apt_root.add_installed("htop")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert items["gedit"].launcher_ids == ("org.gnome.gedit",)
    assert items["gedit"].wm_classes == ("Gedit",)
    assert items["htop"].launcher_ids == () and items["htop"].wm_classes == ()


def test_a_deb_whose_version_left_the_lists_takes_the_origin_that_offers_another_version(apt_root):
    apt_root.add_installed("htop", "1.0")  # the installed 1.0 is in no Packages list any more...
    apt_root.add_available("htop", "2.0", repos=(UBUNTU_MAIN,))  # ...but the repository offers 2.0: a pending upgrade
    apt_root.add_installed("local-tool")  # no repository knows it at all

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert {(r.origin, r.archive, r.component) for r in items["htop"].apt_repos} == {("Ubuntu", "noble", "main")}
    assert items["local-tool"].apt_repos == ()
