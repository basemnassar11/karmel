"""Batch and cross-Source Removal planning: simulates each Source together and merges the Preview."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import reduce
from operator import or_
from pathlib import Path

from karmel.backends.apt import DESKTOP_METAPACKAGES
from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.backends.footprint import Footprint, apt_footprint, file_footprint, flatpak_footprint, snap_footprint
from karmel.core import protected
from karmel.core.classification import is_application
from karmel.core.leftovers import find_leftover_user_data_many
from karmel.core.model import (
    CleanupKind, CleanupStep, FileRemoval, InstalledItem, Preview, RemovalMode, Simulation, Source,
)
from karmel.core.protected import MachineFacts


def _backend_for(backends: SourceBackend | Mapping[Source, SourceBackend], source: Source) -> SourceBackend:
    if isinstance(backends, Mapping):
        return backends[source]
    if backends.source is not source:
        raise ValueError(f"No backend for {source.label}")
    return backends


def _item_footprint(item: InstalledItem, dependents: Sequence[InstalledItem],
                    orphans: Sequence[InstalledItem], sim: Simulation,
                    root: Path, home: Path | None) -> Footprint:
    if item.source is Source.APT:
        return reduce(or_, (apt_footprint(root, i.name, i.launcher_ids)
                            for i in (item, *orphans, *dependents)))
    if item.source is Source.SNAP:
        return snap_footprint(item.name, item.launcher_ids)
    if item.source is Source.FLATPAK and item.flatpak:
        return flatpak_footprint(item.flatpak.ref.split("/")[1], home or Path("/"))
    if not sim.files:
        return Footprint()
    return file_footprint(sim.files[0].path, (f.path.stem for f in sim.cleanup_files))


def plan_batch_removal(
    backends: SourceBackend | Mapping[Source, SourceBackend],
    items: Sequence[InstalledItem],
    mode: RemovalMode,
    keep: frozenset[str] = frozenset(),
    progress: ProgressFn | None = None,
    cancelled: CancelledFn | None = None,
    *,
    machine: MachineFacts,
    inventory: Iterable[InstalledItem] = (),
    home: Path | None = None,
    system_root: Path | None = None,
    apt_cleanup_steps_fn,
    snap_cleanup_steps_fn,
    flatpak_cleanup_steps_fn,
    file_cleanup_steps_fn,
    left_behind_step_fn,
    metapackage_warning_fn,
    snap_data_warning_fn,
) -> Preview:
    """Plan removing one or more Installed Items across any Sources as a single Operation."""
    selected = tuple(items)
    if not selected:
        raise ValueError("At least one item is required for Removal planning.")

    warnings: list[str] = []
    apt_items = [i for i in selected if i.source is Source.APT]
    snap_items = [i for i in selected if i.source is Source.SNAP]
    flatpak_items = [i for i in selected if i.source is Source.FLATPAK]
    file_items = [i for i in selected if i.source in (Source.APPIMAGE, Source.MANUAL)]

    orphans: tuple[InstalledItem, ...] = ()
    kept: tuple[InstalledItem, ...] = ()
    dependents: tuple[InstalledItem, ...] = ()
    space_freed = 0
    cleanup_steps: list[CleanupStep] = []
    footprints: list[Footprint] = []
    used_by_items: list[tuple[str, tuple[str, ...]]] = []
    cannot_remove_items: list[tuple[str, str]] = []
    files: list[FileRemoval] = []
    cleanup_files_seen: dict[Path, FileRemoval] = {}
    refresh_caches = False

    if apt_items:
        apt_backend = _backend_for(backends, Source.APT)
        apt_names = {i.name for i in apt_items}
        sim = apt_backend.simulate_many(apt_items, mode, keep, progress, cancelled)
        meta = [i for i in apt_items if i.name in DESKTOP_METAPACKAGES]
        if meta:
            extra_keep = keep | {i.name for i in sim.orphaned_dependencies}
            for m in meta:
                extra_keep |= apt_backend.installed_dependencies(m)
            extra_keep -= apt_names
            sim = apt_backend.simulate_many(apt_items, mode, extra_keep, progress, cancelled)
            apps = sum(is_application(replace(i, explicitly_installed=False))
                       for i in sim.kept_dependencies)
            for m in meta:
                warnings.append(metapackage_warning_fn(m.name, apps))
        orphans = sim.orphaned_dependencies
        kept = sim.kept_dependencies
        dependents = sim.dependent_items
        space_freed += sim.space_freed
        cleanup_steps.extend(apt_cleanup_steps_fn(sim, machine))
        if system_root:
            footprints.extend(
                apt_footprint(system_root, i.name, i.launcher_ids)
                for i in (*apt_items, *orphans, *dependents)
            )

    if snap_items:
        snap_backend = _backend_for(backends, Source.SNAP)
        selected_snaps = {i.name for i in snap_items}
        for s in snap_items:
            sim = snap_backend.simulate(s, mode, progress=progress, cancelled=cancelled)
            space_freed += sim.space_freed
            remaining_users = tuple(u for u in sim.used_by if u not in selected_snaps)
            if remaining_users:
                used_by_items.append((s.name, remaining_users))
            warnings.append(snap_data_warning_fn(s.name, mode))
            if system_root:
                footprints.append(snap_footprint(s.name, s.launcher_ids))
        old_revs = snap_backend.old_revisions(besides=selected_snaps)
        if old_revs:
            cleanup_steps.append(CleanupStep(CleanupKind.OLD_SNAP_REVISIONS, old_revs))

    if flatpak_items:
        fp_backend = _backend_for(backends, Source.FLATPAK)
        selected_names = {i.name for i in flatpak_items}
        selected_refs_by_scope = {
            scope: {i.flatpak.ref for i in flatpak_items if i.flatpak and i.flatpak.per_user == scope}
            for scope in (False, True)
        }
        unused_all: list[InstalledItem] = []
        seen_unused: set[tuple[bool, str]] = set()
        for f_item in flatpak_items:
            sim = fp_backend.simulate(f_item, mode, progress=progress, cancelled=cancelled)
            space_freed += sim.space_freed
            remaining_users = tuple(u for u in sim.used_by if u not in selected_names)
            if remaining_users:
                used_by_items.append((f_item.name, remaining_users))
            if system_root and f_item.flatpak:
                footprints.append(flatpak_footprint(f_item.flatpak.ref.split("/")[1], home or Path("/")))
            scope = bool(f_item.flatpak and f_item.flatpak.per_user)
            scope_unused = fp_backend.unused_refs_for(
                [r for r in selected_refs_by_scope[scope]], per_user=scope,
            ) if hasattr(fp_backend, "unused_refs_for") else sim.unused_refs
            for u in scope_unused:
                u_key = (bool(u.flatpak and u.flatpak.per_user), u.flatpak.ref if u.flatpak else u.name)
                if u_key[1] not in selected_refs_by_scope[scope] and u_key not in seen_unused:
                    seen_unused.add(u_key)
                    unused_all.append(u)
        if unused_all:
            cleanup_steps.extend(flatpak_cleanup_steps_fn(Simulation(unused_refs=tuple(unused_all)), machine))

    if file_items:
        for f_item in file_items:
            f_backend = _backend_for(backends, f_item.source)
            sim = f_backend.simulate(f_item, mode, progress=progress, cancelled=cancelled)
            if sim.cannot_remove:
                cannot_remove_items.append((f_item.name, sim.cannot_remove))
            space_freed += sim.space_freed
            files.extend(sim.files)
            for cf in sim.cleanup_files:
                cleanup_files_seen.setdefault(cf.path, cf)
            refresh_caches = refresh_caches or sim.refresh_caches
            if system_root and sim.files:
                footprints.append(file_footprint(sim.files[0].path, (f.path.stem for f in sim.cleanup_files)))
        if cleanup_files_seen:
            cleanup_steps.extend(file_cleanup_steps_fn(
                Simulation(cleanup_files=tuple(cleanup_files_seen.values()))))

    if system_root:
        combined_fp = reduce(or_, footprints, Footprint())
        cleanup_steps.extend(left_behind_step_fn(system_root, home, combined_fp))

    leftovers = find_leftover_user_data_many(selected, inventory, home, mode) if home else ()
    if snap_items and home:
        snap_homes = {home / "snap" / s.name for s in snap_items}
        leftovers = tuple(e for e in leftovers if e.path not in snap_homes)

    all_removing = (*selected, *orphans, *dependents)
    flat_used_by = tuple(sorted({u for _name, users in used_by_items for u in users}))
    cannot_remove = "; ".join(reason for _name, reason in cannot_remove_items)
    if len(cannot_remove_items) == 1:
        cannot_remove = cannot_remove_items[0][1]

    return Preview(
        item=selected[0],
        items=selected,
        mode=mode,
        orphaned_dependencies=orphans,
        kept_dependencies=kept,
        dependent_items=dependents,
        space_freed=space_freed,
        protected_hits=protected.check(all_removing, machine),
        warnings=tuple(warnings),
        leftover_user_data=leftovers,
        files=tuple(files),
        cleanup_files=tuple(cleanup_files_seen.values()),
        refresh_caches=refresh_caches,
        cannot_remove=cannot_remove,
        cannot_remove_items=tuple(cannot_remove_items),
        used_by=flat_used_by,
        used_by_items=tuple(used_by_items),
        cleanup_steps=tuple(cleanup_steps),
    )
