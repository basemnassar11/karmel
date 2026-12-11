"""The plan's vocabulary and the shape checks on its fields (the first gate on stdin, see protocol.py).

Pure data, no I/O. Split out of protocol.py, which re-exports everything the window, the helper
and the tests import from there.
"""

from __future__ import annotations

import posixpath
import re

from karmel.core.model import CleanupKind, LeftBehindKind

MAX_KEPT = 500
MAX_ITEMS = 500
MAX_USER_DATA = 50  # ticked Leftover User Data folders in one plan
MAX_CLEANUP_FILES = 100  # launchers, autostart entries and icons in one plan
MAX_OLD_REVISIONS = 1000
MAX_LEFT_BEHIND = 1000  # Left-behind Entries confirmed in one plan
# The Cleanup Steps the helper can run per Source, in the order they run (a step's wire name is its kind's).
APT_STEPS = tuple(k.name.lower() for k in (
    CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE))
SNAP_STEPS = (CleanupKind.OLD_SNAP_REVISIONS.name.lower(),)
LEFT_BEHIND_STEP = CleanupKind.LEFT_BEHIND.name.lower()  # any Source
LEFT_BEHIND_KINDS = tuple(k.name for k in LeftBehindKind)
FILE_STEPS = (CleanupKind.LAUNCHERS_AND_ICONS.name.lower(),)
FLATPAK_STEPS = (CleanupKind.UNUSED_RUNTIMES.name.lower(),)
STEPS = {source: (*steps, LEFT_BEHIND_STEP) for source, steps in {
    "apt": APT_STEPS, "snap": SNAP_STEPS, "flatpak": FLATPAK_STEPS, "appimage": FILE_STEPS, "manual": FILE_STEPS,
    "multi": (*APT_STEPS, *SNAP_STEPS, *FLATPAK_STEPS, *FILE_STEPS),
    # "Clean up system" (action cleanup): every Source's steps in one plan, whose source is "system"
    "system": (*APT_STEPS, *SNAP_STEPS, *FLATPAK_STEPS)}.items()}

# Debian package names (policy 5.6.1): lower-case letters, digits and + - . only, at
# least two characters, starting alphanumeric; an optional :architecture. No shell
# metacharacter, space, slash or leading dash can pass, whatever uses the name later.
NAME_RE = re.compile(r"[a-z0-9][a-z0-9+.\-]{1,127}(:[a-z0-9\-]{1,32})?")
FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")
# Snap names (lower-case words joined by single hyphens) and revisions ("9313", or "x1" for a local snap).
SNAP_NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
SNAP_REVISION_RE = re.compile(r"x?[0-9]{1,12}")
# A Flatpak ref: app/<id>/<arch>/<branch> or runtime/<name>/<arch>/<branch>; no slash, space or leading dash in a part.
REF_RE = re.compile(r"(app|runtime)/[A-Za-z0-9][A-Za-z0-9_.\-]{0,254}/[A-Za-z0-9_\-]{1,32}/[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}")


class PlanRejected(Exception):
    """The plan is not acceptable; the message is plain English for the user and the log. A reason `code`
    with its `params` (see ui/reasons.py) lets the window say it in the user's language."""

    def __init__(self, message: str, code: str = "", **params: str):
        super().__init__(message)
        self.code, self.params = code, params


SESSION_RE = re.compile(r"[A-Za-z0-9_.\-]+(:[A-Za-z0-9_.\-]+)*")


def _session(value) -> str:
    """The desktop session names the window runs in, e.g. "ubuntu:GNOME": plain words only."""
    if not isinstance(value, str) or len(value) > 100 or (value and not SESSION_RE.fullmatch(value)):
        raise PlanRejected("The plan's desktop session is not a plain list of desktop names.")
    return value


def _paths(value, field: str, limit: int) -> tuple[str, ...]:
    """Absolute, already tidy paths (no "..", "//", "." or trailing slash), so no spelling variant gets through."""
    if not isinstance(value, list) or len(value) > limit:
        raise PlanRejected(f"The plan's {field} must be a short list of paths.")
    for path in value:
        if (not isinstance(path, str) or not path.startswith("/") or "\0" in path or len(path) > 4096
                or posixpath.normpath(path) != path):
            raise PlanRejected(f"The plan's {field} contains something that is not a plain absolute path.")
    if len(set(value)) != len(value):
        raise PlanRejected(f"The plan's {field} repeats a path.")
    return tuple(value)


def _fingerprint(data: dict) -> str:
    digest = data["fingerprint"]
    if not isinstance(digest, str) or not FINGERPRINT_RE.fullmatch(digest):
        raise PlanRejected("The plan's fingerprint is malformed.")
    return digest


