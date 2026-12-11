"""What the Flatpak backend reads from a ref's own files: sandbox permissions (metadata plus the
installation's overrides), the Flathub verified flag (the app's own AppStream data, then the remote's
local catalog)."""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from pathlib import Path

from gi.repository import GLib

from karmel.core.model import FlatpakPermissions

VERIFIED_KEY = "flathub::verification::verified"


def _own_verified(ref, catalog: dict[str, bool]) -> bool | None:
    """The Flathub verified flag: from the installed app's own AppStream file (libflatpak's
    load_appdata), else from the remote's local catalog; None when neither says."""
    try:
        flag = _verified_in(gzip.decompress(ref.load_appdata().get_data()))
    except (GLib.Error, OSError, ET.ParseError, AttributeError):
        flag = None
    return flag if flag is not None else catalog.get(ref.get_name())


def _verified_in(xml: bytes) -> bool | None:
    for value in ET.fromstring(xml).iter("value"):
        if value.get("key") == VERIFIED_KEY:
            return (value.text or "").strip() == "true"
    return None


def _override_files(inst, ref) -> list[Path]:
    """The installation's permission overrides for this ref: the global one, then the app's own.
    ponytail: libflatpak has no API for overrides, so the files are read directly; the user's own overrides
    (~/.local/share/flatpak/overrides), which also apply to system apps, are not."""
    base = inst.get_path().get_path()
    if not base or ref.get_kind().value_nick != "app":
        return []
    return [Path(base) / "overrides" / name for name in ("global", ref.get_name())]


def _read_metadata(ref, overrides: list[Path] = ()) -> tuple[FlatpakPermissions, bool]:
    """Sandbox permissions (the ref's metadata, then each override file on top) and whether the ref
    extends another."""
    keyfile = GLib.KeyFile()
    try:
        keyfile.load_from_bytes(ref.load_metadata(), GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return FlatpakPermissions(), False
    layers = []
    for path in overrides:
        layer = GLib.KeyFile()
        try:
            layer.load_from_file(str(path), GLib.KeyFileFlags.NONE)
        except GLib.Error:  # no such override
            continue
        layers.append(layer)

    def listed(source, group: str, key: str) -> tuple[str, ...]:
        try:
            return tuple(source.get_string_list(group, key))
        except GLib.Error:
            return ()

    def values(group: str, key: str) -> tuple[str, ...]:
        found = list(listed(keyfile, group, key))
        for layer in layers:  # "!x" takes x away (a filesystem by its path, whatever the :ro/:rw), else adds it
            for value in listed(layer, group, key):
                if value.startswith("!"):
                    found = [v for v in found if v.split(":")[0] != value[1:].split(":")[0]]
                elif value not in found:
                    found.append(value)
        return tuple(found)

    def bus(group: str) -> tuple[tuple[str, str], ...]:
        policy: dict[str, str] = {}
        for source in (keyfile, *layers):
            try:
                names = source.get_keys(group)[0]
            except GLib.Error:
                continue
            policy.update((n, source.get_string(group, n)) for n in names)
        return tuple((n, p) for n, p in policy.items() if p != "none")  # "none": no access at all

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
