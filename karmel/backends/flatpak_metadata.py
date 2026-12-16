"""What the Flatpak backend reads from a ref's own files: sandbox permissions (metadata plus the
installation's overrides), the app's own AppStream Details and the Flathub verified flag (the app's
own AppStream data, then the remote's local catalog)."""

from __future__ import annotations

import gzip
import stat
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from gi.repository import GLib

from karmel.core.model import FlatpakPermissions

VERIFIED_KEY = "flathub::verification::verified"
_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


@dataclass(frozen=True)
class AppStream:
    """The app's own AppStream name and summary, and its Flathub verified flag."""

    name: str = ""
    summary: str = ""
    verified: bool | None = None


def _own_appstream(ref, catalog: dict[str, bool] | None) -> AppStream:
    """The installed app's own AppStream name, summary and verified flag in one parse
    (libflatpak's load_appdata); the catalog fills in the flag when the app's file says
    nothing, and is skipped when None (the helper). Missing or malformed data falls back
    to empty details and a catalog-only flag."""
    try:
        root = ET.fromstring(gzip.decompress(ref.load_appdata().get_data()))
    except (GLib.Error, OSError, EOFError, ET.ParseError, AttributeError, zlib.error):
        return AppStream(verified=None if catalog is None else catalog.get(ref.get_name()))
    component = _component_for(root, ref.get_name())
    name = _untranslated_text(component, "name") if component is not None else ""
    summary = _untranslated_text(component, "summary") if component is not None else ""
    verified = _verified_in(root)
    if catalog is None:
        verified = None
    elif verified is None:
        verified = catalog.get(ref.get_name())
    return AppStream(name, summary, verified)


def _component_for(root, app_id: str):
    wanted = {app_id, f"{app_id}.desktop"}
    for component in root.iter("component"):
        if (component.findtext("id") or "").strip() in wanted:
            return component
    return None


def _untranslated_text(component, tag: str) -> str:
    for child in component.findall(tag):
        if child.get(_XML_LANG) is not None:
            continue
        if text := (child.text or "").strip():
            return text
    return ""


def _verified_in(root) -> bool | None:
    for value in root.iter("value"):
        if value.get("key") == VERIFIED_KEY:
            return (value.text or "").strip() == "true"
    return None


def _deployment_details(ref) -> tuple[datetime | None, str]:
    """The deployment directory's modification time ("Installed or updated"), in UTC, and the
    deployment's local AppStream icon path (128x128 preferred, then 64x64); either is empty
    when the directory or file cannot be read."""
    try:
        raw = ref.get_deploy_dir()
    except (GLib.Error, OSError, TypeError, AttributeError):
        return None, ""
    if not raw:
        return None, ""
    deploy = Path(raw)
    try:
        installed_date = datetime.fromtimestamp(deploy.stat().st_mtime, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        installed_date = None
    icons = deploy / "files/share/app-info/icons/flatpak"
    for size in ("128x128", "64x64"):
        icon = icons / size / f"{ref.get_name()}.png"
        try:
            if stat.S_ISREG(icon.lstat().st_mode):
                return installed_date, str(icon)
        except OSError:
            continue
    return installed_date, ""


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
