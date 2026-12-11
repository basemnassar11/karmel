"""Snap Source backend, reading the snapd REST API over its Unix socket as a normal user."""

from __future__ import annotations

import http.client
import json
import re
import socket
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from karmel.backends.base import (
    CancelledFn, ProgressFn, ScanCancelled, SimulationCancelled, SourceBackend,
)
from karmel.core.model import (
    CleanupEntry, InstalledItem, ShippedPrivileges, Simulation, SnapFacts, Source,
)
from karmel.core.reinstall import Offer
from karmel.i18n import _

SNAPD_SOCKET = "/run/snapd.socket"


class SnapdRefused(OSError):
    """snapd answered a read with an error; `kind` is its own name for it (snap-not-found...)."""

    def __init__(self, message: str, kind: str = ""):
        super().__init__(message)
        self.kind = kind


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float = 10):
        super().__init__("localhost", timeout=timeout)
        self._path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class SnapBackend(SourceBackend):
    source = Source.SNAP

    def __init__(self, socket_path: str | Path = SNAPD_SOCKET, snap_root: str | Path = "/snap"):
        # Tests pass the socket of a fake snapd, and a folder standing in for /snap.
        self._socket = Path(socket_path)
        self._snap_root = Path(snap_root)

    def is_available(self) -> bool:
        try:
            self._get("/v2/snaps?snaps=snapd")
        except (OSError, ValueError):  # no socket, refused, or not snapd speaking
            return False
        return True

    def _get(self, path: str):
        conn = _UnixConnection(self._socket)
        try:
            conn.request("GET", path)
            body = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        if body.get("type") == "error":
            raise SnapdRefused(body["result"].get("message", "snapd error"), body["result"].get("kind", ""))
        return body["result"]

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        snaps = self._get("/v2/snaps")
        interfaces: dict[str, set[str]] = {}
        for link in self._get("/v2/connections").get("established", []):
            interfaces.setdefault(link["plug"]["snap"], set()).add(link["interface"])
        items = []
        for done, snap in enumerate(snaps):
            if cancelled and cancelled():
                raise ScanCancelled
            items.append(_item(snap, tuple(sorted(interfaces.get(snap["name"], ()))), self._snap_root))
            if progress:
                progress(done + 1, len(snaps))
        return items

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None):
        """snapd keeps no orphans for us to list: it removes one snap and all its revisions.

        ponytail: a base or runtime snapd drops because nothing else needs it is not listed.
        """
        if cancelled and cancelled():
            raise SimulationCancelled
        revisions = self._get("/v2/snaps?select=all")
        mine = [s for s in revisions if s["name"] == item.name]
        if progress:
            progress(1, 1)
        return Simulation(
            space_freed=sum(s.get("installed-size", 0) for s in mine),
            used_by=self._content_consumers(item.name),
            old_revisions=self.old_revisions(item.name),
        )

    def old_revisions(self, besides: str | set[str] | frozenset[str] | None = None) -> tuple[CleanupEntry, ...]:
        """The Snap Cleanup Step's candidates: disabled revisions of every snap not in `besides`.
        An active (current) revision is never listed."""
        excluded = {besides} if isinstance(besides, str) else (set(besides) if besides else set())
        old = sorted((s for s in self._get("/v2/snaps?select=all")
                      if s["status"] != "active" and s["name"] not in excluded),
                     key=lambda s: (s["name"], len(s["revision"]), s["revision"]))
        return tuple(CleanupEntry(s["name"], s.get("installed-size", 0),
                                  _("Revision {rev}").format(rev=s["revision"]), s["revision"])
                     for s in old)

    def _content_consumers(self, name: str) -> tuple[str, ...]:
        """Other snaps connected to a content slot this snap provides."""
        links = self._get("/v2/connections").get("established", [])
        return tuple(sorted({
            link["plug"]["snap"] for link in links
            if link["interface"] == "content" and link["slot"]["snap"] == name
            and link["plug"]["snap"] != name
        }))

    def execute(self, item: InstalledItem):
        raise NotImplementedError("Snap execution arrives with the Removal ticket")

    def offer(self, item: str, details=None) -> Offer:
        """What the Snap Store offers for a removed snap in the channel it tracked, and the
        backup snapshot snapd still holds. Reads only (snapd's find asks the store)."""
        details = details or {}
        if self._get(f"/v2/snaps?snaps={item}"):
            return Offer(installed=True)
        channel = normal_channel(str(details.get("channel", "")))
        try:
            found = [s for s in self._get(f"/v2/find?name={item}") if s["name"] == item]
        except SnapdRefused as error:
            if error.kind != "snap-not-found":
                return Offer(problem=_("The Snap Store did not answer: {why}").format(why=error))
            found = []
        offer = Offer(where=channel, snapshot=self._snapshot(item))
        info = found[0].get("channels", {}).get(channel) if found else None
        if info is None:
            return offer
        offer = replace(offer, offered=True, version=info["version"], build=info["version"])
        recorded = details.get("confinement", info["confinement"])
        if info["confinement"] != recorded:
            return replace(offer, problem=_(
                "It is now offered with {new} confinement instead of {old}, so Karmel will not reinstall it.").format(
                new=info["confinement"], old=recorded))
        return offer

    def _snapshot(self, name: str) -> int:
        """The newest snapshot set snapd still has of this snap; 0 for none."""
        sets = [s["id"] for s in self._get("/v2/snapshots") if any(x["snap"] == name for x in s["snapshots"])]
        return max(sets, default=0)


