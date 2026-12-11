"""Preparing, re-simulation, and fingerprint verification for multi-item Removals."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.backends.base import SimulationCancelled
from karmel.backends.file_removal import ICON_SUFFIXES, FilePlanner
from karmel.backends.manual import package_owned
from karmel.backends.snap import SnapBackend
from karmel.core.model import (
    FileRemoval, FlatpakFacts, FlatpakKind, InstalledItem, ItemIdentity, Simulation, Source, item_identity,
)
from karmel.core.removal import (
    AptRead, FileRead, FlatpakRead, RemovalFacts, RemovalRequest, SnapRead, SourceReads, derive_removal,
)
from karmel.helper.apt_system import LockBusy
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
    facts: RemovalFacts
    snapd: SnapdClient | None
    snap_backend: SnapBackend | None
    user_data: list[Path]

    @property
    def apt_targets(self) -> list[str]:
        return [i.name for i in self.facts.execution.apt_targets]

    @property
    def snap_targets(self) -> list[str]:
        return [i.name for i in self.facts.execution.snap_targets]

    @property
    def fp_by_scope(self) -> dict[bool, list[str]]:
        return {
            False: [i.flatpak.ref for i in self.facts.execution.flatpak_system],
            True: [i.flatpak.ref for i in self.facts.execution.flatpak_user],
        }

    @property
    def file_targets(self) -> list[tuple[str, Path]]:
        return [(i.source.wire, Path(item_identity(i).key)) for i in self.facts.execution.file_targets]

    @property
    def apt_expected(self) -> set[str]:
        return self.facts.apt_expected

    @property
    def kept_names(self) -> list[str]:
        return list(self.facts.kept_names)

    @property
    def previewed_apt(self) -> dict[str, frozenset[str]]:
        return self.facts.previewed_apt

    @property
    def fp_unused_all(self) -> list[InstalledItem]:
        return list(self.facts.execution.unused_refs)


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
    """Re-read every Source, derive the Removal Facts, and verify the batch fingerprint."""
    plan, channel, history, user, system = run.plan, run.channel, run.history, run.user, run.system
    root, home = run.root, user.home
    machine = machine_facts(run)
    channel.emit("phase", phase="preparing", cancellable=True)

    targets = [ItemIdentity(Source.from_wire(src), ident, per_user) for src, ident, per_user in plan.targets]
    apt_targets = [t for t in targets if t.source is Source.APT]
    snap_targets = [t for t in targets if t.source is Source.SNAP]
    fp_targets = [t for t in targets if t.source is Source.FLATPAK]
    file_targets = [t for t in targets if t.source in (Source.APPIMAGE, Source.MANUAL)]
    cleanup_paths = tuple(Path(p) for p in plan.cleanup_files)

    selected: list[InstalledItem] = []
    reads = SourceReads()
    snapd: SnapdClient | None = None
    snap_backend: SnapBackend | None = None

    if apt_targets:
        apt_backend = AptBackend(system.root)
        names = [t.key for t in apt_targets]
        installed = apt_backend.installed_items((*names, *plan.mark_explicit))
        for wanted in (*names, *plan.mark_explicit):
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
        apt_items = [installed[n] for n in names]
        try:
            apt_sim = apt_backend.simulate_many(
                apt_items, plan.mode, frozenset(plan.mark_explicit),
                lambda d, t: channel.emit("progress", done=d, total=t), channel.cancel_requested,
            )
        except SimulationCancelled:
            return cancelled(channel, history)
        reads = replace(reads, apt=AptRead(apt_sim))
        selected.extend(apt_items)

    if snap_targets:
        socket = snap_socket(run.test_root, run.environ)
        snap_backend = SnapBackend(socket)
        snapd = SnapdClient(socket, 0.01 if run.test_root else 0.5)
        try:
            installed_snaps = {i.name: i for i in snap_backend.list_items()}
        except _UNREADABLE:
            raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
        selected_snap_set = {t.key for t in snap_targets}
        simulations: dict[ItemIdentity, Simulation] = {}
        for target in snap_targets:
            item = installed_snaps.get(target.key)
            if item is None:
                raise PlanRejected(f"{target.key} is not installed.")
            try:
                simulations[item_identity(item)] = snap_backend.simulate(item, plan.mode)
            except _UNREADABLE:
                raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
            selected.append(item)
        try:
            disabled = snap_backend.old_revisions(besides=selected_snap_set)
        except _UNREADABLE:
            raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
        if not only_disabled(plan.old_revisions, disabled):
            return changed(channel, history)
        reads = replace(reads, snap=SnapRead(simulations, disabled))

    if fp_targets:
        simulations: dict[ItemIdentity, Simulation] = {}
        unused_all: list[InstalledItem] = []
        for per_user in (False, True):
            refs = [t.key for t in fp_targets if t.per_user == per_user]
            if not refs:
                continue
            installations, transactions = _libflatpak(per_user, run.test_root, run.environ)

            def _inspect_fp() -> dict:
                from karmel.backends.flatpak import FlatpakBackend
                backend = FlatpakBackend(installations, transactions, read_catalogs=False)
                items = []
                for ref in refs:
                    try:
                        item = backend.item_for(ref, per_user)
                    except LookupError:
                        return {"status": "refused", "message": f"{ref} is not installed."}
                    sim = backend.simulate(item, plan.mode)
                    items.append({
                        "item": _fp_item_to_dict(item),
                        "space_freed": sim.space_freed,
                        "used_by": list(sim.used_by),
                    })
                unused = backend.unused_refs_for(refs, per_user=per_user)
                return {
                    "status": "ok",
                    "items": items,
                    "unused_refs": [
                        _fp_item_to_dict(u) for u in unused
                        if u.flatpak and u.flatpak.ref not in set(refs)
                    ],
                }

            verdict = _inspect_fp() if not per_user else run_as_user(
                user.uid, home, _inspect_fp, _child_env(user))
            if verdict["status"] == "refused":
                raise PlanRejected(verdict["message"])
            for raw in verdict["items"]:
                item = _fp_item_from_dict(raw["item"])
                simulations[item_identity(item)] = Simulation(
                    space_freed=raw["space_freed"], used_by=tuple(raw["used_by"]))
                selected.append(item)
            unused_all.extend(_fp_item_from_dict(u) for u in verdict["unused_refs"])
        reads = replace(reads, flatpak=FlatpakRead(simulations, tuple(unused_all)))

    if file_targets:
        planner = FilePlanner(root, home)
        owned = package_owned(root)
        for target in file_targets:
            src, main = target.source.wire, Path(target.key)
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
            if not known or any(path == Path(t.key) for t in file_targets):
                raise PlanRejected(f"{path} is not a launcher, autostart entry or icon that Karmel may remove.")
            if all(t.source is Source.APPIMAGE for t in file_targets) and home not in path.parents:
                raise PlanRejected(f"{path} is not a launcher, autostart entry or icon that Karmel may remove.")
            if home not in path.parents:
                check_system_path(path, root, owned)
            else:
                try:
                    _as_user(user, lambda p=path: check_on_disk(p, home))
                except UnsafePath as err:
                    raise PlanRejected(str(err)) from None

        simulations = {}
        for target in file_targets:
            src, main = target.source.wire, Path(target.key)
            found = _as_user(user, lambda s=src, m=main: _inspect(s, m, (), home, root))
            if found.get("not_appimage"):
                raise PlanRejected(f"{main} is not an AppImage.")
            if found.get("missing"):
                return changed(channel, history)
            if found["unsafe"]:
                raise PlanRejected(next(iter(found["unsafe"].values())))
            files = tuple(FileRemoval(Path(p), size, trash) for p, size, trash in found["files"])
            cleanup = tuple(FileRemoval(Path(p), size, trash) for p, size, trash in found["cleanup_files"])
            item = file_item(src, main)
            extra_names = tuple(n for n in found["names"] if n != item.name)
            if extra_names:
                item = replace(item, wm_classes=extra_names)
            simulations[item_identity(item)] = Simulation(
                space_freed=sum(r.size for r in (*files, *cleanup) if not r.to_trash),
                files=files, cleanup_files=cleanup,
                cannot_remove=found["cannot_remove"],
                refresh_caches=found.get("refresh_caches", True),
            )
            selected.append(item)
        reads = replace(reads, files=FileRead(simulations))

    facts = derive_removal(
        RemovalRequest(tuple(selected), plan.mode, frozenset(plan.mark_explicit)), reads, machine)

    if list(facts.kept_names) != sorted(plan.mark_explicit):
        return changed(channel, history)
    if facts.protected_hits:
        names = ", ".join(hit.item.name for hit in facts.protected_hits)
        raise PlanRejected(
            f"This would remove something the computer needs: {names}.", "protected", names=names)
    if facts.cannot_remove_items:
        raise PlanRejected(facts.cannot_remove_items[0][1])
    for name, users in facts.used_by_items:
        if any(i.name == name and i.source is Source.SNAP for i in facts.selected):
            raise PlanRejected(
                f"{name} is still used by {', '.join(users)}, which would stop working.")
        raise PlanRejected(f"{name} is still used by {', '.join(users)}.")

    if extra := set(cleanup_paths) - {f.path for f in facts.cleanup_files}:
        raise PlanRejected(f"{sorted(extra)[0]} is not one of the selected items' launchers or icons.")

    try:
        user_data = [check_leftover_path(text, home, facts.all_names) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    for name in (i.name for i in facts.execution.snap_targets):
        if any(p == home / "snap" / name for p in user_data):
            raise PlanRejected(f"~/snap/{name} is removed by snapd, not by Karmel.")

    if facts.fingerprint != plan.fingerprint:
        return changed(channel, history)

    history.orphaned = sorted(i.name for i in facts.orphaned_dependencies)
    history.item_details = facts.item_details
    if channel.cancel_requested():
        return cancelled(channel, history)
    return PreparedBatch(
        facts=facts, snapd=snapd, snap_backend=snap_backend, user_data=user_data)
