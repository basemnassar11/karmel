"""The APT Cleanup Steps that follow a Removal inside the same approved Operation.

Each ticked step is simulated again on the system as it is now, checked against the
Protected Item rules (a hit skips that step), run, verified and measured. A step that
is skipped or fails never undoes the Removal and never stops the steps after it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.core import protected
from karmel.core.protected import MachineFacts
from karmel.helper.apt_system import AptSystem, LockBusy
from karmel.helper.protocol import APT_STEPS, StepResult


def previewed_sets(sim) -> dict[str, frozenset[str]]:
    """The packages the Preview showed the two package steps (the helper's own simulation, which the
    fingerprint has just proved equal to the Preview's). Read before the Removal, so that what the
    Removal itself leaves in the "rc" state (under "Remove") is never offered to the step."""
    return {"unused_packages": frozenset(i.name for i in sim.unused_packages),
            "leftover_config": frozenset(i.name for i in sim.leftover_config)}


def run_steps(
    steps: Iterable[str], system: AptSystem, backend: AptBackend, machine: MachineFacts,
    previewed: Mapping[str, frozenset[str]], record: Callable[[StepResult], None],
    progress: Callable[[int, int], None],
) -> list[StepResult]:
    """Run the ticked steps in their fixed order, calling record(result) as each finishes."""
    ticked = set(steps)
    results = []
    for name in APT_STEPS:
        if name in ticked:
            result = _run_one(name, system, backend, machine, previewed, progress)
            record(result)
            results.append(result)
    return results


def _candidates(backend: AptBackend, name: str, previewed: Mapping[str, frozenset[str]]):
    """(items to check against the Protected rules, the names the step would take), now: only what
    the Preview showed and is still there. Anything new is left for a later cleanup."""
    unused, rc, cached = backend.cleanup_candidates()
    if name == "unused_packages":
        unused = tuple(i for i in unused if i.name in previewed[name])
        return unused, tuple(i.name for i in unused)
    if name == "leftover_config":
        rc = tuple(i for i in rc if i.name in previewed[name])
        return rc, tuple(i.name for i in rc)
    return (), tuple(e.name for e in cached)  # downloaded files: nothing in them is protected


def _run_one(name, system, backend, machine, previewed, progress) -> StepResult:
    try:
        if problem := describe_problem(system.root):
            return StepResult(name, "failed", reason=(
                f"The package system is not in a state to change safely. {problem}"))
        items, names = _candidates(backend, name, previewed)
        if hits := protected.check(items, machine):
            return StepResult(name, "skipped", reason=(
                "It would remove something the computer needs: "
                f"{', '.join(h.item.name for h in hits)}."))
        if not names:
            return StepResult(name, "done")
        free_before = free_space(system.root)
        if name == "unused_packages":
            system.remove_unused(set(names), progress)
        elif name == "leftover_config":
            system.purge_config(list(names))
        else:
            system.clean_cache()
        if left := set(names) & set(_candidates(backend, name, previewed)[1]):
            raise RuntimeError(f"Still there afterwards: {', '.join(sorted(left))}.")
        return StepResult(name, "done", free_space(system.root) - free_before, cleaned=names)
    except Exception as error:  # any failure is this step's, reported with its reason
        return StepResult(name, "failed", reason=_reason(error))


def _reason(error: Exception) -> str:
    if isinstance(error, LockBusy):
        return "Another program is installing or removing software."
    if isinstance(error, subprocess.CalledProcessError) and error.stderr:
        lines = error.stderr.decode(errors="replace").strip().splitlines()
        return lines[-1] if lines else str(error)
    return str(error)


def free_space(root: Path) -> int:
    """Free bytes on the filesystems the APT steps touch (/usr and /var), each counted once."""
    free = {}
    for sub in ("usr", "var"):
        path = root / sub
        if path.exists():
            free[os.stat(path).st_dev] = shutil.disk_usage(path).free
    return sum(free.values()) if free else shutil.disk_usage(root).free
