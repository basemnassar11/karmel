"""The APT Cleanup Steps that follow a Removal inside the same approved Operation.

Each ticked step is simulated again on the system as it is now, checked against the
Protected Item rules (a hit skips that step), run, verified and measured. A step that
is skipped or fails never undoes the Removal and never stops the steps after it.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterable, Mapping

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.core import protected
from karmel.core.protected import MachineFacts
from karmel.core.removal import previewed_apt_sets
from karmel.helper.apt_system import AptSystem, LockBusy
from karmel.helper.protocol import APT_STEPS, StepResult
from karmel.helper.space import APT_DIRS, free_space, under


def previewed_sets(sim) -> dict[str, frozenset[str]]:
    """The packages the Preview showed the two package steps (the helper's own simulation, which the
    fingerprint has just proved equal to the Preview's). Read before the Removal, so that what the
    Removal itself leaves in the "rc" state (under "Remove") is never offered to the step."""
    return previewed_apt_sets(
        (i.name for i in sim.unused_packages), (i.name for i in sim.leftover_config))


def run_steps(
    steps: Iterable[str], system: AptSystem, backend: AptBackend, machine: MachineFacts,
    previewed: Mapping[str, frozenset[str]], record: Callable[[StepResult], None],
    progress: Callable[[int, int], None], stop: Callable[[], bool] = lambda: False,
) -> tuple[list[StepResult], bool]:
    """Run the ticked steps in their fixed order, calling record(result) as each finishes. `stop` is asked
    before each step, never during one; True ends the run there. Returns the results and whether it stopped."""
    ticked = set(steps)
    results = []
    for name in APT_STEPS:
        if name in ticked:
            if stop():
                return results, True
            result = _run_one(name, system, backend, machine, previewed, progress)
            record(result)
            results.append(result)
    return results, False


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
            return StepResult(name, "failed", reason=f"The package system is not in a state to change safely. {problem}",
                              code="unsafe_state", params={"problem": problem})
        items, names = _candidates(backend, name, previewed)
        if hits := protected.check(items, machine):
            named = ", ".join(h.item.name for h in hits)
            return StepResult(name, "skipped", reason=f"It would remove something the computer needs: {named}.",
                              code="protected", params={"names": named})
        if not names:
            return StepResult(name, "done")
        free_before = free_space(under(system.root, APT_DIRS), system.root)
        if name == "unused_packages":
            system.remove_unused(set(names), progress)
        elif name == "leftover_config":
            system.purge_config(list(names))
        else:
            system.clean_cache()
        if left := set(names) & set(_candidates(backend, name, previewed)[1]):
            named = ", ".join(sorted(left))
            return StepResult(name, "failed", reason=f"Still there afterwards: {named}.",
                              code="still_there", params={"names": named})
        return StepResult(name, "done", free_space(under(system.root, APT_DIRS), system.root) - free_before, cleaned=names)
    except LockBusy:
        return StepResult(name, "failed", reason=_reason(LockBusy()), code="lock_busy")
    except Exception as error:  # any failure is this step's, reported with its reason
        return StepResult(name, "failed", reason=_reason(error))


def _reason(error: Exception) -> str:
    if isinstance(error, LockBusy):
        return "Another program is installing or removing software."
    if isinstance(error, subprocess.CalledProcessError) and error.stderr:
        lines = error.stderr.decode(errors="replace").strip().splitlines()
        return lines[-1] if lines else str(error)
    return str(error)
