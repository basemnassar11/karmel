"""The Left-behind Entries Cleanup Step: after a Removal, remove what it left dangling.

The Preview lists the entries that are dangling now and those the Removal will leave dangling
(`find_left_behind(..., gone=footprint)`). After the Removal the helper scans again with the very
same rules (dangling only, never a mask, never package-owned: karmel.backends.left_behind) and
acts on the Preview's entries that are dangling then, and on nothing else. The plan is only a
list of what was confirmed: nothing is removed because the plan names it, only because this
scan finds it too. System entries are changed as root, disabling units through systemd where
possible; entries in the home folder are changed by a child that has dropped to the user (the
root helper reads nothing in a home folder), and its autostart files and user service links go
to the user's Trash, never deleted.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

from karmel.backends.left_behind import _MIME_GROUPS, _WANTS_SUFFIXES, find_left_behind
from karmel.core.model import LeftBehindEntry, LeftBehindKind
from karmel.helper.plan import Plan
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import LEFT_BEHIND_STEP, StepResult
from karmel.helper.user_files import trash_paths

# Test mode only: "fails" makes `systemctl disable` fail, "reload-fails" makes `daemon-reload` fail.
TEST_SYSTEMCTL_VAR = "KARMEL_HELPER_TEST_SYSTEMCTL"
COMMAND_LOG = "var/log/karmel-test-commands.log"  # test mode: the commands that would have run


class Commands:
    """The two external tools the step uses (systemctl, update-desktop-database). In test mode
    they are logged under the fixture root and `systemctl disable` is faked, never run."""

    def __init__(self, test_root: Path | None = None, behaviour: str = ""):
        self._test_root = test_root
        self._behaviour = behaviour

    def run(self, *argv: str) -> str:
        """"" when it worked, else the reason it did not."""
        if self._test_root:
            return self._fake(argv)
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            return str(error)
        if done.returncode == 0:
            return ""
        return (done.stderr.strip().splitlines() or [f"{argv[0]} exited {done.returncode}"])[-1]

    def _fake(self, argv: tuple[str, ...]) -> str:
        log = self._test_root / COMMAND_LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a") as out:
            out.write(" ".join(argv) + "\n")
        if self._behaviour == "reload-fails" and argv[:2] == ("systemctl", "daemon-reload"):
            return "Failed to reload daemon: Connection timed out"
        if argv[:3] == ("systemctl", "disable", "--"):
            if self._behaviour == "fails":
                return "Failed to disable unit: Unit file does not exist."
            for found in (self._test_root / "etc/systemd/system").glob(f"*/{argv[3]}"):
                if found.parent.name.endswith(_WANTS_SUFFIXES) and found.is_symlink():
                    found.unlink()
        return ""


# -- changing them -----------------------------------------------------------------------

def _remove_entries(chosen: list[LeftBehindEntry], commands: Commands, system: bool,
                    caches: list[Path], home: Path | None = None) -> list[dict]:
    """Change each chosen entry and say what happened: a dict per entry, with "reason" empty when
    it is gone. `caches` are the application folders to refresh after. With a `home` (the user's
    child), autostart files and service links go to the Trash, never deleted."""
    outcomes = [{"kind": e.kind.name, "path": str(e.path), "detail": e.detail, "reason": ""} for e in chosen]
    mime: dict[Path, list[tuple[dict, str, str]]] = {}
    trash: list[tuple[dict, Path]] = []
    for entry, outcome in zip(chosen, outcomes):
        if entry.kind is LeftBehindKind.MIME_ASSOCIATION:
            mime_type, _, desktop_id = entry.detail.partition(": ")
            mime.setdefault(entry.path, []).append((outcome, mime_type, desktop_id))
        elif home is not None:
            trash.append((outcome, entry.path))
        elif entry.kind is LeftBehindKind.SYSTEMD_LINK:
            outcome["reason"] = _remove_link(entry.path, commands, system)
        else:
            outcome["reason"] = _remove_file(entry.path)
    if trash:
        moved = trash_paths([p for _, p in trash], home, allow_link=True)
        for outcome, path in trash:
            outcome["reason"] = moved.get(str(path), "It could not be moved to the Trash.")
    for path, wanted in mime.items():
        reason = _drop_associations(path, [(m, i) for _, m, i in wanted])
        for outcome, _, _ in wanted:
            outcome["reason"] = reason
    if any(o["kind"] == LeftBehindKind.SYSTEMD_LINK.name and not o["reason"] for o in outcomes):
        reload = ("systemctl", "daemon-reload") if system else ("systemctl", "--user", "daemon-reload")
        if (reason := commands.run(*reload)) and system:  # systemd still believes in the links
            outcomes.append(_failure("systemd", f"It did not reload: {reason}"))
    if any(o["kind"] != LeftBehindKind.SYSTEMD_LINK.name and not o["reason"] for o in outcomes):
        for folder in caches:
            if folder.is_dir():
                commands.run("update-desktop-database", str(folder))
    return outcomes


def _remove_link(path: Path, commands: Commands, system: bool) -> str:
    if not path.is_symlink():
        return "It is not a link any more."
    if system and path.parent.name.endswith(_WANTS_SUFFIXES):
        commands.run("systemctl", "disable", "--", path.name)  # judged by the link being gone
    if path.is_symlink():  # systemd could not (the unit is gone): remove just the dangling link
        try:
            path.unlink()
        except OSError as error:
            return f"It could not be removed: {error.strerror or error}"
    return ""


def _remove_file(path: Path) -> str:
    try:
        if stat.S_ISDIR(os.lstat(path).st_mode):
            return "It is a folder, not an autostart file."
        path.unlink()
    except FileNotFoundError:
        return ""  # already gone: what was asked for is true
    except OSError as error:
        return f"It could not be removed: {error.strerror or error}"
    return ""


def _drop_associations(path: Path, pairs: list[tuple[str, str]]) -> str:
    """Take each (mime type, desktop id) out of the file's association groups; one line per
    mime type, dropped when it has no id left. Everything else in the file stays as it is."""
    if path.is_symlink():
        return "It is a link, and Karmel does not edit through links."
    drop: dict[str, set[str]] = {}
    for mime, desktop_id in pairs:
        drop.setdefault(mime, set()).add(desktop_id)
    try:
        group, out = "", []
        for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
            text = line.strip()
            if text.startswith("["):
                group = text.strip("[]")
            elif group in _MIME_GROUPS and "=" in text and not text.startswith("#"):
                mime, _, value = text.partition("=")
                if gone := drop.get(mime.strip()):
                    kept = [i for i in value.split(";") if i and i not in gone]
                    if not kept:
                        continue
                    line = f"{mime.strip()}={';'.join(kept)};\n"
            out.append(line)
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".karmel-")
        with os.fdopen(handle, "w", encoding="utf-8") as new:
            new.write("".join(out))
        os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    except (OSError, UnicodeDecodeError) as error:
        return f"It could not be edited: {error}"
    return ""


# -- the step ------------------------------------------------------------------------------

def clean_left_behind(
    plan: Plan, root: Path, home: Path, uid: int, user_env: dict[str, str], commands: Commands,
) -> StepResult:
    """Scan again, act on the entries the Preview showed that are dangling now, report every one.
    Never raises."""
    confirmed = set(plan.left_behind)

    def choose(found: Iterable[LeftBehindEntry]) -> list[LeftBehindEntry]:
        return list(dict.fromkeys(  # a mime type listed in two groups is one entry
            e for e in found if (e.kind.name, str(e.path), e.detail) in confirmed))

    def in_home(path: Path) -> bool:
        return path == home or home in path.parents

    outcomes: list[dict] = []
    try:
        system = [e for e in find_left_behind(root, None) if not in_home(e.path)]
        outcomes += _remove_entries(
            choose(system), commands, True,
            [root / "usr/share/applications", root / "usr/local/share/applications"])
    except Exception as error:  # a bug in the scan must not hide what was done
        outcomes.append(_failure("system entries", f"Karmel could not scan them: {error}"))

    def as_user() -> list[dict]:  # runs in the child, as the user
        user = [e for e in find_left_behind(root, home) if in_home(e.path)]
        return _remove_entries(choose(user), commands, False, [home / ".local/share/applications"], home)

    if home.is_dir():
        try:
            outcomes += run_as_user(uid, home, as_user, user_env)
        except Exception as error:  # the child could not drop, crashed or died: nothing was changed
            outcomes += [_failure(p, f"Karmel could not do this safely as you: {error}")
                         for p in sorted(p for _, p, _ in confirmed if in_home(Path(p)))]
    return _result(outcomes)


def _failure(path: str, reason: str) -> dict:
    return {"kind": "", "path": path, "detail": "", "reason": reason}


def _result(outcomes: list[dict]) -> StepResult:
    """One StepResult for the whole step: `cleaned` is the full list of what was removed, `reason`
    what was not."""
    cleaned = tuple(o["path"] + (f" ({o['detail']})" if o["detail"] else "") for o in outcomes if not o["reason"])
    problems = [f"{o['path']}: {o['reason']}" for o in outcomes if o["reason"]]
    return StepResult(LEFT_BEHIND_STEP, "failed" if problems else "done",
                      reason="; ".join(problems), cleaned=cleaned)
