import gzip
import sys

import pytest

from karmel.backends import flatpak as flatpak_module
from karmel.backends.base import ScanCancelled
from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import FlatpakKind, Source
from tests.support.fake_flatpak import (
    EXTENSION_METADATA, RUNTIME_METADATA, FakeInstallation, FakeRef, FakeRemote,
)


def backend(*installations):
    return FlatpakBackend(lambda: list(installations))


def by_name(items):
    return {i.name: i for i in items}


def test_unavailable_when_there_are_no_installations():
    assert backend().is_available() is False


def test_unavailable_when_libflatpak_cannot_be_loaded(monkeypatch):
    import gi

    def refuse(name, version):
        raise ValueError(f"Namespace {name} not available")

    monkeypatch.setattr(gi, "require_version", refuse)

    assert FlatpakBackend().is_available() is False
    assert FlatpakBackend().list_items() == []


def test_missing_gi_module_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", None)  # makes `import gi` raise ImportError

    assert flatpak_module.load_installations() == []


def test_lists_system_and_user_items_each_marked():
    system = FakeInstallation([FakeRef(name="org.example.Notes")], {"flathub": FakeRemote()})
    user = FakeInstallation([FakeRef(name="org.example.Notes")], {"flathub": FakeRemote()},
                            per_user=True)

    items = backend(system, user).list_items()

    assert [(i.source, i.flatpak.per_user) for i in items] == [
        (Source.FLATPAK, False), (Source.FLATPAK, True)]
    assert {i.flatpak.installation_label for i in items} == {"system", "user"}


