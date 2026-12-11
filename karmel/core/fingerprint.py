"""The Preview's fingerprint: what the helper compares after simulating again.

The window and the helper both compute it from the same facts (package set,
versions, Removal Mode, size class), so any change to the system between
Preview and execution makes them disagree and the Operation aborts.
"""

from __future__ import annotations

import hashlib
import json

from collections.abc import Sequence

from karmel.core.model import CleanupKind, InstalledItem, RemovalMode


def _item_key(item: InstalledItem) -> str:
    if item.flatpak:
        return item.flatpak.ref
    if item.file_facts:
        return item.file_facts.path
    return item.name


def fingerprint(item: InstalledItem | Sequence[InstalledItem], mode: RemovalMode, result) -> str:
    """result: a Simulation or a Preview (anything with the removal-set fields)."""

    def named(items):
        return sorted([i.name, i.version] for i in items)

    selected = (item,) if isinstance(item, InstalledItem) else tuple(item)
    item_fact = (
        {"item": [selected[0].name, selected[0].version]}
        if len(selected) == 1
        else {"items": sorted([i.source.wire, _item_key(i), i.version] for i in selected)}
    )
    facts = {
        **item_fact,
        "mode": mode.name,
        "orphaned": named(result.orphaned_dependencies),
        "kept": named(result.kept_dependencies),
        "dependent": named(result.dependent_items),
        # ponytail: power-of-two classes of MiB, so rounding noise is not a change.
        "size_class": (max(result.space_freed, 0) >> 20).bit_length(),
    }
    # An AppImage or Manual Install Removal is its files: any change to which, or where, is a change.
    files = sorted([str(f.path), f.to_trash] for f in (*result.files, *result.cleanup_files))
    if files:
        facts["files"] = files
    if unused := _unused_refs(result):  # Flatpak only; left out when none, so other Sources' hashes stay
        facts["unused_refs"] = unused
    # Each APT Cleanup Step's candidates: a step that would take something else is another Operation.
    for kind in APT_STEP_KINDS:
        if names := _step_names(result, kind):
            facts[kind.name.lower()] = names
    return digest(facts)


def digest(facts: dict) -> str:
    """The one way every fingerprint (Removal, Repair, Reinstall, Clean up system) is hashed."""
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


APT_STEP_KINDS = (CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE)
_SIMULATION_FIELD = {CleanupKind.UNUSED_PACKAGES: "unused_packages", CleanupKind.LEFTOVER_CONFIG: "leftover_config",
                     CleanupKind.PACKAGE_CACHE: "cached_files"}


def _step_names(result, kind: CleanupKind) -> list[str]:
    """What a Cleanup Step would take, from a Simulation or from a Preview's step."""
    if hasattr(result, "cleanup_steps"):
        return sorted(e.name for step in result.cleanup_steps if step.kind is kind for e in step.entries)
    return sorted(i.name for i in getattr(result, _SIMULATION_FIELD[kind]))


def _unused_refs(result) -> list[str]:
    """Names of the Flatpak runtimes and extensions the Removal also uninstalls: from a
    Simulation's unused_refs, or from a Preview's "unused runtimes" Cleanup Step."""
    if hasattr(result, "unused_refs"):
        return sorted(i.name for i in result.unused_refs)
    return sorted(e.name for step in result.cleanup_steps if step.kind is CleanupKind.UNUSED_RUNTIMES
                  for e in step.entries)
