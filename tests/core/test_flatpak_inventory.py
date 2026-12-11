import tomllib
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.core.inventory import scan
from karmel.core.model import Source
from tests.support.fake_flatpak import (
    EXTENSION_METADATA, RUNTIME_METADATA, FakeInstallation, FakeRef, FakeRemote,
)


def flatpak_backend():
    system = FakeInstallation(
        [FakeRef(name="a.App"),
         FakeRef(kind="runtime", name="a.Runtime", metadata=RUNTIME_METADATA),
         FakeRef(kind="runtime", name="a.Runtime.Ext", metadata=EXTENSION_METADATA)],
        {"flathub": FakeRemote()})
    user = FakeInstallation([FakeRef(name="a.UserApp")], {"flathub": FakeRemote()}, per_user=True)
    return FlatpakBackend(lambda: [system, user])


def names(items):
    return sorted(i.name for i in items)


def test_flatpak_apps_are_applications_runtimes_and_extensions_are_system_components():
    inventory = scan([flatpak_backend()])

    assert names(inventory.applications) == ["a.App", "a.UserApp"]
    assert names(inventory.system_components) == ["a.Runtime", "a.Runtime.Ext"]


def test_without_libflatpak_the_source_is_noted_and_the_rest_carry_on(apt_root):
    apt_root.add_installed("htop")

    inventory = scan([FlatpakBackend(lambda: []), AptBackend(apt_root.build())])

    assert inventory.unavailable == [Source.FLATPAK]
    assert names(inventory.items) == ["htop"]


def test_gir_flatpak_is_recorded_as_a_package_dependency():
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text())

    assert "gir1.2-flatpak-1.0" in project["tool"]["karmel"]["ubuntu-packages"]