def test_item_facts_name_version_size_ref():
    inst = FakeInstallation([FakeRef(size=4096, version="2.0")], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert (item.name, item.version, item.installed_size) == ("org.example.Notes", "2.0", 4096)
    assert item.flatpak.ref == "app/org.example.Notes/x86_64/stable"
    assert item.explicitly_installed is True


def test_version_falls_back_to_the_branch():
    inst = FakeInstallation([FakeRef(version=None, branch="24.08")], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert item.version == "24.08"


def test_kinds_app_runtime_extension():
    inst = FakeInstallation(
        [FakeRef(name="a.App"),
         FakeRef(kind="runtime", name="a.Runtime", metadata=RUNTIME_METADATA),
         FakeRef(kind="runtime", name="a.Runtime.Ext", metadata=EXTENSION_METADATA)],
        {"flathub": FakeRemote()})

    kinds = {n: i.flatpak.kind for n, i in by_name(backend(inst).list_items()).items()}

    assert kinds == {"a.App": FlatpakKind.APP, "a.Runtime": FlatpakKind.RUNTIME,
                     "a.Runtime.Ext": FlatpakKind.EXTENSION}


def test_origin_and_remote_gpg_setting_are_captured():
    inst = FakeInstallation(
        [FakeRef(name="a.One", origin="flathub"), FakeRef(name="a.Two", origin="sideload")],
        {"flathub": FakeRemote(True), "sideload": FakeRemote(False, url="https://x.example/")})

    items = by_name(backend(inst).list_items())

    one, two = items["a.One"].flatpak, items["a.Two"].flatpak
    assert (one.origin, one.remote_gpg_verify) == ("flathub", True)
    assert one.origin_url == "https://dl.flathub.org/repo/"
    assert (two.origin, two.remote_gpg_verify) == ("sideload", False)


def test_a_removed_remote_leaves_gpg_unknown():
    inst = FakeInstallation([FakeRef(origin="gone")], {})

    (item,) = backend(inst).list_items()

    assert item.flatpak.remote_gpg_verify is None
    assert item.flatpak.origin == "gone"


def test_sandbox_permissions_are_captured():
    inst = FakeInstallation([FakeRef()], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()
    perms = item.flatpak.permissions

    assert perms.shared == ("network", "ipc")
    assert perms.sockets == ("wayland", "fallback-x11")
    assert perms.devices == ("all",)
    assert perms.filesystems == ("host", "xdg-download:ro")
    assert perms.session_bus == (("org.freedesktop.Flatpak", "talk"),)
    assert perms.system_bus == (("org.freedesktop.login1", "talk"),)


def test_end_of_life_is_captured_or_none():
    inst = FakeInstallation(
        [FakeRef(name="a.Old", eol="no longer maintained"),
         FakeRef(name="a.Moved", eol_rebase="a.New/x86_64/stable"),
         FakeRef(name="a.Fine")],
        {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    assert items["a.Old"].flatpak.end_of_life == "no longer maintained"
    assert items["a.Moved"].flatpak.end_of_life == "a.New/x86_64/stable"
    assert items["a.Fine"].flatpak.end_of_life is None


def write_catalog(root, body):
    """Write the flathub remote's local appstream catalog under a fake installation."""
    catalog = root / "appstream/flathub/x86_64/active"
    catalog.mkdir(parents=True)
    with gzip.open(catalog / "appstream.xml.gz", "wt") as f:
        f.write(f'<components version="0.14">{body}</components>')


def component(app_id, verified):
    return (f'<component type="desktop-application"><id>{app_id}</id><custom>'
            f'<value key="flathub::verification::verified">{verified}</value>'
            f'</custom></component>')


def test_flathub_verified_flag_is_read_from_the_local_catalog(tmp_path):
    write_catalog(tmp_path, component("a.Yes", "true") + component("a.No", "false"))
    inst = FakeInstallation(
        [FakeRef(name="a.Yes"), FakeRef(name="a.No"), FakeRef(name="a.Unlisted")],
        {"flathub": FakeRemote()}, path=tmp_path)

    items = by_name(backend(inst).list_items())

    assert items["a.Yes"].flatpak.flathub_verified is True
    assert items["a.No"].flatpak.flathub_verified is False
    assert items["a.Unlisted"].flatpak.flathub_verified is None


def test_flathub_verified_is_unknown_without_a_local_catalog(tmp_path):
    inst = FakeInstallation([FakeRef()], {"flathub": FakeRemote()}, path=tmp_path)

    (item,) = backend(inst).list_items()

    assert item.flatpak.flathub_verified is None


def test_cancelling_raises():
    inst = FakeInstallation([FakeRef()], {"flathub": FakeRemote()})

    with pytest.raises(ScanCancelled):
        backend(inst).list_items(cancelled=lambda: True)


def test_progress_reaches_total():
    inst = FakeInstallation([FakeRef(name="a.One"), FakeRef(name="a.Two")],
                            {"flathub": FakeRemote()})
    seen = []

    backend(inst).list_items(progress=lambda d, t: seen.append((d, t)))

    assert seen[-1] == (2, 2)


# -- the app's runtime, what depends on what, the app's own appdata, overrides ------------------

def test_an_app_whose_runtime_is_end_of_life_is_flagged():
    runtime = FakeRef(kind="runtime", name="org.freedesktop.Platform", branch="24.08",
                      metadata=RUNTIME_METADATA, eol="Support has ended")
    inst = FakeInstallation([FakeRef(name="a.Old"), runtime], {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    assert items["a.Old"].flatpak.runtime_end_of_life == "Support has ended"
    assert items["a.Old"].flatpak.end_of_life is None  # the app itself is fine
    assert items["org.freedesktop.Platform"].flatpak.runtime_end_of_life is None


def test_runtimes_and_extensions_that_apps_use_are_not_explicitly_installed():
    runtime = FakeRef(kind="runtime", name="org.freedesktop.Platform", branch="24.08", metadata=RUNTIME_METADATA)
    unused = FakeRef(kind="runtime", name="org.other.Platform", branch="1", metadata="[Runtime]\nname=org.other.Platform\n")
    inst = FakeInstallation([FakeRef(name="a.App"), runtime, unused], {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    assert items["a.App"].explicitly_installed is True
    assert items["org.freedesktop.Platform"].explicitly_installed is False  # an app runs on it
    assert items["org.other.Platform"].explicitly_installed is True  # nobody uses it: it was asked for


VERIFIED_APPDATA = ('<component><id>a.Own</id><custom>'
                    '<value key="flathub::verification::verified">{}</value></custom></component>')


def test_the_verified_flag_is_read_from_the_installed_apps_own_appdata_before_the_catalog(tmp_path):
    write_catalog(tmp_path, component("a.Own", "false"))  # the catalog disagrees: the app's own file wins
    inst = FakeInstallation([FakeRef(name="a.Own", appdata=VERIFIED_APPDATA.format("true"))],
                            {"flathub": FakeRemote()}, path=tmp_path)

    (item,) = backend(inst).list_items()

    assert item.flatpak.flathub_verified is True


def test_the_verified_flag_falls_back_to_the_catalog_when_the_appdata_says_nothing(tmp_path):
    write_catalog(tmp_path, component("a.Yes", "true"))
    inst = FakeInstallation([FakeRef(name="a.Yes", appdata="<component><id>a.Yes</id></component>")],
                            {"flathub": FakeRemote()}, path=tmp_path)

    (item,) = backend(inst).list_items()

    assert item.flatpak.flathub_verified is True


def test_permission_overrides_of_the_installation_are_applied(tmp_path):
    (tmp_path / "overrides").mkdir()
    (tmp_path / "overrides/global").write_text("[Context]\nfilesystems=!host;\n")
    (tmp_path / "overrides/org.example.Notes").write_text(
        "[Context]\nsockets=!wayland;x11;\n[Session Bus Policy]\norg.freedesktop.Flatpak=none\n")
    inst = FakeInstallation([FakeRef()], {"flathub": FakeRemote()}, path=tmp_path)

    (item,) = backend(inst).list_items()
    perms = item.flatpak.permissions

    assert perms.sockets == ("fallback-x11", "x11")  # wayland taken away, x11 given
    assert perms.filesystems == ("xdg-download:ro",)  # host taken away
    assert perms.session_bus == ()  # the portal escape is turned off
