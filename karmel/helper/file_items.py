"""AppImage and Manual Install Removal inside the helper (ADR 0001; spec stories 61, 68, 69, 81).

Who does what:
- Work in the user's home (an AppImage, their launchers, autostart entries and icons) is done
  by a child that has dropped to the user, and moves things to the Trash. Root never reads or
  writes in a home folder, and never trusts a path just because the plan names it.
- A /opt directory and system launchers are deleted by this process, as root, permanently, and
  only after the path is in a known place (a direct child of /opt, or a file in a known launcher,
  autostart or icon folder), no package owns it and no symlink is on the way to it.
- The plan's paths must also be this item's own: the child, which is the user, looks at the
  system again and the plan's fingerprint and file list must match what it sees.
A bundled uninstall script is never looked for or run.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path

from karmel.backends.appimage import AppImageBackend, is_appimage, item_name
from karmel.backends.desktop_entry import read_entry
from karmel.backends.file_removal import ICON_SUFFIXES, FilePlanner
from karmel.backends.manual import ManualInstallBackend, package_owned
from karmel.core.fingerprint import fingerprint
from karmel.core.model import FileFacts, FileRemoval, InstalledItem, RemovalMode, Simulation, Source
from karmel.helper.channel import Channel
from karmel.helper.left_behind_cleanup import file_footprint
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import LEFT_BEHIND_STEP, Exit, Plan, PlanRejected
from karmel.helper.user_files import UnsafePath, check_leftover_path, check_on_disk, trash_paths
from karmel.history import HistoryWriter

TEST_TOOLS_VAR = "KARMEL_HELPER_TEST_TOOLS"  # test mode only: a folder of fake cache tools
_SOURCES = {"appimage": Source.APPIMAGE, "manual": Source.MANUAL}


class Changed(Exception):
    """Something the Preview showed is gone or different: nothing was changed."""


# -- where a path may be: pure string work, nothing is read ---------------------------------

def check_paths(plan: Plan, home: Path, root: Path) -> tuple[Path, tuple[Path, ...]]:
    """The item and the cleanup files the plan names, or PlanRejected if any is not somewhere
    Karmel may remove from. (The protocol already made every path absolute and tidy.)"""
    planner = FilePlanner(root, home)
    main = Path(plan.items[0])
    if plan.source == "appimage":
        if home not in main.parents:
            raise PlanRejected("An AppImage must be a file inside your home folder.")
    elif not (main.parent == root / "opt" or (main.suffix == ".desktop" and main.parent in planner.launcher_dirs)):
        raise PlanRejected("A Manual Install must be a folder directly in /opt, or a launcher in a launcher folder.")
    cleanup = tuple(Path(text) for text in plan.cleanup_files)
    for path in cleanup:
        known = (
            (path.suffix == ".desktop" and path.parent in (*planner.launcher_dirs, *planner.autostart_dirs))
            or (path.suffix in ICON_SUFFIXES and any(d in path.parents for d in planner.icon_dirs)))
        if not known or path == main or (plan.source == "appimage" and home not in path.parents):
            raise PlanRejected(f"{path} is not a launcher, autostart entry or icon that Karmel may remove.")
    return main, cleanup


def check_system_path(path: Path, root: Path, owned: set[str]) -> None:
    """Root is about to delete this: it must exist as the right kind of thing, no symlink may be
    on the way down from the root, and no package may own it."""
    relative = path.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            raise Changed(f"{path} is gone.") from None
        if stat.S_ISLNK(mode):
            raise PlanRejected(f"{current} is a link, so {path} could lead somewhere else.")
    is_directory = path.parent == root / "opt"
    if not (stat.S_ISDIR(mode) if is_directory else stat.S_ISREG(mode)):
        raise PlanRejected(f"{path} is not a {'folder' if is_directory else 'regular file'}.")
    if is_directory and os.path.ismount(path):
        raise PlanRejected(f"{path} is a separate disk, not a folder Karmel may delete.")
    if "/" + relative.as_posix() in owned:
        raise PlanRejected(f"{path} belongs to a package, so only the package manager may remove it.")


# -- the user's side: runs in the child that has dropped to the user -----------------------------

def _item(source: str, main: Path) -> InstalledItem:
    name = item_name(main) if source == "appimage" else (main.stem if main.suffix == ".desktop" else main.name)
    return InstalledItem(name, "", _SOURCES[source], 0, True, file_facts=FileFacts(str(main), ""))


def _inspect(source: str, main: Path, cleanup: tuple[Path, ...], home: Path, root: Path) -> dict:
    """What the Preview would show for this item now, read as the user (JSON-able)."""
    if not os.path.lexists(main):
        return {"missing": True}
    if source == "appimage" and not (stat.S_ISREG(os.lstat(main).st_mode) and is_appimage(main)):
        return {"not_appimage": True}
    backend = AppImageBackend(home, root=root) if source == "appimage" else ManualInstallBackend(root, home)
    item = _item(source, main)
    sim = backend.simulate(item, RemovalMode.REMOVE)
    entry = read_entry(main) if main.suffix == ".desktop" else None
    unsafe = {}
    for path in (main, *cleanup):
        try:
            if home in path.parents:
                check_on_disk(path, home)
        except UnsafePath as error:
            unsafe[str(path)] = str(error)
    return {
        "files": [[str(f.path), f.size, f.to_trash] for f in sim.files],
        "cleanup_files": [[str(f.path), f.size, f.to_trash] for f in sim.cleanup_files],
        "cannot_remove": sim.cannot_remove,
        "names": [item.name, *([entry["StartupWMClass"]] if entry and entry.get("StartupWMClass") else [])],
        "unsafe": unsafe,
    }


def _trash(paths: list[Path], home: Path) -> dict[str, str]:
    """Trash each path; "" means it moved and is gone from its place."""
    outcomes = trash_paths(paths, home)
    return {p: reason or ("" if not os.path.lexists(p) else "It is still in its place.")
            for p, reason in outcomes.items()}


def refresh_caches(removed: list[Path], planner: FilePlanner, tools: Path) -> str | None:
    """Refresh the desktop and icon caches for the folders these removed files were in.
    None: nothing needed it; "": done; else why it failed. A missing tool is nothing to refresh."""
    commands: dict[tuple[str, ...], None] = {}
    for path in removed:
        if path.suffix == ".desktop" and path.parent in planner.launcher_dirs:
            commands[(str(tools / "update-desktop-database"), str(path.parent))] = None
        for folder in planner.icon_dirs:
            parts = path.relative_to(folder).parts if folder in path.parents else ()
            if len(parts) > 1 and (folder / parts[0] / "index.theme").is_file():
                commands[(str(tools / "gtk-update-icon-cache"), "-f", "-t", str(folder / parts[0]))] = None
    problems, ran = [], False
    for command in commands:
        if not os.access(command[0], os.X_OK):
            continue
        ran = True
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            problems.append(f"{Path(command[0]).name}: {error}")
    return "; ".join(problems) if problems else ("" if ran else None)


# -- the whole Operation -------------------------------------------------------------------------

def remove_files(plan: Plan, channel: Channel, history: HistoryWriter, user, root: Path, tools: Path) -> Exit:
    from karmel.helper.main import (  # here, not at the top: main imports this module
        TRASH_NOTE, _cancelled, _finish, _step, _trash_user_data, run_left_behind)

    channel.emit("phase", phase="preparing", cancellable=True)
    home = user.home
    main, cleanup = check_paths(plan, home, root)
    planner = FilePlanner(root, home)
    owned = package_owned(root)
    try:
        for path in (main, *cleanup):
            if home not in path.parents:
                check_system_path(path, root, owned)  # root's own look, before anything else
        if channel.cancel_requested():
            return _cancelled(channel, history)
        found = _as_user(user, lambda: _inspect(plan.source, main, cleanup, home, root))
        _compare(plan, main, cleanup, found)
        user_data = [check_leftover_path(text, home, found["names"]) for text in plan.user_data]
    except Changed:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed",
                       "The system changed since the Preview. Nothing was changed.")
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    if channel.cancel_requested():
        return _cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)  # cancel is refused from here
    history.begin()
    targets = [(main, "remove"), *((path, "launchers_and_icons") for path in cleanup)]
    gone: list[Path] = []
    trashed: list[str] = []
    deleted: list[str] = []
    failed: list[dict] = []
    freed = 0
    for done, (path, step) in enumerate(targets, 1):
        in_home = home in path.parents
        space = 0
        if in_home:
            reason = _trash_as_user(user, [path], home)[str(path)]
        else:
            before = shutil.disk_usage(path.parent).free
            reason = _delete(path)
            space = max(shutil.disk_usage(path.parent).free - before, 0) if not reason else 0
        freed += space
        _step(channel, history, step, "failed" if reason else "done", space, reason=reason,
              home_folder=str(path) if in_home else "")
        channel.emit("progress", done=done, total=len(targets))
        if not reason:
            gone.append(path)
            (trashed if in_home else deleted).append(str(path))
        elif step == "remove":  # the item itself did not go: stop, and say where that leaves things
            state = (f"{path} is still there, possibly with some files missing." if os.path.lexists(path)
                     else f"{path} is gone.")
            history.finish("failed", f"{reason} {state}", freed)
            return _finish(channel, Exit.FAILED, "failed", f"The removal did not finish: {reason}", state=state)
        else:
            failed.append({"path": str(path), "reason": reason})

    cache = _refresh_everywhere(gone, home, planner, tools, user, channel, history)
    steps = []
    if LEFT_BEHIND_STEP in plan.steps:
        footprint = file_footprint(main, (path.stem for path in cleanup))
        steps.append(run_left_behind(plan, footprint, root, user, channel, history))
    leftover_trashed, leftover_failed = _trash_user_data(user_data, user, channel, history)
    history.finish("done", space_freed=freed)
    return _finish(
        channel, Exit.OK, "done", "Removed.", removed=[_item(plan.source, main).name], space_freed=freed,
        trashed=leftover_trashed, user_data_failed=leftover_failed, files_trashed=trashed,
        files_deleted=deleted, files_failed=failed, caches_refreshed=cache == "", steps=[r.to_dict() for r in steps],
        trash_note=TRASH_NOTE if trashed or leftover_trashed else "")


def _compare(plan: Plan, main: Path, cleanup: tuple[Path, ...], found: dict) -> None:
    """The child's fresh look must be the confirmed Preview, and the plan only this item's files."""
    if found.get("not_appimage"):
        raise PlanRejected(f"{main} is not an AppImage.")
    if found.get("missing"):
        raise Changed
    if found["cannot_remove"]:
        raise PlanRejected(found["cannot_remove"])
    def rows(key: str) -> tuple[FileRemoval, ...]:
        return tuple(FileRemoval(Path(p), size, trash) for p, size, trash in found[key])

    files, extra_files = rows("files"), rows("cleanup_files")
    sim = Simulation(space_freed=sum(r.size for r in (*files, *extra_files) if not r.to_trash),
                     files=files, cleanup_files=extra_files)
    if [r.path for r in sim.files] != [main] or fingerprint(_item(plan.source, main), plan.mode, sim) != plan.fingerprint:
        raise Changed
    if extra := set(cleanup) - {r.path for r in sim.cleanup_files}:
        raise PlanRejected(f"{sorted(extra)[0]} is not one of this item's launchers or icons.")
    if found["unsafe"]:
        raise PlanRejected(next(iter(found["unsafe"].values())))


def _as_user(user, work: Callable[[], object]):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
           "XDG_DATA_HOME": str(user.home / ".local/share"), "LC_ALL": "C.UTF-8"}
    return run_as_user(user.uid, user.home, work, env)


def _trash_as_user(user, paths: list[Path], home: Path) -> dict[str, str]:
    try:
        return _as_user(user, lambda: _trash(paths, home))
    except Exception as error:  # the child could not drop, crashed or died: nothing was moved
        return {str(p): f"Karmel could not do this safely as you: {error}" for p in paths}


def _delete(path: Path) -> str:
    """Delete as root, for good: "" when it is gone, else why not. rmtree never follows a link."""
    try:
        shutil.rmtree(path) if stat.S_ISDIR(os.lstat(path).st_mode) else path.unlink()
    except OSError as error:
        return f"It could not be deleted: {error.strerror or error}"
    return ""


def _refresh_everywhere(gone, home, planner, tools, user, channel, history) -> str | None:
    """Caches are refreshed by whoever removed the files: the user for home, root for the rest."""
    from karmel.helper.main import _step

    home_gone = [p for p in gone if home in p.parents]
    results = [refresh_caches([p for p in gone if p not in home_gone], planner, tools)]
    if home_gone:
        try:
            results.append(_as_user(user, lambda: refresh_caches(home_gone, planner, tools)))
        except Exception as error:
            results.append(f"Karmel could not do this safely as you: {error}")
    ran = [r for r in results if r is not None]
    if not ran:
        return None
    problems = [r for r in ran if r]
    _step(channel, history, "refresh_caches", "failed" if problems else "done", reason="; ".join(problems))
    return "; ".join(problems)
