"""Standalone "Clean up system": every Source's Cleanup Steps with no Removal (spec story 85).

The steps are the ones a Removal's Preview builds (core.planning), over what is unused right
now instead of what this Removal would leave unused: the same Protected Item check per step,
the same ticks, the same plan and approval.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from karmel.core.model import CleanupStep, Simulation
from karmel.core.planning import _apt_cleanup_steps, _flatpak_cleanup_steps, _left_behind_step, _snap_cleanup_steps
from karmel.core.protected import MachineFacts

if TYPE_CHECKING:  # the window and the helper pass the backends in; only the types are needed here
    from karmel.backends.apt import AptBackend
    from karmel.backends.flatpak import FlatpakBackend
    from karmel.backends.snap import SnapBackend


@dataclass(frozen=True)
class CleanupPreview:
    """What "Clean up system" would do. `simulation` is what the Sources reported; the fingerprint is made from it."""

    simulation: Simulation
    steps: tuple[CleanupStep, ...]

    @property
    def space_freed(self) -> int:
        return sum(s.size for s in self.steps if s.ticked)

    @property
    def fingerprint(self) -> str:
        return cleanup_fingerprint(self.simulation)


def simulate_cleanup(apt: AptBackend | None, snap: SnapBackend | None,
                     flatpak: FlatpakBackend | None) -> Simulation:
    """Ask each given (available) Source what is unused now. Changes nothing."""
    unused, rc, cached = apt.cleanup_candidates() if apt else ((), (), ())
    return Simulation(
        unused_packages=unused, leftover_config=rc, cached_files=cached,
        old_revisions=snap.old_revisions() if snap else (),
        unused_refs=flatpak.unused_items() if flatpak else ())


def plan_cleanup(
    apt: AptBackend | None, snap: SnapBackend | None, flatpak: FlatpakBackend | None, *,
    machine: MachineFacts, system_root: Path | None = None, home: Path | None = None,
) -> CleanupPreview:
    """The Preview of "Clean up system"; a Source passed as None is left out (it is unavailable).
    With a system root ("/" on a real machine) the Left-behind Entries step is there too."""
    sim = simulate_cleanup(apt, snap, flatpak)
    return CleanupPreview(sim, (
        *(_apt_cleanup_steps(sim, machine) if apt else ()),
        *(_snap_cleanup_steps(sim) if snap else ()),
        *(_flatpak_cleanup_steps(sim, machine) if flatpak else ()),
        *(_left_behind_step(system_root, home) if system_root else ()),
    ))


def cleanup_fingerprint(sim: Simulation, user_flatpak_refs: Iterable[str] = ()) -> str:
    """The window and the helper both compute this from what the Sources report, so any change in
    between makes them disagree. The root helper cannot read the user's Flatpak installation, so it
    passes that one's refs separately; the window's `sim` already holds both. Left-behind Entries
    are not in it: the helper only acts on what its own scan finds dangling."""
    facts = {
        "unused": sorted([i.name, i.version] for i in sim.unused_packages),
        "rc": sorted([i.name, i.version] for i in sim.leftover_config),
        "cached": sorted(e.name for e in sim.cached_files),
        "old_revisions": sorted([e.name, e.revision] for e in sim.old_revisions),
        "flatpak": sorted([i.flatpak.per_user, i.flatpak.ref] for i in sim.unused_refs)
        + sorted([True, ref] for ref in user_flatpak_refs),
    }
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
