"""Changing snaps through snapd's REST API, as root (ADR 0003): POST, then poll the change.

Reading stays with SnapBackend. This is the only code that POSTs to snapd, and it takes
the socket path as an argument, so tests aim it at a fake snapd.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

from karmel.backends.snap import _UnixConnection

_CHANGE_ID = re.compile(r"[0-9A-Za-z]{1,32}")


class SnapdError(Exception):
    """snapd refused a request or ended a change in error; the message is snapd's own words."""

    def __init__(self, message: str, kind: str = ""):
        super().__init__(message)
        self.kind = kind


class SnapdClient:
    def __init__(self, socket_path: str | Path, poll_seconds: float = 0.5):
        self._socket = Path(socket_path)
        self._poll = poll_seconds

    def get(self, path: str):
        return self._request("GET", path)["result"]

    def remove(self, name: str, purge: bool = False, revision: str | None = None) -> str:
        """Ask snapd to remove a snap, or one disabled revision of it. Returns the change id.

        Without `purge` snapd keeps its automatic backup snapshot; the name and revision
        must already be validated (they go into a URL and a JSON body, never a shell).
        """
        body: dict = {"action": "remove"}
        if purge:
            body["purge"] = True
        if revision is not None:
            body["revision"] = revision
        change = self._request("POST", f"/v2/snaps/{name}", body).get("change", "")
        if not _CHANGE_ID.fullmatch(str(change)):
            raise SnapdError("snapd did not say which change it started")
        return str(change)

    def wait(self, change_id: str, progress: Callable[[int, int], None] | None = None) -> None:
        """Poll until the change is ready. Returns when it is Done; raises SnapdError otherwise.
        OSError (snapd stopped answering) is left to the caller: the outcome is then unknown."""
        last = None
        while True:
            change = self.get(f"/v2/changes/{change_id}")
            tasks = [t.get("progress", {}) for t in change.get("tasks", [])]
            now = (sum(int(t.get("done", 0)) for t in tasks), sum(int(t.get("total", 0)) for t in tasks))
            if progress and now != last and now[1]:
                progress(*now)
            last = now
            if change.get("ready"):
                if change.get("status") != "Done":
                    raise SnapdError(change.get("err") or f"snapd ended the change as {change.get('status')}")
                return
            time.sleep(self._poll)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        conn = _UnixConnection(self._socket)
        try:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            answer = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        if answer.get("type") == "error":
            result = answer.get("result") or {}
            raise SnapdError(result.get("message", "snapd refused the request"), result.get("kind", ""))
        return answer
