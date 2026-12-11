"""Removal planning: ask the Source's own resolver, then check and build the Preview."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import reduce
from operator import or_
from pathlib import Path

from karmel.backends.apt import DESKTOP_METAPACKAGES
from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.core import protected
from karmel.core.batch_planning import plan_batch_removal
from karmel.core.classification import is_application
from karmel.backends.footprint import Footprint, apt_footprint, file_footprint, flatpak_footprint, snap_footprint
from karmel.backends.left_behind import find_left_behind
from karmel.core.leftovers import find_leftover_user_data
from karmel.core.model import (
    CleanupEntry, CleanupKind, CleanupStep, InstalledItem, LeftBehindEntry, Preview, RemovalMode, Simulation, Source,
)
from karmel.core.protected import MachineFacts
from karmel.i18n import _



def plan_removal(
    backend: SourceBackend | Mapping[Source, SourceBackend],
    item: InstalledItem | Sequence[InstalledItem],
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
    """Simulate removing one or more items; `keep` names Orphaned Dependencies the user unticked."""
    if not isinstance(item, InstalledItem):
        return plan_batch_removal(
            backend, item, mode, keep, progress, cancelled,
            machine=machine, inventory=inventory, home=home, system_root=system_root,
            apt_cleanup_steps_fn=apt_cleanup_steps,
            snap_cleanup_steps_fn=snap_cleanup_steps,
            flatpak_cleanup_steps_fn=flatpak_cleanup_steps,
            file_cleanup_steps_fn=_file_cleanup_steps,
            left_behind_step_fn=left_behind_step,
            metapackage_warning_fn=_metapackage_warning,
            snap_data_warning_fn=_snap_data_warning,
        )
    if isinstance(backend, Mapping):
        backend = backend[item.source]
    sim = backend.simulate(item, mode, keep, progress, cancelled)
    warnings: tuple[str, ...] = ()
    if item.source is Source.APT and item.name in DESKTOP_METAPACKAGES:
        # Keep everything it pulled in, orphan or not: re-plan with all of it unticked.
        keep = keep | {i.name for i in sim.orphaned_dependencies} | backend.installed_dependencies(item)
        sim = backend.simulate(item, mode, keep, progress, cancelled)
        # Judge each as it was before the plan marked it Explicitly Installed.
        apps = sum(is_application(replace(i, explicitly_installed=False))
                   for i in sim.kept_dependencies)
        warnings = (_metapackage_warning(item.name, apps),)
    leftovers = find_leftover_user_data(item, inventory, home, mode) if home else ()
    if item.source is Source.SNAP:
        # snapd deletes ~/snap/<name> itself whatever is ticked, so it is a warning, not a tick.
        warnings = (_snap_data_warning(item.name, mode),)
        leftovers = tuple(e for e in leftovers if e.path != home / "snap" / item.name)
    return Preview(
        item=item,
        mode=mode,
        orphaned_dependencies=sim.orphaned_dependencies,
        kept_dependencies=sim.kept_dependencies,
        dependent_items=sim.dependent_items,
        space_freed=sim.space_freed,
        protected_hits=protected.check(
            (item, *sim.orphaned_dependencies, *sim.dependent_items), machine),
        warnings=warnings,
        files=sim.files,
        cleanup_files=sim.cleanup_files,
        refresh_caches=sim.refresh_caches,
        cannot_remove=sim.cannot_remove,
        leftover_user_data=leftovers,
        used_by=sim.used_by,
        cleanup_steps=(
            *_cleanup_steps(item, sim, machine),
            *(left_behind_step(system_root, home, _footprint(item, sim, system_root, home)) if system_root else ()),
        ),
    )


def left_behind_step(root: Path, home: Path | None, footprint: Footprint | None = None) -> tuple[CleanupStep, ...]:
    """The Left-behind Entries: those dangling now, and (given the removed item's Footprint) those this
    Removal will leave dangling. The helper acts on what is listed here and nothing else."""
    now = set(find_left_behind(root, home))

    def entry(e: LeftBehindEntry) -> CleanupEntry:
        detail = f"{e.kind.value}: {e.detail}" if e.detail else e.kind.value
        if e not in now:
            detail = _("{entry} (will be left dangling by this Removal)").format(entry=detail)
        return CleanupEntry(str(e.path), 0, detail, left_behind=e)

    found = find_left_behind(root, home, footprint) if footprint else tuple(now)
    return (CleanupStep(CleanupKind.LEFT_BEHIND, tuple(entry(e) for e in found)),)


def _footprint(item: InstalledItem, sim: Simulation, root: Path, home: Path | None) -> Footprint:
    """What the Removal takes off the machine, by Source: the files its entries would point into."""
    if item.source is Source.APT:
        return reduce(or_, (apt_footprint(root, i.name, i.launcher_ids)
                            for i in (item, *sim.orphaned_dependencies, *sim.dependent_items)))
    if item.source is Source.SNAP:
        return snap_footprint(item.name, item.launcher_ids)
    if item.source is Source.FLATPAK and item.flatpak:
        return flatpak_footprint(item.flatpak.ref.split("/")[1], home or Path("/"))
    if not sim.files:
        return Footprint()
    main = sim.files[0].path
    return file_footprint(main, (f.path.stem for f in sim.cleanup_files))


def _cleanup_steps(
    item: InstalledItem, sim: Simulation, machine: MachineFacts,
) -> tuple[CleanupStep, ...]:
    """The item's Source's Cleanup Steps, each checked against the Protected Item rules on its own."""
    if item.source is Source.SNAP:
        return snap_cleanup_steps(sim)
    if item.source is Source.APT:
        return apt_cleanup_steps(sim, machine)
    if item.source is Source.FLATPAK:
        return flatpak_cleanup_steps(sim, machine)
    return _file_cleanup_steps(sim)


def snap_cleanup_steps(sim: Simulation) -> tuple[CleanupStep, ...]:
    # Old revisions of other snaps are never an item, so nothing protected can be in them.
    return (CleanupStep(CleanupKind.OLD_SNAP_REVISIONS, sim.old_revisions),) if sim.old_revisions else ()


def apt_cleanup_steps(sim: Simulation, machine: MachineFacts) -> tuple[CleanupStep, ...]:
    def entries(items):
        return tuple(CleanupEntry(i.name, i.installed_size) for i in items)

    return (
        CleanupStep(CleanupKind.UNUSED_PACKAGES, entries(sim.unused_packages),
                    protected.check(sim.unused_packages, machine)),
        CleanupStep(CleanupKind.LEFTOVER_CONFIG, entries(sim.leftover_config),
                    protected.check(sim.leftover_config, machine)),
        CleanupStep(CleanupKind.PACKAGE_CACHE, sim.cached_files),
    )


def _file_cleanup_steps(sim: Simulation) -> tuple[CleanupStep, ...]:
    """AppImage and Manual Install: one step for the launcher, autostart entry and icons."""
    if not sim.cleanup_files:
        return ()
    return (CleanupStep(CleanupKind.LAUNCHERS_AND_ICONS,
                        tuple(CleanupEntry(str(f.path), f.size) for f in sim.cleanup_files)),)


def flatpak_cleanup_steps(sim: Simulation, machine: MachineFacts) -> tuple[CleanupStep, ...]:
    entries = tuple(
        CleanupEntry(i.name, i.installed_size,
                     _("User installation") if i.flatpak.per_user else _("System installation"))
        for i in sim.unused_refs)
    return (CleanupStep(CleanupKind.UNUSED_RUNTIMES, entries, protected.check(sim.unused_refs, machine)),)


def _metapackage_warning(name: str, apps: int) -> str:
    # ponytail: no ngettext until translations start.
    kept = _("1 app") if apps == 1 else _("{n} apps").format(n=apps)
    return _(
        "{name} only exists to install a whole desktop. Removing it keeps {kept} and the "
        "packages they need, marked as installed by you. Future upgrades will no longer "
        "remove or replace them when Ubuntu changes the desktop, so they behave differently."
    ).format(name=name, kept=kept)


def _snap_data_warning(name: str, mode: RemovalMode) -> str:
    """ADR 0003: say plainly that snapd deletes the data, and whether a backup is kept."""
    if mode is RemovalMode.REMOVE_COMPLETELY:
        return _(
            "Removing {name} deletes its data in ~/snap/{name}. No backup is kept."
        ).format(name=name)
    return _(
        "Removing {name} deletes its data in ~/snap/{name}. snapd keeps a backup snapshot "
        "for 31 days."
    ).format(name=name)