def _steps(value, source: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(n not in STEPS[source] for n in value) or len(set(value)) != len(value):
        raise PlanRejected("The plan's steps are not a list of known cleanup steps.")
    return tuple(value)


def _user_data(value) -> tuple[str, ...]:
    """Only the shape here; the helper checks each path against the item's own folders."""
    if not isinstance(value, list) or len(value) > MAX_USER_DATA:
        raise PlanRejected("The plan's user_data must be a short list of folders.")
    for path in value:
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path or len(path) > 4096:
            raise PlanRejected("The plan's user_data contains something that is not an absolute path.")
    if len(set(value)) != len(value):
        raise PlanRejected("The plan's user_data repeats a folder.")
    return tuple(value)


def _left_behind(value, steps: tuple[str, ...]) -> tuple[tuple[str, str, str], ...]:
    """Only the shape here: the helper acts on an entry only if its own scan finds it too."""
    if not isinstance(value, list) or len(value) > MAX_LEFT_BEHIND:
        raise PlanRejected("The plan's left_behind must be a list of entries.")
    for entry in value:
        if not (isinstance(entry, list) and len(entry) == 3 and all(isinstance(s, str) for s in entry)
                and entry[0] in LEFT_BEHIND_KINDS and entry[1].startswith("/")
                and "\0" not in entry[1] + entry[2] and len(entry[1]) <= 4096 and len(entry[2]) <= 4096):
            raise PlanRejected("The plan's left_behind contains something that is not an entry.")
    entries = tuple((k, p, d) for k, p, d in value)
    if len(set(entries)) != len(entries):
        raise PlanRejected("The plan's left_behind repeats an entry.")
    if entries and LEFT_BEHIND_STEP not in steps:
        raise PlanRejected("Left-behind Entries are named but their cleanup step is not ticked.")
    return entries


def _old_revisions(value) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list) or len(value) > MAX_OLD_REVISIONS:
        raise PlanRejected("The plan's old_revisions must be a list of snap revisions.")
    pairs = []
    for pair in value:
        if not (isinstance(pair, list) and len(pair) == 2
                and all(isinstance(s, str) for s in pair)
                and SNAP_NAME_RE.fullmatch(pair[0]) and SNAP_REVISION_RE.fullmatch(pair[1])):
            raise PlanRejected("The plan's old_revisions contains something that is not a snap revision.")
        pairs.append((pair[0], pair[1]))
    if len(set(pairs)) != len(pairs):
        raise PlanRejected("The plan's old_revisions repeats a revision.")
    return tuple(pairs)


def _refs(value) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 1 or not all(isinstance(r, str) and REF_RE.fullmatch(r) for r in value):
        raise PlanRejected("The plan's items contains something that is not a Flatpak ref.")
    return tuple(value)


def _names(value, field: str, limit: int = 1, snap: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > limit:
        raise PlanRejected(f"The plan's {field} must be a short list of package names.")
    for name in value:
        if not isinstance(name, str) or not (SNAP_NAME_RE if snap else NAME_RE).fullmatch(name):
            raise PlanRejected(f"The plan's {field} contains something that is not a package name.")
    if len(set(value)) != len(value):
        raise PlanRejected(f"The plan's {field} repeats a package name.")
    return tuple(value)


def _targets(value, raw_items, valid_sources: tuple[str, ...]) -> tuple[tuple[str, str, bool], ...]:
    """Validate multi-item targets: [[source, id_or_path, per_user], ...]."""
    if not isinstance(value, list) or not (2 <= len(value) <= MAX_ITEMS):
        raise PlanRejected("A multi-item removal must name at least two items.")
    if not isinstance(raw_items, list) or len(raw_items) != len(value):
        raise PlanRejected("The plan's items do not match its targets.")
    targets: list[tuple[str, str, bool]] = []
    for entry, item_id in zip(value, raw_items):
        if not (isinstance(entry, list) and len(entry) == 3 and isinstance(entry[0], str)
                and isinstance(entry[1], str) and isinstance(entry[2], bool)):
            raise PlanRejected("The plan's targets are malformed.")
        src, ident, per_user = entry
        if src not in valid_sources or ident != item_id:
            raise PlanRejected("The plan's targets do not match its items.")
        if src != "flatpak" and per_user:
            raise PlanRejected("Only a Flatpak target may set per_user.")
        if src == "apt" and not NAME_RE.fullmatch(ident):
            raise PlanRejected("The plan's targets contain an invalid APT package name.")
        elif src == "snap" and not SNAP_NAME_RE.fullmatch(ident):
            raise PlanRejected("The plan's targets contain an invalid snap name.")
        elif src == "flatpak" and not REF_RE.fullmatch(ident):
            raise PlanRejected("The plan's targets contain an invalid Flatpak ref.")
        elif src in ("appimage", "manual"):
            _paths([ident], "targets", limit=1)
        targets.append((src, ident, per_user))
    if len(set(targets)) != len(targets):
        raise PlanRejected("The plan's targets repeat an item.")
    return tuple(targets)

