"""Batch and cross-Source Removal planning: read each Source, derive the facts, project the Preview."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import reduce
from operator import or_
from pathlib import Path

from karmel.backends.apt import DESKTOP_METAPACKAGES
from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.backends.footprint import Footprint, apt_footprint, file_footprint, flatpak_footprint, snap_footprint
from karmel.core.classification import is_application
from karmel.core.leftovers import find_leftover_user_data_many
from karmel.core.model import InstalledItem, Preview, RemovalMode, Source, item_identity
from karmel.core.protected import MachineFacts
from karmel.core.removal import (
    AptRead, FileRead, FlatpakRead, RemovalFacts, RemovalRequest, SnapRead, SourceReads, derive_removal,
)


def _backend_for(backends: SourceBackend | Mapping[Source, SourceBackend], source: Source) -> SourceBackend:
    if isinstance(backends, Mapping):
        return backends[source]
    if backends.source is not source:
        raise ValueError(f"No backend for {source.label}")
    return backends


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
) -> Preview:
    """Plan removing one or more Installed Items across any Sources as a single Operation."""
    from karmel.core.planning import left_behind_step

    selected = tuple(items)
    if not selected:
        raise ValueError("At least one item is required for Removal planning.")

    reads = _read_sources(backends, selected, mode, keep, progress, cancelled)
    facts = derive_removal(RemovalRequest(selected, mode, keep), reads, machine)

    cleanup_steps = facts.cleanup_steps
    if system_root:
        cleanup_steps = (*cleanup_steps, *left_behind_step(
            system_root, home, _footprint(facts, reads, system_root, home)))

    leftovers = find_leftover_user_data_many(selected, inventory, home, mode) if home else ()
    if home:
        snap_homes = {home / "snap" / item.name for item in selected if item.source is Source.SNAP}
        leftovers = tuple(e for e in leftovers if e.path not in snap_homes)

    return Preview(
        item=selected[0],
        items=selected,
        mode=mode,
        orphaned_dependencies=facts.orphaned_dependencies,
        kept_dependencies=facts.kept_dependencies,
        dependent_items=facts.dependent_items,
        space_freed=facts.space_freed,
        protected_hits=facts.protected_hits,
        warnings=facts.warnings,
        leftover_user_data=leftovers,
        files=facts.files,
        cleanup_files=facts.cleanup_files,
        refresh_caches=facts.refresh_caches,
        cannot_remove=facts.cannot_remove,
        cannot_remove_items=facts.cannot_remove_items,
        used_by=facts.used_by,
        used_by_items=facts.used_by_items,
        cleanup_steps=cleanup_steps,
        fingerprint=facts.fingerprint,
    )


def _read_sources(
    backends: SourceBackend | Mapping[Source, SourceBackend],
    selected: tuple[InstalledItem, ...],
    mode: RemovalMode,
    keep: frozenset[str],
    progress: ProgressFn | None,
    cancelled: CancelledFn | None,
) -> SourceReads:
    """Gather what each Source says about the selected items. The only I/O in this module."""
    from karmel.core.planning import _metapackage_warning

    reads = SourceReads()
    apt_items = [i for i in selected if i.source is Source.APT]
    snap_items = [i for i in selected if i.source is Source.SNAP]
    flatpak_items = [i for i in selected if i.source is Source.FLATPAK]
    file_items = [i for i in selected if i.source in (Source.APPIMAGE, Source.MANUAL)]

    if apt_items:
        apt_backend = _backend_for(backends, Source.APT)
        apt_names = {i.name for i in apt_items}
        sim = apt_backend.simulate_many(apt_items, mode, keep, progress, cancelled)
        warnings: list[str] = []
        meta = [i for i in apt_items if i.name in DESKTOP_METAPACKAGES]
        if meta:
            meta_deps = set().union(*(apt_backend.installed_dependencies(m) for m in meta))
            extra_keep = (keep | meta_deps) - apt_names
            sim = apt_backend.simulate_many(apt_items, mode, extra_keep, progress, cancelled)
            apps = sum(is_application(replace(i, explicitly_installed=False))
                       for i in sim.kept_dependencies if i.name in meta_deps)
            for metapackage in meta:
                warnings.append(_metapackage_warning(metapackage.name, apps))
        reads = replace(reads, apt=AptRead(sim, tuple(warnings)))

    if snap_items:
        snap_backend = _backend_for(backends, Source.SNAP)
        selected_snaps = {i.name for i in snap_items}
        simulations = {
            item_identity(item): snap_backend.simulate(
                item, mode, progress=progress, cancelled=cancelled)
            for item in snap_items
        }
        old_revisions = snap_backend.old_revisions(besides=selected_snaps)
        reads = replace(reads, snap=SnapRead(simulations, old_revisions))

    if flatpak_items:
        flatpak_backend = _backend_for(backends, Source.FLATPAK)
        simulations = {
            item_identity(item): flatpak_backend.simulate(
                item, mode, progress=progress, cancelled=cancelled)
            for item in flatpak_items
        }
        unused: list[InstalledItem] = []
        if hasattr(flatpak_backend, "unused_refs_for"):
            for scope in (False, True):
                refs = [i.flatpak.ref for i in flatpak_items if i.flatpak and i.flatpak.per_user == scope]
                if refs:
                    unused.extend(flatpak_backend.unused_refs_for(refs, per_user=scope))
        else:
            for item in flatpak_items:
                unused.extend(simulations[item_identity(item)].unused_refs)
        reads = replace(reads, flatpak=FlatpakRead(simulations, tuple(unused)))

    if file_items:
        simulations = {}
        for item in file_items:
            backend = _backend_for(backends, item.source)
            simulations[item_identity(item)] = backend.simulate(
                item, mode, progress=progress, cancelled=cancelled)
        reads = replace(reads, files=FileRead(simulations))

    return reads


def _footprint(
    facts: RemovalFacts, reads: SourceReads, root: Path, home: Path | None,
) -> Footprint:
    """What the Removal takes off the machine, so the Left-behind Entries step can see what it leaves dangling."""
    footprints: list[Footprint] = []
    for item in facts.selected:
        if item.source is Source.APT:
            footprints.append(apt_footprint(root, item.name, item.launcher_ids))
        elif item.source is Source.SNAP:
            footprints.append(snap_footprint(item.name, item.launcher_ids))
        elif item.source is Source.FLATPAK and item.flatpak:
            footprints.append(flatpak_footprint(item.flatpak.ref.split("/")[1], home or Path("/")))
    for item in (*facts.orphaned_dependencies, *facts.dependent_items):
        if item.source is Source.APT:
            footprints.append(apt_footprint(root, item.name, item.launcher_ids))
    if reads.files:
        for item in facts.execution.file_targets:
            sim = reads.files.simulations.get(item_identity(item))
            if sim and sim.files:
                footprints.append(
                    file_footprint(sim.files[0].path, (f.path.stem for f in sim.cleanup_files)))
    return reduce(or_, footprints, Footprint())
