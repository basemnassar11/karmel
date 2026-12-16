"""The one Removal derivation: per-Source reads in, one complete Removal Facts record out.

The window and the privileged helper both gather the reads and call this pure function.
It does no I/O, no privilege work and no History writing; the window and the helper are
the two adapters at the seam.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.core.model import (
    CleanupEntry, CleanupKind, CleanupStep, FileRemoval, InstalledItem, ItemIdentity,
    ProtectedHit, RemovalMode, Simulation, Source, item_data_names, item_identity,
)
from karmel.core.protected import MachineFacts
from karmel.i18n import _


@dataclass(frozen=True)
class RemovalRequest:
    """What the user asked to remove, and the Orphaned Dependencies they chose to keep."""

    items: tuple[InstalledItem, ...]
    mode: RemovalMode
    keep: frozenset[str] = frozenset()


@dataclass(frozen=True)
class AptRead:
    """APT's batch simulation, plus any window-side warnings (the Desktop Metapackage note)."""

    simulation: Simulation
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class SnapRead:
    """One simulation per selected snap, and snapd's disabled revisions of the other snaps."""

    simulations: Mapping[ItemIdentity, Simulation]
    old_revisions: tuple[CleanupEntry, ...] = ()


@dataclass(frozen=True)
class FlatpakRead:
    """One simulation per selected Flatpak, and libflatpak's unused refs for that installation."""

    simulations: Mapping[ItemIdentity, Simulation]
    unused_refs: tuple[InstalledItem, ...] = ()


@dataclass(frozen=True)
class FileRead:
    """One simulation per selected AppImage or Manual Install."""

    simulations: Mapping[ItemIdentity, Simulation]


@dataclass(frozen=True)
class SourceReads:
    """What the window or the helper read from each Source; a Source with no items is None."""

    apt: AptRead | None = None
    snap: SnapRead | None = None
    flatpak: FlatpakRead | None = None
    files: FileRead | None = None


@dataclass(frozen=True)
class ExecutionFacts:
    """The order the helper changes things in: APT, Snap, Flatpak, files, then unused refs."""

    apt_targets: tuple[InstalledItem, ...] = ()
    snap_targets: tuple[InstalledItem, ...] = ()
    flatpak_system: tuple[InstalledItem, ...] = ()
    flatpak_user: tuple[InstalledItem, ...] = ()
    file_targets: tuple[InstalledItem, ...] = ()
    unused_refs: tuple[InstalledItem, ...] = ()


def previewed_apt_sets(
    unused_packages: Iterable[str], leftover_config: Iterable[str],
) -> dict[str, frozenset[str]]:
    """The two APT package-step name sets, for the helper's fresh re-check."""
    return {
        "unused_packages": frozenset(unused_packages),
        "leftover_config": frozenset(leftover_config),
    }


def flatpak_details(item: InstalledItem) -> dict:
    """The History details for a Flatpak Removal: what a Reinstall needs, plus its AppStream name."""
    assert item.flatpak is not None
    details = {
        "version": item.version, "build": item.flatpak.commit,
        "origin": item.flatpak.origin, "per_user": item.flatpak.per_user,
    }
    if item.display_name:
        details["name"] = item.display_name
    return details


