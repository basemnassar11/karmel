"""Flatpak Source backend, reading the system and user installations through libflatpak."""

from __future__ import annotations

import gzip
import os
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib

from karmel.backends.base import CancelledFn, ProgressFn, ScanCancelled, SourceBackend
from karmel.core.model import (
    CleanupStep, FlatpakFacts, FlatpakKind, FlatpakPermissions, InstalledItem, RemovalMode,
    Simulation, Source,
)
from karmel.i18n import _

VERIFIED_KEY = "flathub::verification::verified"


def load_installations() -> list:
    """The existing system and user installations; [] without libflatpak.

    ponytail: needs gir1.2-flatpak-1.0. Without it (or with no installation
    directory on disk) the Source is simply unavailable.
    """
    try:
        import gi

        gi.require_version("Flatpak", "1.0")
        from gi.repository import Flatpak
    except (ImportError, ValueError):
        return []
    found = []
    try:
        found += Flatpak.get_system_installations()
        found.append(Flatpak.Installation.new_user())
    except GLib.Error:
        pass
    return [i for i in found if os.path.isdir(i.get_path().get_path() or "")]


class FlatpakBackend(SourceBackend):
    source = Source.FLATPAK

    def __init__(self, installations: Callable[[], list] = load_installations):
        # Tests pass fakes shaped like Flatpak.Installation.
        self._installations = installations

    def is_available(self) -> bool:
        return bool(self._installations())

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        work = [(inst, ref) for inst in self._installations()
                for ref in inst.list_installed_refs()]
        catalogs: dict[tuple, dict[str, bool]] = {}
        items = []
        for done, (inst, ref) in enumerate(work):
            if cancelled and cancelled():
                raise ScanCancelled
            items.append(self._item(inst, ref, catalogs))
            if progress:
                progress(done + 1, len(work))
        return items

    def _item(self, inst, ref, catalogs) -> InstalledItem:
        perms, is_extension = _read_metadata(ref)
        kind = (FlatpakKind.APP if ref.get_kind().value_nick == "app"
                else FlatpakKind.EXTENSION if is_extension else FlatpakKind.RUNTIME)
        origin = ref.get_origin()
        try:
            remote = inst.get_remote_by_name(origin)
            gpg_verify, url = remote.get_gpg_verify(), remote.get_url()
        except GLib.Error:  # the remote was removed after install
            gpg_verify, url = None, None
        key = (inst.get_path().get_path(), origin, ref.get_arch())
        if key not in catalogs:
            catalogs[key] = _read_catalog(*key)
        facts = FlatpakFacts(
            ref=ref.format_ref(),
            kind=kind,
            per_user=inst.get_is_user(),
            origin=origin,
            origin_url=url,
            remote_gpg_verify=gpg_verify,
            permissions=perms,
            end_of_life=ref.get_eol() or ref.get_eol_rebase(),
            flathub_verified=catalogs[key].get(ref.get_name()),
            from_bundle=gpg_verify is not None and not url,
        )
        return InstalledItem(
            name=ref.get_name(),
            version=ref.get_appdata_version() or ref.get_branch(),
            source=Source.FLATPAK,
            installed_size=ref.get_installed_size(),
            explicitly_installed=True,  # ponytail: libflatpak does not tell runtimes pulled in as dependencies
            flatpak=facts,
        )

    def simulate(self, item, mode: RemovalMode, keep=frozenset(), progress=None, cancelled=None):
        """Flatpak removal is a plain uninstall: the mode and `keep` change nothing here."""
        inst, ref = self._find(item)
        catalogs: dict[tuple, dict[str, bool]] = {}
        users = [self._item(inst, r, catalogs) for r in _apps_using(inst, ref)]
        return Simulation(
            space_freed=item.installed_size, in_use_by=tuple(users),
            cleanup_steps=self._cleanup_steps(inst, ref, catalogs))

    def _cleanup_steps(self, inst, removed, catalogs) -> tuple[CleanupStep, ...]:
        """Unused refs in the removed ref's own installation, as if it were already gone."""
        options = GLib.Variant("a{sv}", {"exclude-refs": GLib.Variant("as", [removed.format_ref()])})
        unused = [self._item(inst, r, catalogs)
                  for r in inst.list_unused_refs_with_options(None, None, options)]
        if not unused:
            return ()
        return (CleanupStep(_("Remove unused runtimes"), tuple(unused),
                            sum(i.installed_size for i in unused)),)

    def _find(self, item: InstalledItem):
        """The installation and ref behind a Flatpak item."""
        facts = item.flatpak
        for inst in self._installations():
            if inst.get_is_user() == facts.per_user:
                for ref in inst.list_installed_refs():
                    if ref.format_ref() == facts.ref:
                        return inst, ref
        raise LookupError(f"{facts.ref} is not installed")

    def execute(self, item: InstalledItem):
        raise NotImplementedError("Flatpak execution arrives with the Removal ticket")


