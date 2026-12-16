import gzip
import os
import sys
from datetime import datetime, timezone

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


def appdata(app_id="a.Own", name="Own App", summary="Useful summary", extra="", wrapper=""):
    component = (f'<component type="desktop-application"><id>{app_id}</id>'
                 f'<name>{name}</name><summary>{summary}</summary>{extra}</component>')
    return f"<components>{wrapper}{component}</components>" if wrapper else component


def test_appstream_name_and_summary_are_read_from_the_installed_refs_own_appdata():
    ref = FakeRef(name="a.Own", appdata=appdata("a.Own.desktop", "Own App", "Makes notes"))
    inst = FakeInstallation([ref], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert item.name == "a.Own"  # the app ID stays the identity
    assert item.display_name == "Own App"
    assert item.description == "Makes notes"


def test_appstream_uses_the_component_whose_id_matches_the_app():
    other = ('<component type="desktop-application"><id>other.App</id>'
             '<name>Wrong</name><summary>Wrong summary</summary></component>')
    ref = FakeRef(name="a.App", appdata=appdata("a.App", "Right", "Right summary", wrapper=other))
    inst = FakeInstallation([ref], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert item.display_name == "Right" and item.description == "Right summary"


def test_appstream_reads_direct_untranslated_children_only():
    xml = ('<component type="desktop-application"><id>a.Calc.desktop</id>'
           '<developer><name>Wrong Developer</name></developer>'
           '<name xml:lang="de">Rechner</name><name/><name>Calculator</name>'
           '<summary xml:lang="de">Rechnen</summary><summary/><summary>Do maths</summary></component>')
    inst = FakeInstallation([FakeRef(name="a.Calc", appdata=xml)], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert (item.display_name, item.description) == ("Calculator", "Do maths")


def test_runtimes_and_extensions_keep_their_app_ids_even_with_appstream_metadata():
    runtime = FakeRef(kind="runtime", name="org.freedesktop.Platform", metadata=RUNTIME_METADATA,
                      appdata=appdata("org.freedesktop.Platform", "Platform", "Runtime summary"))
    extension = FakeRef(kind="runtime", name="org.gnome.Platform.GL", metadata=EXTENSION_METADATA,
                        appdata=appdata("org.gnome.Platform.GL", "GL", "Extension summary"))
    inst = FakeInstallation([runtime, extension], {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    for app_id in ("org.freedesktop.Platform", "org.gnome.Platform.GL"):
        assert (items[app_id].display_name, items[app_id].description) == ("", "")


def test_localized_only_or_nested_appstream_names_fall_back_to_the_app_id():
    localized = ('<component><id>a.Calc</id><name xml:lang="de">Rechner</name>'
                 '<summary xml:lang="de">Rechnen</summary></component>')
    nested = '<component><id>a.Calc</id><developer><name>Dev Only</name></developer></component>'
    inst = FakeInstallation(
        [FakeRef(name="a.Calc", appdata=localized), FakeRef(name="a.Other", appdata=nested)],
        {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    assert (items["a.Calc"].display_name, items["a.Calc"].description) == ("", "")
    assert (items["a.Other"].display_name, items["a.Other"].description) == ("", "")


def test_missing_or_malformed_appdata_falls_back_quietly():
    class BadGzip(FakeRef):
        def load_appdata(self):
            from gi.repository import GLib
            return GLib.Bytes.new(b"not gzip")

    malformed = FakeRef(name="a.Malformed", appdata="<component><id>a.Malformed")
    runtime = FakeRef(kind="runtime", name="a.Runtime", metadata=RUNTIME_METADATA)
    inst = FakeInstallation(
        [FakeRef(name="a.Missing"), malformed, BadGzip(name="a.BadGzip"), runtime],
        {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    for app_id in ("a.Missing", "a.Malformed", "a.BadGzip", "a.Runtime"):
        assert (items[app_id].display_name, items[app_id].description) == ("", "")


def test_appstream_parse_is_shared_with_the_flathub_verified_flag():
    calls = []

    class CountingRef(FakeRef):
        def load_appdata(self):
            calls.append(self.get_name())
            return super().load_appdata()

    xml = ('<component><id>a.Own</id><name>Own App</name><summary>Summary</summary><custom>'
           '<value key="flathub::verification::verified">true</value></custom></component>')
    inst = FakeInstallation([CountingRef(name="a.Own", appdata=xml)], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert calls == ["a.Own"]
    assert (item.display_name, item.description, item.flatpak.flathub_verified) == (
        "Own App", "Summary", True)


def test_helper_path_reads_appstream_name_and_summary_without_catalogs():
    inst = FakeInstallation(
        [FakeRef(name="a.Own", appdata=appdata("a.Own", "Own App", "Makes notes"))],
        {"flathub": FakeRemote()})
    helper_backend = FlatpakBackend(lambda: [inst], read_catalogs=False)

    (item,) = helper_backend.list_items()

    assert (item.display_name, item.description) == ("Own App", "Makes notes")
    assert item.flatpak.flathub_verified is None  # the helper still skips the catalog and verified flag


def test_installed_date_comes_from_the_deployment_directories_mtime(tmp_path):
    deploy = tmp_path / "app/org.example.Notes/x86_64/stable/commit-1"
    deploy.mkdir(parents=True)
    when = datetime(2025, 4, 5, 6, 7, tzinfo=timezone.utc)
    os.utime(deploy, (when.timestamp(), when.timestamp()))
    inst = FakeInstallation([FakeRef(name="org.example.Notes", deploy_dir=deploy)],
                            {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert item.installed_date == when
    assert item.installed_date.tzinfo is timezone.utc


def test_an_unreadable_or_missing_deployment_directory_leaves_date_and_icon_unset(tmp_path):
    missing = tmp_path / "gone"
    inst = FakeInstallation(
        [FakeRef(name="a.MissingDir", deploy_dir=missing), FakeRef(name="a.NoDir")],
        {"flathub": FakeRemote()})

    items = by_name(backend(inst).list_items())

    for item in items.values():
        assert (item.installed_date, item.icon) == (None, "")


def test_local_appstream_icon_prefers_128_then_64_and_skips_non_files(tmp_path):
    deploy = tmp_path / "deploy"
    icons = deploy / "files/share/app-info/icons/flatpak"
    (icons / "64x64").mkdir(parents=True)
    (icons / "64x64/a.App.png").write_bytes(b"png")
    inst = FakeInstallation([FakeRef(name="a.App", deploy_dir=deploy)], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()
    assert item.icon == str(icons / "64x64/a.App.png")

    (icons / "128x128/a.App.png").mkdir(parents=True)  # a directory is not an icon file
    (item,) = backend(inst).list_items()
    assert item.icon == str(icons / "64x64/a.App.png")

    (icons / "128x128/a.App.png").rmdir()
    os.symlink(icons / "64x64/a.App.png", icons / "128x128/a.App.png")  # a symlink is not a regular file
    (item,) = backend(inst).list_items()
    assert item.icon == str(icons / "64x64/a.App.png")

    (icons / "128x128/a.App.png").unlink()
    (icons / "128x128/a.App.png").write_bytes(b"png")
    (item,) = backend(inst).list_items()
    assert item.icon == str(icons / "128x128/a.App.png")


def test_a_deployment_without_a_local_icon_leaves_icon_unset(tmp_path):
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    inst = FakeInstallation([FakeRef(name="a.App", deploy_dir=deploy)], {"flathub": FakeRemote()})

    (item,) = backend(inst).list_items()

    assert item.icon == ""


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