@dataclass(frozen=True)
class RemovalFacts:
    """The complete simulated result of a Removal: the Preview and the helper's execution
    list are both projections of this record. Never shown to the user."""

    selected: tuple[InstalledItem, ...]
    mode: RemovalMode
    orphaned_dependencies: tuple[InstalledItem, ...] = ()
    kept_dependencies: tuple[InstalledItem, ...] = ()
    dependent_items: tuple[InstalledItem, ...] = ()
    space_freed: int = 0
    files: tuple[FileRemoval, ...] = ()
    cleanup_files: tuple[FileRemoval, ...] = ()
    refresh_caches: bool = False
    cleanup_steps: tuple[CleanupStep, ...] = ()
    warnings: tuple[str, ...] = ()
    protected_hits: tuple[ProtectedHit, ...] = ()
    used_by: tuple[str, ...] = ()
    used_by_items: tuple[tuple[str, tuple[str, ...]], ...] = ()
    cannot_remove: str = ""
    cannot_remove_items: tuple[tuple[str, str], ...] = ()
    execution: ExecutionFacts = ExecutionFacts()
    fingerprint: str = ""

    @property
    def apt_expected(self) -> set[str]:
        """The APT packages the Removal must leave gone: the items, their orphans and dependents."""
        return {
            i.name for i in (*self.selected, *self.orphaned_dependencies, *self.dependent_items)
            if i.source is Source.APT
        }

    @property
    def kept_names(self) -> tuple[str, ...]:
        return tuple(sorted(i.name for i in self.kept_dependencies))

    @property
    def previewed_apt(self) -> dict[str, frozenset[str]]:
        """The package names the two APT package steps showed, for the helper's fresh re-check."""
        return previewed_apt_sets(
            (e.name for step in self.cleanup_steps
             if step.kind is CleanupKind.UNUSED_PACKAGES for e in step.entries),
            (e.name for step in self.cleanup_steps
             if step.kind is CleanupKind.LEFTOVER_CONFIG for e in step.entries),
        )

    @property
    def all_names(self) -> set[str]:
        """The names the selected items' Leftover User Data may carry, for the helper's path check."""
        names: set[str] = set()
        for item in self.selected:
            names |= item_data_names(item)
            if item.flatpak:
                names.add(item.flatpak.ref.split("/")[1])
        return names

    @property
    def all_labels(self) -> tuple[str, ...]:
        """The labels the helper's fail-fast messages name, in execution order."""
        labels = ["APT packages"] if self.execution.apt_targets else []
        labels.extend(i.name for i in self.execution.snap_targets)
        labels.extend(
            i.flatpak.ref.split("/")[1]
            for i in (*self.execution.flatpak_system, *self.execution.flatpak_user)
            if i.flatpak
        )
        labels.extend(i.name for i in self.execution.file_targets)
        return tuple(labels)

    @property
    def item_details(self) -> list[dict]:
        """The per-item facts History records, so a Reinstall knows what it is restoring."""
        details: list[dict] = []
        for item in self.selected:
            if item.source is Source.APT:
                details.append({
                    "item": item.name, "source": "apt",
                    "names": sorted(item_data_names(item)),
                    "details": {"version": item.version, "build": item.version},
                })
            elif item.source is Source.SNAP:
                details.append({
                    "item": item.name, "source": "snap",
                    "names": sorted(item_data_names(item)),
                    "details": {
                        "version": item.version, "build": item.version, "channel": item.channel,
                        "confinement": item.snap.confinement if item.snap else "",
                        "devmode": item.snap.devmode if item.snap else False,
                    },
                })
            elif item.source is Source.FLATPAK and item.flatpak:
                app_id = item.flatpak.ref.split("/")[1]
                details.append({
                    "item": item.flatpak.ref, "source": "flatpak",
                    "names": sorted({item.name, app_id}),
                    "details": flatpak_details(item),
                })
            else:
                path = item_identity(item).key
                details.append({
                    "item": path, "source": item.source.wire,
                    "details": {"version": "", "path": path},
                })
        return details