def _needs(ref) -> set[str]:
    """Refs a ref's metadata names: an app's runtime and sdk, or what an extension extends."""
    keyfile = GLib.KeyFile()
    try:
        keyfile.load_from_bytes(ref.load_metadata(), GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return set()
    found = set()
    for group, key, prefix in (("Application", "runtime", "runtime/"),
                               ("Application", "sdk", "runtime/"), ("ExtensionOf", "ref", "")):
        try:
            found.add(prefix + keyfile.get_string(group, key))
        except GLib.Error:
            pass
    return found


def _apps_using(inst, ref) -> list:
    """Installed apps in the same installation that run on this runtime.

    An extension counts as used by whatever uses the ref it extends.
    ponytail: one level only; an extension of an extension is not followed.
    """
    if ref.get_kind().value_nick == "app":
        return []
    wanted = {ref.format_ref()} | _needs(ref)
    return [r for r in inst.list_installed_refs()
            if r.get_kind().value_nick == "app"
            and (r.format_ref() in wanted or wanted & _needs(r))]


def _read_metadata(ref) -> tuple[FlatpakPermissions, bool]:
    """Sandbox permissions and whether the ref extends another, from its metadata file.

    ponytail: the ref's own metadata only; user and system overrides are not applied.
    """
    keyfile = GLib.KeyFile()
    try:
        keyfile.load_from_bytes(ref.load_metadata(), GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return FlatpakPermissions(), False

    def values(group: str, key: str) -> tuple[str, ...]:
        try:
            return tuple(keyfile.get_string_list(group, key))
        except GLib.Error:
            return ()

    def bus(group: str) -> tuple[tuple[str, str], ...]:
        try:
            names = keyfile.get_keys(group)[0]
        except GLib.Error:
            return ()
        return tuple((n, keyfile.get_string(group, n)) for n in names)

    perms = FlatpakPermissions(
        shared=values("Context", "shared"),
        sockets=values("Context", "sockets"),
        devices=values("Context", "devices"),
        filesystems=values("Context", "filesystems"),
        features=values("Context", "features"),
        session_bus=bus("Session Bus Policy"),
        system_bus=bus("System Bus Policy"),
    )
    return perms, keyfile.has_group("ExtensionOf")


def _read_catalog(install_path: str | None, origin: str, arch: str) -> dict[str, bool]:
    """App id -> Flathub verified flag, from the remote's local appstream catalog.

    Empty when the catalog is not on disk (never fetched, or not a Flathub-style remote).
    """
    if not install_path:
        return {}
    catalog = Path(install_path) / "appstream" / origin / arch / "active" / "appstream.xml.gz"
    if not catalog.is_file():
        return {}
    flags: dict[str, bool] = {}
    with gzip.open(catalog) as f:
        for _event, el in ET.iterparse(f):  # streamed: catalogs run to tens of MB
            if el.tag != "component":
                continue
            app_id = (el.findtext("id") or "").removesuffix(".desktop")
            for value in el.iterfind("custom/value"):
                if value.get("key") == VERIFIED_KEY:
                    flags[app_id] = (value.text or "").strip() == "true"
            el.clear()
    return flags
