"""A fake snapd: serves the read-only REST API on a real Unix socket in a temp dir."""

from __future__ import annotations

import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = self.path.split("?")[0]
        results = self.server.fake.routes
        if route in results:
            body = {"type": "sync", "status-code": 200, "status": "OK", "result": results[route]}
        else:
            body = {"type": "error", "status-code": 404, "result": {"message": "not found"}}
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
        self.established: list[dict] = []
        self.routes: dict = {}
        self._server = None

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

    def connect(self, plug_snap, interface, slot_snap="snapd"):
        self.established.append({
            "slot": {"snap": slot_snap, "slot": interface},
            "plug": {"snap": plug_snap, "plug": interface},
            "interface": interface,
        })

    def start(self):
        self.routes = {"/v2/snaps": self.snaps, "/v2/connections": {"established": self.established}}
        self._server = _Server(str(self.socket), _Handler)
        self._server.fake = self
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
