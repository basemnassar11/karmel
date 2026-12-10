"""Snap Source backend, reading the snapd REST API over its Unix socket as a normal user."""

from __future__ import annotations

import http.client
import json
import re
import socket
from datetime import datetime
from pathlib import Path

from karmel.backends.base import (
    CancelledFn, ProgressFn, ScanCancelled, SimulationCancelled, SourceBackend,
)
from karmel.core.model import (
    CleanupEntry, CleanupStep, InstalledItem, ShippedPrivileges, Simulation, SnapFacts, Source,
)
from karmel.i18n import _

SNAPD_SOCKET = "/run/snapd.socket"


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

    def __init__(self, socket_path: str | Path = SNAPD_SOCKET):
        # Tests pass the socket of a fake snapd.
        self._socket = Path(socket_path)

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
            raise OSError(body["result"].get("message", "snapd error"))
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
            items.append(_item(snap, tuple(sorted(interfaces.get(snap["name"], ())))))
            if progress:
                progress(done + 1, len(snaps))
        return items

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None):
        """snapd keeps no orphans for us to list: it removes one snap and all its revisions.

        ponytail: a base or runtime snapd drops because nothing else needs it is not listed.
        """
        if cancelled and cancelled():
            raise SimulationCancelled
        revisions = [s for s in self._get("/v2/snaps?select=all") if s["name"] == item.name]
        if progress:
            progress(1, 1)
        return Simulation(
            space_freed=sum(s.get("installed-size", 0) for s in revisions),
            used_by=self._content_consumers(item.name),
        )

    def _content_consumers(self, name: str) -> tuple[str, ...]:
        """Other snaps connected to a content slot this snap provides."""
        links = self._get("/v2/connections").get("established", [])
        return tuple(sorted({
            link["plug"]["snap"] for link in links
            if link["interface"] == "content" and link["slot"]["snap"] == name
            and link["plug"]["snap"] != name
        }))

    def cleanup_steps(self, item: InstalledItem) -> tuple[CleanupStep, ...]:
        """Old disabled revisions of the other snaps; the active revision is never listed."""
        old = [s for s in self._get("/v2/snaps?select=all")
               if s["status"] != "active" and s["name"] != item.name]
        if not old:
            return ()
        old.sort(key=lambda s: (s["name"], len(s["revision"]), s["revision"]))
        return (CleanupStep(
            title=_("Old versions of other snaps"),
            entries=tuple(CleanupEntry(
                s["name"], _("Revision {rev}").format(rev=s["revision"]), s.get("installed-size", 0))
                for s in old),
            warning=_("Those snaps cannot roll back to an earlier version afterwards."),
        ),)

    def execute(self, item: InstalledItem):
        raise NotImplementedError("Snap execution arrives with the Removal ticket")


def _item(snap: dict, interfaces: tuple[str, ...]) -> InstalledItem:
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
        icon=snap.get("icon", ""),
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


def _parse_date(text: str | None) -> datetime | None:
    if not text:
        return None
    # snapd writes nanoseconds; older Pythons accept at most 6 fraction digits.
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text))