def normal_channel(channel: str) -> str:
    """snapd's own spelling of a channel: "stable" is "latest/stable"; unknown means stable."""
    channel = channel or "stable"
    return channel if "/" in channel else f"latest/{channel}"


def _item(snap: dict, interfaces: tuple[str, ...], snap_root: Path) -> InstalledItem:
    launcher = any("desktop-file" in app for app in snap.get("apps", []))
    publisher = snap.get("publisher") or {}
    return InstalledItem(
        name=snap["name"],
        version=snap["version"],
        source=Source.SNAP,
        installed_size=snap.get("installed-size", 0),
        # Bases, runtimes and content snaps arrive as dependencies; only app snaps with apps are chosen.
        explicitly_installed=snap["type"] == "app" and bool(snap.get("apps")),
        has_visible_launcher=launcher,
        description=snap.get("description", ""),
        installed_date=_parse_date(snap.get("install-date")),
        icon=_icon_file(snap_root, snap["name"]),
        revision=snap["revision"],
        channel=snap.get("tracking-channel") or snap.get("channel", ""),
        snap=SnapFacts(
            snap_type=snap["type"],
            base=snap.get("base", ""),
            confinement=snap.get("confinement", ""),
            devmode=snap.get("devmode", False),
            publisher_validation=publisher.get("validation", ""),
            store_signed="id" in snap and bool(publisher),
            connected_interfaces=interfaces,
        ),
        privileges=ShippedPrivileges(root_services=tuple(
            f"snap.{snap['name']}.{app['name']}.service" for app in snap.get("apps", [])
            # ponytail: snapd runs system daemons as root; daemon-scope "user" ones are not.
            if app.get("daemon") and app.get("daemon-scope", "system") == "system"
        )),
    )


def _icon_file(snap_root: Path, name: str) -> str:
    """The snap's own icon, a file on disk (snapd's "icon" field is a path of its REST API, not one);
    "" when the snap ships none."""
    for extension in ("svg", "png"):
        icon = snap_root / name / "current/meta/gui" / f"icon.{extension}"
        if icon.is_file():
            return str(icon)
    return ""


def _parse_date(text: str | None) -> datetime | None:
    if not text:
        return None
    # snapd writes nanoseconds; older Pythons accept at most 6 fraction digits.
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text))
