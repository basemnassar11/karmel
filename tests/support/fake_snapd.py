"""A fake snapd on a real Unix socket in a temp dir: the read API, plus the POSTs a Removal sends.

Tests never talk to the real snapd. A POST that removes a snap (or one revision) changes
this fake's state and starts an async change that the caller polls; see FakeSnapd.post.
"""

from __future__ import annotations

import json
import re
import socketserver
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route, _, query = self.path.partition("?")
        fake = self.server.fake
        if match := re.fullmatch(r"/v2/changes/(\w+)", route):
            return self._send(fake.change(match.group(1)))
        results = dict(fake.routes)
        if "select=all" in query.split("&"):  # every revision, not just the active ones
            results["/v2/snaps"] = fake.snaps + fake.old_revisions
        if route == "/v2/find":
            return self._send(fake.find(parse_qs(query).get("name", [""])[0]))
        if route == "/v2/snaps" and (names := parse_qs(query).get("snaps")):  # filter by name
            results["/v2/snaps"] = [s for s in results["/v2/snaps"] if s["name"] in names[0].split(",")]
        if route in results:
            body = {"type": "sync", "status-code": 200, "status": "OK", "result": results[route]}
        else:
            body = {"type": "error", "status-code": 404, "result": {"message": "not found"}}
        self._send(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._send(self.server.fake.post(self.path.partition("?")[0], request))

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(body["status-code"])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("fake-snapd", 0)  # BaseHTTPRequestHandler wants a (host, port)


class FakeSnapd:
    """Describe a machine with add_snap() and connect(), then start() and use .socket."""

    def __init__(self, directory: Path):
        self.socket = directory / "snapd.socket"
        self.snaps: list[dict] = []
        self.old_revisions: list[dict] = []  # disabled revisions, shown by select=all only
        self.established: list[dict] = []
        self.routes: dict = {}
        self._server = None
        # What POSTs did, for tests to assert on.
        self.posts: list[tuple[str, dict]] = []  # (route, JSON body) of every POST received
        self.snapshots: list[str] = []  # snaps snapd took a backup snapshot of when removing them
        self.snapshot_sets: list[dict] = []  # snapd's snapshot sets (GET /v2/snapshots)
        self.restores: list[tuple[int, list]] = []  # (set id, snap names) of every restore asked for
        self.store: dict[str, dict] = {}  # what the Snap Store offers: name -> {"channels": {channel: info}}
        self.changes: dict[str, dict] = {}
        # Behaviour a test can switch on.
        self.polls_until_done = 1  # polls of a change that answer "Doing" before it is Done
        self.busy = False  # another change is running: every POST is refused as a conflict
        self.fail = None  # fail(route, body) -> message: the change ends in Error, nothing changes
        self.ignores_removal = False  # the change says Done but nothing was removed
        self.store_down = False  # the store cannot be reached: find answers with an error

    def add_snap(self, name, *, type="app", launcher=False, validation="verified",
                 confinement="strict", channel="latest/stable", devmode=False,
                 signed=True, **extra):
        snap = {
            "id": f"{name}-id", "name": name, "title": name.title(), "summary": f"{name} summary",
            "description": f"The {name} snap.", "version": "1.0", "revision": "42",
            "status": "active", "type": type, "confinement": confinement, "devmode": devmode,
            "channel": channel, "tracking-channel": channel, "installed-size": 1000,
            "install-date": "2026-11-20T21:10:52.287867435+03:00",
            "icon": f"/v2/icons/{name}/icon", "base": "core22",
            "publisher": {"id": "pub-id", "username": "pub", "validation": validation},
            "apps": [{"snap": name, "name": name}] if launcher else [],
        }
        if launcher:
            snap["apps"][0]["desktop-file"] = f"/var/lib/snapd/desktop/applications/{name}.desktop"
        if not signed:
            del snap["id"], snap["publisher"]
            snap["revision"] = "x1"
        snap.update(extra)
        self.snaps.append(snap)

    def add_old_revision(self, name, revision, size=1000):
        """A disabled earlier revision of an added snap (snapd status "installed")."""
        active = next(s for s in self.snaps if s["name"] == name)
        self.old_revisions.append(
            {**active, "revision": revision, "status": "installed", "installed-size": size})

    def add_store_snap(self, name, version="2.0", channel="latest/stable", confinement="strict"):
        """The Snap Store offers this snap (in this channel) at this version; find and install see it."""
        entry = self.store.setdefault(name, {"name": name, "channels": {}})
        entry["channels"][channel] = {"version": version, "revision": "99", "confinement": confinement}

    def add_snapshot(self, name):
        """snapd holds a backup snapshot of this snap, as a new set. Returns the set id."""
        set_id = len(self.snapshot_sets) + 1
        self.snapshot_sets.append({"id": set_id, "snapshots": [{"set": set_id, "snap": name, "auto": True}]})
        return set_id

    def find(self, name):
        """GET /v2/find?name=...: what the store offers, or snapd's errors."""
        if self.store_down:
            return _error(500, "network-timeout", "cannot reach the store")
        if name not in self.store:
            return _error(404, "snap-not-found", f'snap "{name}" not found')
        return {"type": "sync", "status-code": 200, "status": "OK", "result": [self.store[name]]}

    def connect(self, plug_snap, interface, slot_snap="snapd"):
        self.established.append({
            "slot": {"snap": slot_snap, "slot": interface},
            "plug": {"snap": plug_snap, "plug": interface},
            "interface": interface,
        })

    def post(self, route, body):
        """snapd's POST /v2/snaps/<name> {"action": "remove", "purge"?, "revision"?}: async."""
        self.posts.append((route, body))
        if route == "/v2/snapshots":
            return self._restore(body)
        name = route.removeprefix("/v2/snaps/")
        if body.get("action") == "install":
            return self._install(name, body)
        if self.busy:
            return _error(409, "snap-change-conflict", f'snap "{name}" has a change in progress')
        active = next((s for s in self.snaps if s["name"] == name), None)
        if active is None:
            return _error(404, "snap-not-found", "snap not installed")
        if body.get("action") != "remove":
            return _error(400, "bad-request", "unsupported action")
        revision = body.get("revision")
        old = [s for s in self.old_revisions if s["name"] == name and s["revision"] == revision]
        if revision is not None and not old:  # the active revision, or none at all
            return _error(400, "bad-request", f'cannot remove active revision {revision} of snap "{name}"')
        message = self.fail(route, body) if self.fail else None
        if not message and not self.ignores_removal:
            if revision is None:
                self.snaps.remove(active)
                self.old_revisions[:] = [s for s in self.old_revisions if s["name"] != name]
                if not body.get("purge"):
                    self.snapshots.append(name)  # snapd's automatic backup
                    self.add_snapshot(name)
            else:
                self.old_revisions.remove(old[0])
        return self._start_change(message)

    def _install(self, name, body):
        """snapd's install: only a snap the store offers in the asked channel, async like the rest."""
        if self.busy:
            return _error(409, "snap-change-conflict", f'snap "{name}" has a change in progress')
        offered = self.store.get(name, {"channels": {}})["channels"].get(body.get("channel"))
        if offered is None:
            return _error(404, "snap-not-found", f'snap "{name}" not found in that channel')
        if offered["confinement"] == "classic" and not body.get("classic"):
            return _error(400, "snap-needs-classic", f'snap "{name}" requires classic confinement')
        message = self.fail("/v2/snaps/" + name, body) if self.fail else None
        if not message and not self.ignores_removal:
            self.add_snap(name, version=offered["version"], channel=body["channel"],
                          confinement=offered["confinement"], devmode=bool(body.get("devmode")))
        return self._start_change(message)

    def _restore(self, body):
        """snapd's restore of a snapshot set: the set must exist and hold the snaps asked for."""
        sets = {s["id"]: s for s in self.snapshot_sets}
        held = {x["snap"] for x in sets.get(body.get("set"), {"snapshots": []})["snapshots"]}
        if body.get("action") != "restore" or not held or not set(body.get("snaps", [])) <= held:
            return _error(404, "snapshot-not-found", "no such snapshot")
        self.restores.append((body["set"], body["snaps"]))
        message = self.fail("/v2/snapshots", body) if self.fail else None
        return self._start_change(message)

    def _start_change(self, message):
        change_id = str(len(self.changes) + 1)
        self.changes[change_id] = {"left": self.polls_until_done, "err": message}
        return {"type": "async", "status-code": 202, "status": "Accepted", "change": change_id,
                "result": None}

    def change(self, change_id):
        """GET /v2/changes/<id>: "Doing" for polls_until_done polls, then Done (or Error)."""
        change = self.changes.get(change_id)
        if change is None:
            return _error(404, "not-found", "cannot find change")
        change["left"] -= 1
        ready = change["left"] < 0
        status = ("Error" if change["err"] else "Done") if ready else "Doing"
        result = {"id": change_id, "kind": "remove-snap", "status": status, "ready": ready,
                  "tasks": [{"id": "1", "status": status,
                             "progress": {"done": int(ready), "total": 1}}]}
        if ready and change["err"]:
            result["err"] = change["err"]
        return {"type": "sync", "status-code": 200, "status": "OK", "result": result}

    def start(self):
        if self._server:  # already serving
            return self
        self.routes = {"/v2/snaps": self.snaps, "/v2/connections": {"established": self.established},
                       "/v2/snapshots": self.snapshot_sets}
        self._server = _Server(str(self.socket), _Handler)
        self._server.fake = self
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def _error(code, kind, message):
    return {"type": "error", "status-code": code, "result": {"message": message, "kind": kind}}