def derive_removal(request: RemovalRequest, reads: SourceReads, machine: MachineFacts) -> RemovalFacts:
    """Merge the per-Source reads into one complete result. Pure: nothing is read or changed."""
    selected = request.items
    if not selected:
        raise ValueError("At least one item is required for Removal planning.")

    apt_items = tuple(i for i in selected if i.source is Source.APT)
    snap_items = tuple(i for i in selected if i.source is Source.SNAP)
    flatpak_items = tuple(i for i in selected if i.source is Source.FLATPAK)
    file_items = tuple(i for i in selected if i.source in (Source.APPIMAGE, Source.MANUAL))

    orphans: tuple[InstalledItem, ...] = ()
    kept: tuple[InstalledItem, ...] = ()
    dependents: tuple[InstalledItem, ...] = ()
    space_freed = 0
    cleanup_steps: list[CleanupStep] = []
    used_by_items: list[tuple[str, tuple[str, ...]]] = []
    cannot_remove_items: list[tuple[str, str]] = []
    files: list[FileRemoval] = []
    cleanup_files_seen: dict[Path, FileRemoval] = {}
    refresh_caches = False
    warnings: list[str] = []

    if apt_items:
        if reads.apt is None:
            raise ValueError("An APT Removal needs an AptRead.")
        sim = reads.apt.simulation
        orphans = sim.orphaned_dependencies
        kept = sim.kept_dependencies
        dependents = sim.dependent_items
        if request.keep and not request.keep <= {i.name for i in kept}:
            raise ValueError("The APT read did not keep every dependency the request named.")
        space_freed += sim.space_freed
        cleanup_steps.extend(apt_cleanup_steps(sim, machine))
        warnings.extend(reads.apt.warnings)

    snap_targets: tuple[InstalledItem, ...] = ()
    if snap_items:
        if reads.snap is None:
            raise ValueError("A Snap Removal needs a SnapRead.")
        selected_snaps = {i.name for i in snap_items}
        dependencies: dict[str, set[str]] = {}
        for item in snap_items:
            sim = reads.snap.simulations[item_identity(item)]
            space_freed += sim.space_freed
            remaining_users = tuple(u for u in sim.used_by if u not in selected_snaps)
            if remaining_users:
                used_by_items.append((item.name, remaining_users))
            warnings.append(snap_data_warning(item.name, request.mode))
            dependencies[item.name] = {u for u in sim.used_by if u in selected_snaps}
        cleanup_steps.extend(snap_cleanup_steps(
            Simulation(old_revisions=reads.snap.old_revisions)))
        # Remove content consumers before the content slot providers they use.
        remaining_snaps = list(snap_items)
        ordered: list[InstalledItem] = []
        ordered_names: set[str] = set()
        while remaining_snaps:
            ready = [s for s in remaining_snaps if not (dependencies[s.name] - ordered_names)]
            picked = ready[0] if ready else remaining_snaps[0]
            ordered.append(picked)
            ordered_names.add(picked.name)
            remaining_snaps.remove(picked)
        snap_targets = tuple(ordered)

    system_targets: list[InstalledItem] = []
    user_targets: list[InstalledItem] = []
    unused_refs: list[InstalledItem] = []
    if flatpak_items:
        if reads.flatpak is None:
            raise ValueError("A Flatpak Removal needs a FlatpakRead.")
        selected_names_by_scope = {False: set(), True: set()}
        for item in flatpak_items:
            selected_names_by_scope[bool(item.flatpak and item.flatpak.per_user)].add(item.name)
        for item in flatpak_items:
            sim = reads.flatpak.simulations[item_identity(item)]
            space_freed += sim.space_freed
            scope = bool(item.flatpak and item.flatpak.per_user)
            remaining_users = tuple(
                u for u in sim.used_by if u not in selected_names_by_scope[scope])
            if remaining_users:
                used_by_items.append((item.name, remaining_users))
        selected_ids = {item_identity(i) for i in flatpak_items}
        seen_unused: set[ItemIdentity] = set()
        for unused in reads.flatpak.unused_refs:
            identity = item_identity(unused)
            if identity in selected_ids or identity in seen_unused:
                continue
            seen_unused.add(identity)
            unused_refs.append(unused)
        if unused_refs:
            cleanup_steps.extend(
                flatpak_cleanup_steps(Simulation(unused_refs=tuple(unused_refs)), machine))
        for scope, targets in ((False, system_targets), (True, user_targets)):
            # Remove apps before runtimes so co-selected runtimes are unused when removed.
            targets.extend(sorted(
                (i for i in flatpak_items if bool(i.flatpak and i.flatpak.per_user) == scope),
                key=lambda i: (0 if i.flatpak and i.flatpak.ref.startswith("app/") else 1,
                               i.flatpak.ref if i.flatpak else ""),
            ))

    if file_items:
        if reads.files is None:
            raise ValueError("An AppImage or Manual Install Removal needs a FileRead.")
        for item in file_items:
            sim = reads.files.simulations[item_identity(item)]
            if sim.cannot_remove:
                cannot_remove_items.append((item.name, sim.cannot_remove))
            space_freed += sum(f.size for f in sim.files if not f.to_trash)
            files.extend(sim.files)
            for cleanup_file in sim.cleanup_files:
                cleanup_files_seen.setdefault(cleanup_file.path, cleanup_file)
            refresh_caches = refresh_caches or sim.refresh_caches
        space_freed += sum(f.size for f in cleanup_files_seen.values() if not f.to_trash)
        if cleanup_files_seen:
            cleanup_steps.extend(file_cleanup_steps(
                Simulation(cleanup_files=tuple(cleanup_files_seen.values()))))

    all_removing = (*selected, *orphans, *dependents)
    hits = protected.check(all_removing, machine)
    flat_used_by = tuple(sorted({u for _name, users in used_by_items for u in users}))
    cannot_remove = "; ".join(reason for _name, reason in cannot_remove_items)
    if len(cannot_remove_items) == 1:
        cannot_remove = cannot_remove_items[0][1]

    execution = ExecutionFacts(
        apt_targets=apt_items,
        snap_targets=snap_targets,
        flatpak_system=tuple(system_targets),
        flatpak_user=tuple(user_targets),
        file_targets=file_items,
        unused_refs=tuple(unused_refs),
    )
    facts = RemovalFacts(
        selected=tuple(selected),
        mode=request.mode,
        orphaned_dependencies=orphans,
        kept_dependencies=kept,
        dependent_items=dependents,
        space_freed=space_freed,
        files=tuple(files),
        cleanup_files=tuple(cleanup_files_seen.values()),
        refresh_caches=refresh_caches,
        cleanup_steps=tuple(cleanup_steps),
        warnings=tuple(warnings),
        protected_hits=hits,
        used_by=flat_used_by,
        used_by_items=tuple(used_by_items),
        cannot_remove=cannot_remove,
        cannot_remove_items=tuple(cannot_remove_items),
        execution=execution,
    )
    return replace(facts, fingerprint=fingerprint(facts.selected, facts.mode, facts))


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


def file_cleanup_steps(sim: Simulation) -> tuple[CleanupStep, ...]:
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


def snap_data_warning(name: str, mode: RemovalMode) -> str:
    """ADR 0003: say plainly that snapd deletes the data, and whether a backup is kept."""
    if mode is RemovalMode.REMOVE_COMPLETELY:
        return _(
            "Removing {name} deletes its data in ~/snap/{name}. No backup is kept."
        ).format(name=name)
    return _(
        "Removing {name} deletes its data in ~/snap/{name}. snapd keeps a backup snapshot "
        "for 31 days."
    ).format(name=name)
