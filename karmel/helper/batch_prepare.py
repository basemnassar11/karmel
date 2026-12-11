"""Preparing, re-simulation, and fingerprint verification for multi-item Removals."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.backends.base import SimulationCancelled
from karmel.backends.file_removal import ICON_SUFFIXES, FilePlanner
from karmel.backends.manual import package_owned
from karmel.backends.snap import SnapBackend
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.core.model import FileRemoval, FlatpakFacts, FlatpakKind, InstalledItem, Simulation, Source
from karmel.helper.apt_system import LockBusy
from karmel.helper.cleanup import previewed_sets
from karmel.helper.file_items import (
    _as_user, _inspect, _item as file_item, check_system_path,
)
from karmel.helper.flatpak_remove import _child_env, _libflatpak
from karmel.helper.ops import Run, cancelled, changed, finish, machine_facts
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import Exit, PlanRejected
from karmel.helper.snap_removal import _UNREADABLE, only_disabled, snap_socket
from karmel.helper.snapd_client import SnapdClient
from karmel.helper.user_files import UnsafePath, check_leftover_path, check_on_disk


@dataclass
class PreparedBatch:
    apt_targets: list[str]
    snap_targets: list[str]
    fp_by_scope: dict[bool, list[str]]
    file_targets: list[tuple[str, Path]]
    apt_expected: set[str]
    kept_names: list[str]
    previewed_apt: dict[str, frozenset[str]]
    snapd: SnapdClient | None
    snap_backend: SnapBackend | None
    fp_unused_all: list[InstalledItem]
    user_data: list[Path]


def _fp_item_to_dict(item: InstalledItem) -> dict:
    assert item.flatpak is not None
    return {
        "name": item.name, "version": item.version, "size": item.installed_size,
        "ref": item.flatpak.ref, "origin": item.flatpak.origin, "commit": item.flatpak.commit,
        "per_user": item.flatpak.per_user, "kind": item.flatpak.kind.name,
    }


def _fp_item_from_dict(d: dict) -> InstalledItem:
    kind = FlatpakKind[d["kind"]]
    return InstalledItem(
        name=d["name"], version=d["version"], source=Source.FLATPAK,
        installed_size=d["size"], explicitly_installed=kind is FlatpakKind.APP,
        flatpak=FlatpakFacts(
            ref=d["ref"], kind=kind, origin=d["origin"], commit=d["commit"],
            per_user=d["per_user"],
        ),
    )


def prepare_batch(run: Run) -> PreparedBatch | Exit:
    """Re-read every Source, verify the batch fingerprint, and check Protected Items."""
    plan, channel, history, user, system = run.plan, run.channel, run.history, run.user, run.system
    root, home = run.root, user.home
    machine = machine_facts(run)
    channel.emit("phase", phase="preparing", cancellable=True)

    apt_targets = [ident for src, ident, _pu in plan.targets if src == "apt"]
    snap_targets = [ident for src, ident, _pu in plan.targets if src == "snap"]
    fp_targets = [(ident, pu) for src, ident, pu in plan.targets if src == "flatpak"]
    file_targets = [(src, Path(ident)) for src, ident, _pu in plan.targets if src in ("appimage", "manual")]

    selected_items: list[InstalledItem] = []
    item_meta: list[dict] = []
    all_names: set[str] = set()
    orphans: tuple[InstalledItem, ...] = ()
    kept_items: tuple[InstalledItem, ...] = ()
    dependents: tuple[InstalledItem, ...] = ()
    space_freed = 0
    previewed_apt: dict[str, frozenset[str]] = {"unused_packages": frozenset(), "leftover_config": frozenset()}
    unused_apt: tuple[InstalledItem, ...] = ()
    rc_apt: tuple[InstalledItem, ...] = ()
    cached_apt = ()
    apt_expected: set[str] = set()
    kept_names: list[str] = []

    if apt_targets:
        apt_backend = AptBackend(system.root)
        installed = apt_backend.installed_items((*apt_targets, *plan.mark_explicit))
        for wanted in (*apt_targets, *plan.mark_explicit):
            if wanted not in installed:
                raise PlanRejected(f"{wanted} is not installed.")
        try:
            system.probe_lock()
        except LockBusy:
            reason = "Another program is installing or removing software. Nothing was changed."
            history.finish("failed", reason)
            return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, reason_code="lock_busy")
        if problem := describe_problem(system.root):
            reason = "The package system is not in a state to change safely. Nothing was changed."
            history.finish("failed", f"{reason} {problem}")
            return finish(channel, Exit.REFUSED, "broken", reason, state=problem)
        apt_items = [installed[n] for n in apt_targets]
        try:
            apt_sim = apt_backend.simulate_many(
                apt_items, plan.mode, frozenset(plan.mark_explicit),
                lambda d, t: channel.emit("progress", done=d, total=t), channel.cancel_requested,
            )
        except SimulationCancelled:
            return cancelled(channel, history)
        orphans = apt_sim.orphaned_dependencies
        kept_items = apt_sim.kept_dependencies
        dependents = apt_sim.dependent_items
        space_freed += apt_sim.space_freed
        unused_apt, rc_apt, cached_apt = apt_sim.unused_packages, apt_sim.leftover_config, apt_sim.cached_files
        previewed_apt = previewed_sets(apt_sim)
        kept_names = sorted(i.name for i in kept_items)
        if kept_names != sorted(plan.mark_explicit):
            return changed(channel, history)
        apt_expected = {i.name for i in (*apt_items, *orphans, *dependents)}
        selected_items.extend(apt_items)
        for item in apt_items:
            names_for = sorted({item.name, *item.launcher_ids, *item.wm_classes})
            all_names.update(names_for)
            item_meta.append({"item": item.name, "source": "apt", "names": names_for,
                              "details": {"version": item.version, "build": item.version}})

    snapd: SnapdClient | None = None
    snap_backend: SnapBackend | None = None
    if snap_targets:
        socket = snap_socket(run.test_root, run.environ)
        snap_backend = SnapBackend(socket)
        snapd = SnapdClient(socket, 0.01 if run.test_root else 0.5)
        try:
            installed_snaps = {i.name: i for i in snap_backend.list_items()}
        except _UNREADABLE:
            raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
        selected_snap_set = set(snap_targets)
        snap_deps: dict[str, set[str]] = {}
        for name in snap_targets:
            item = installed_snaps.get(name)
            if item is None:
                raise PlanRejected(f"{name} is not installed.")
            try:
                sim = snap_backend.simulate(item, plan.mode)
            except _UNREADABLE:
                raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
            remaining_users = [u for u in sim.used_by if u not in selected_snap_set]
            if remaining_users:
                raise PlanRejected(f"{name} is still used by {', '.join(remaining_users)}, which would stop working.")
            snap_deps[name] = {u for u in sim.used_by if u in selected_snap_set}
            space_freed += sim.space_freed
            selected_items.append(item)
            names_for = sorted({item.name, *item.launcher_ids, *item.wm_classes})
            all_names.update(names_for)
            item_meta.append({"item": item.name, "source": "snap", "names": names_for, "details": {
                "version": item.version, "build": item.version, "channel": item.channel,
                "confinement": item.snap.confinement, "devmode": item.snap.devmode}})
        # Remove content consumers before the content slot providers they use.
        ordered_snaps: list[str] = []
        remaining_snaps = list(snap_targets)
        while remaining_snaps:
            ready = [s for s in remaining_snaps if not (snap_deps[s] - set(ordered_snaps))]
            picked = ready[0] if ready else remaining_snaps[0]
            ordered_snaps.append(picked)
            remaining_snaps.remove(picked)
        snap_targets = ordered_snaps
        try:
            disabled = snap_backend.old_revisions(besides=selected_snap_set)
        except _UNREADABLE:
            raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
        if not only_disabled(plan.old_revisions, disabled):
            return changed(channel, history)

    fp_unused_all: list[InstalledItem] = []
    fp_by_scope: dict[bool, list[str]] = {False: [], True: []}
    for ref, per_user in fp_targets:
        fp_by_scope[per_user].append(ref)
    for per_user in fp_by_scope:
        # Remove apps before runtimes so co-selected runtimes are unused when removed.
        fp_by_scope[per_user].sort(key=lambda r: (0 if r.startswith("app/") else 1, r))
    for per_user, refs in fp_by_scope.items():
        if not refs:
            continue
        installations, transactions = _libflatpak(per_user, run.test_root, run.environ)

        def _inspect_fp() -> dict:
            from karmel.backends.flatpak import FlatpakBackend
            backend = FlatpakBackend(installations, transactions, read_catalogs=False)
            found_items: list[InstalledItem] = []
            for r in refs:
                try:
                    found_items.append(backend.item_for(r, per_user))
                except LookupError:
                    return {"status": "refused", "message": f"{r} is not installed."}
            selected_names = {i.name for i in found_items}
            total_sz = 0
            for item in found_items:
                sim = backend.simulate(item, plan.mode)
                rem = [u for u in sim.used_by if u not in selected_names]
                if rem:
                    return {"status": "refused", "message": f"{item.name} is still used by {', '.join(rem)}."}
                total_sz += sim.space_freed
            unused = backend.unused_refs_for(refs, per_user=per_user)
            return {
                "status": "ok",
                "items": [_fp_item_to_dict(i) for i in found_items],
                "space_freed": total_sz,
                "unused_refs": [_fp_item_to_dict(u) for u in unused if u.flatpak and u.flatpak.ref not in set(refs)],
            }

        verdict = _inspect_fp() if not per_user else run_as_user(user.uid, home, _inspect_fp, _child_env(user))
        if verdict["status"] == "refused":
            raise PlanRejected(verdict["message"])
        for raw_item in verdict["items"]:
            item = _fp_item_from_dict(raw_item)
            selected_items.append(item)
            app_id = item.flatpak.ref.split("/")[1]
            all_names.add(app_id)
            item_meta.append({"item": item.flatpak.ref, "source": "flatpak",
                              "names": sorted({item.name, app_id}), "details": {
                "version": item.version, "build": item.flatpak.commit,
                "origin": item.flatpak.origin, "per_user": item.flatpak.per_user}})
        space_freed += verdict["space_freed"]
        fp_unused_all.extend(_fp_item_from_dict(u) for u in verdict["unused_refs"])

    file_removals: list[FileRemoval] = []
    cleanup_file_removals: dict[Path, FileRemoval] = {}
    if file_targets:
        planner = FilePlanner(root, home)
        owned = package_owned(root)
        cleanup_paths = tuple(Path(p) for p in plan.cleanup_files)
        for src, main in file_targets:
            if src == "appimage" and home not in main.parents:
                raise PlanRejected("An AppImage must be a file inside your home folder.")
            if src == "manual" and not (
                main.parent == root / "opt" or (main.suffix == ".desktop" and main.parent in planner.launcher_dirs)
            ):
                raise PlanRejected("A Manual Install must be a folder directly in /opt, or a launcher in a launcher folder.")
            if home not in main.parents:
                check_system_path(main, root, owned)
        for path in cleanup_paths:
            known = (
                (path.suffix == ".desktop" and path.parent in (*planner.launcher_dirs, *planner.autostart_dirs))
                or (path.suffix in ICON_SUFFIXES and any(d in path.parents for d in planner.icon_dirs))
            )
            if not known or any(path == m for _s, m in file_targets):
                raise PlanRejected(f"{path} is not a launcher, autostart entry or icon that Karmel may remove.")
            if all(s == "appimage" for s, _m in file_targets) and home not in path.parents:
                raise PlanRejected(f"{path} is not a launcher, autostart entry or icon that Karmel may remove.")
            if home not in path.parents:
                check_system_path(path, root, owned)
            else:
                try:
                    _as_user(user, lambda p=path: check_on_disk(p, home))
                except UnsafePath as err:
                    raise PlanRejected(str(err)) from None

        for src, main in file_targets:
            found = _as_user(user, lambda s=src, m=main: _inspect(s, m, (), home, root))
            if found.get("not_appimage"):
                raise PlanRejected(f"{main} is not an AppImage.")
            if found.get("missing"):
                return changed(channel, history)
            if found["cannot_remove"]:
                raise PlanRejected(found["cannot_remove"])
            if found["unsafe"]:
                raise PlanRejected(next(iter(found["unsafe"].values())))
            f_rows = [FileRemoval(Path(p), sz, tr) for p, sz, tr in found["files"]]
            c_rows = [FileRemoval(Path(p), sz, tr) for p, sz, tr in found["cleanup_files"]]
            file_removals.extend(f_rows)
            for r in c_rows:
                cleanup_file_removals.setdefault(r.path, r)
            space_freed += sum(r.size for r in f_rows if not r.to_trash)
            selected_items.append(file_item(src, main))
            all_names.update(found["names"])
            item_meta.append({"item": str(main), "source": src, "details": {"version": "", "path": str(main)}})
        space_freed += sum(r.size for r in cleanup_file_removals.values() if not r.to_trash)
        if extra := set(cleanup_paths) - set(cleanup_file_removals):
            raise PlanRejected(f"{sorted(extra)[0]} is not one of the selected items' launchers or icons.")

    if hits := protected.check((*selected_items, *orphans, *dependents), machine):
        names = ", ".join(h.item.name for h in hits)
        raise PlanRejected(f"This would remove something the computer needs: {names}.", "protected", names=names)

    try:
        user_data = [check_leftover_path(text, home, all_names) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    for snap_name in snap_targets:
        if any(p == home / "snap" / snap_name for p in user_data):
            raise PlanRejected(f"~/snap/{snap_name} is removed by snapd, not by Karmel.")

    by_key = {(i.source.wire, i.flatpak.ref if i.flatpak else (i.file_facts.path if i.file_facts else i.name),
               bool(i.flatpak and i.flatpak.per_user)): i for i in selected_items}
    ordered_items = tuple(by_key[t] for t in plan.targets)
    batch_sim = Simulation(
        orphaned_dependencies=orphans, kept_dependencies=kept_items, dependent_items=dependents,
        space_freed=space_freed, files=tuple(file_removals),
        cleanup_files=tuple(cleanup_file_removals.values()),
        unused_packages=unused_apt, leftover_config=rc_apt, cached_files=cached_apt,
        unused_refs=tuple(fp_unused_all),
    )
    if fingerprint(ordered_items, plan.mode, batch_sim) != plan.fingerprint:
        return changed(channel, history)

    history.orphaned = sorted(i.name for i in orphans)
    history.item_details = item_meta
    if channel.cancel_requested():
        return cancelled(channel, history)
    return PreparedBatch(
        apt_targets=apt_targets, snap_targets=snap_targets, fp_by_scope=fp_by_scope,
        file_targets=file_targets, apt_expected=apt_expected, kept_names=kept_names,
        previewed_apt=previewed_apt, snapd=snapd, snap_backend=snap_backend,
        fp_unused_all=fp_unused_all, user_data=user_data,
    )
