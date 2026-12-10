"""Repair planning: what a Repair would do, checked against the Protected Item rules.

A Repair finishes interrupted package changes (dpkg --configure -a) and fixes broken
dependencies (apt's fix-broken), which may install or remove packages. The Source's
resolver does the simulating (backends/apt_repair.py); this decides whether it may go.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from karmel.core import protected
from karmel.core.model import InstalledItem, ProtectedHit
from karmel.core.protected import MachineFacts


@dataclass(frozen=True)
class RepairSimulation:
    """What Repair would do right now. Changes nothing."""

    interrupted: tuple[str, ...] = ()  # packages dpkg stopped part way through
    broken: tuple[str, ...] = ()  # installed packages with unmet dependencies
    installs: tuple[tuple[str, str], ...] = ()  # (name, version) fix-broken would install
    removals: tuple[InstalledItem, ...] = ()  # what fix-broken would remove
    unresolved: str = ""  # apt's own words when it cannot fix the dependencies

    @property
    def needed(self) -> bool:
        return bool(self.interrupted or self.broken)


@dataclass(frozen=True)
class RepairPreview:
    simulation: RepairSimulation
    protected_hits: tuple[ProtectedHit, ...] = ()

    @property
    def refused(self) -> bool:
        """A Repair that would remove a Protected Item, or that apt cannot work out, never runs."""
        return bool(self.protected_hits or self.simulation.unresolved)

    @property
    def fingerprint(self) -> str:
        return repair_fingerprint(self.simulation)


def plan_repair(sim: RepairSimulation, machine: MachineFacts) -> RepairPreview:
    return RepairPreview(sim, protected.check(sim.removals, machine))


def repair_fingerprint(sim: RepairSimulation) -> str:
    """The window and the helper both compute this; any change in between makes them disagree."""
    facts = {
        "interrupted": sorted(sim.interrupted),
        "broken": sorted(sim.broken),
        "installs": sorted(sim.installs),
        "removals": sorted([i.name, i.version] for i in sim.removals),
        "unresolved": sim.unresolved,
    }
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
