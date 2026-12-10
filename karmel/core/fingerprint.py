"""The Preview's fingerprint: what the helper compares after simulating again.

The window and the helper both compute it from the same facts (package set,
versions, Removal Mode, size class), so any change to the system between
Preview and execution makes them disagree and the Operation aborts.
"""

from __future__ import annotations

import hashlib
import json

from karmel.core.model import InstalledItem, RemovalMode


def fingerprint(item: InstalledItem, mode: RemovalMode, result) -> str:
    """result: a Simulation or a Preview (anything with the removal-set fields)."""

    def named(items):
        return sorted([i.name, i.version] for i in items)

    facts = {
        "item": [item.name, item.version],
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
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
