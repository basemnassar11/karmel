"""Multi-item and cross-Source Removal execution in the helper (ADR 0001, ADR 0004)."""

from __future__ import annotations

from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.file_removal import FilePlanner
from karmel.core.model import RemovalMode, item_identity
from karmel.helper.apt_system import LockBusy, NotStarted
from karmel.helper.batch_prepare import PreparedBatch, prepare_batch
from karmel.helper.cleanup import run_steps
from karmel.helper.file_items import (
    _delete, _item as file_item, _refresh_everywhere, _trash_as_user,
)
from karmel.helper.flatpak_remove import SYSTEM_INSTALLATION, UNUSED_STEP, _child_env, _libflatpak, _unused_runtimes
from karmel.helper.ops import (
    Run, TRASH_NOTE, end, finish, machine_facts, run_left_behind, step, trash_user_data,
)
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import LEFT_BEHIND_STEP, Exit, StepResult
from karmel.helper.snap_removal import CHANGE_CONFLICT, old_revisions_step
from karmel.helper.snapd_client import SnapdError
from karmel.helper.space import APT_DIRS, SNAP_DIRS, free_space, under


def _remove_path(path: Path, home: Path, user) -> tuple[bool, int, str]:
    """Move a home path to Trash or delete a system path as root: (in_home, freed, reason)."""
    if home in path.parents:
        return True, 0, _trash_as_user(user, [path], home)[str(path)]
    before = free_space([path.parent])
    err = _delete(path)
    return False, (max(free_space([path.parent]) - before, 0) if not err else 0), err


def _fail_batch(
    run: Run,
    code: Exit,
    status: str,
    reason: str,
    removed: list[str],
    failed_item: str,
    remaining: list[str],
    total_freed: int = 0,
    reason_code: str = "",
) -> Exit:
    parts = [f"Removed: {', '.join(removed)}." if removed else "Nothing was removed."]
    parts.append(f"Failed: {failed_item}.")
    if remaining:
        parts.append(f"Not started: {', '.join(remaining)}.")
    state = " ".join(parts)
    run.history.finish(status, f"{reason} {state}", total_freed)
    return finish(
        run.channel, code, status, reason, state=state, removed=removed,
        failed_item=failed_item, skipped_items=remaining,
        **({"reason_code": reason_code} if reason_code else {}),
    )


def remove_batch(run: Run, tools: Path) -> Exit:
    """Validate, re-simulate, verify fingerprint, and execute a multi-item Removal fail-fast."""
    prepared = prepare_batch(run)
    if not isinstance(prepared, PreparedBatch):
        return prepared

    plan, channel, history, user, system = run.plan, run.channel, run.history, run.user, run.system
    root, home = run.root, user.home
    machine = machine_facts(run)
    facts = prepared.facts
    apt_targets = [i.name for i in facts.execution.apt_targets]
    snap_targets = [i.name for i in facts.execution.snap_targets]
    fp_by_scope = {
        False: [i.flatpak.ref for i in facts.execution.flatpak_system],
        True: [i.flatpak.ref for i in facts.execution.flatpak_user],
    }
    file_targets = [(i.source.wire, Path(item_identity(i).key)) for i in facts.execution.file_targets]
    kept_names = list(facts.kept_names)
    fp_unused_all = list(facts.execution.unused_refs)

    history.begin()
    removed: list[str] = []
    total_freed = 0
    all_labels = list(facts.all_labels)
    done_units = 0

    def remaining_after_current() -> list[str]:
        return all_labels[done_units + 1:]

    if apt_targets:
        channel.emit("phase", phase="changing", cancellable=False)
        free_before = free_space(under(system.root, APT_DIRS), system.root)
        started = False
        apt_label = ", ".join(apt_targets)
        try:
            if kept_names:
                system.mark_manual(kept_names)
                step(channel, history, "keep")
            started = True
            system.remove(apt_targets, plan.mode is RemovalMode.REMOVE_COMPLETELY,
                          facts.apt_expected, lambda d, t: channel.emit("progress", done=d, total=t))
        except LockBusy:
            return _fail_batch(run, Exit.LOCK_BUSY, "lock_busy",
                               "Another program is installing or removing software.",
                               removed, apt_label, remaining_after_current(), reason_code="lock_busy")
        except Exception as error:
            code, status = ((Exit.INTERRUPTED, "interrupted") if started and not isinstance(error, NotStarted)
                            else (Exit.FAILED, "failed"))
            if started:
                step(channel, history, "remove", "failed")
            return _fail_batch(run, code, status, f"The removal did not finish: {error}",
                               removed, apt_label, remaining_after_current(), total_freed)
        if AptBackend(system.root).installed_items(facts.apt_expected):
            step(channel, history, "remove", "failed")
            return _fail_batch(run, Exit.FAILED, "failed",
                               "The removal finished but some packages are still installed.",
                               removed, apt_label, remaining_after_current(), total_freed)
        freed = max(free_space(under(system.root, APT_DIRS), system.root) - free_before, 0)
        total_freed += freed
        removed.extend(sorted(facts.apt_expected))
        step(channel, history, "remove", "done", freed, cleaned=sorted(facts.apt_expected))
        done_units += 1

    for snap_name in snap_targets:
        channel.emit("phase", phase="changing", cancellable=True)
        if channel.cancel_requested():
            return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                       marked_explicit=kept_names)
        channel.emit("phase", phase="changing", cancellable=False)
        assert prepared.snapd is not None and prepared.snap_backend is not None
        free_before = free_space(under(root, SNAP_DIRS), root)
        started = False
        try:
            change = prepared.snapd.remove(snap_name, purge=plan.mode is RemovalMode.REMOVE_COMPLETELY)
            started = True
            prepared.snapd.wait(change, lambda d, t: channel.emit("progress", done=d, total=t))
        except SnapdError as error:
            if not started and error.kind == CHANGE_CONFLICT:
                return _fail_batch(run, Exit.LOCK_BUSY, "lock_busy",
                                   "Another program is installing or removing software.",
                                   removed, snap_name, remaining_after_current(), total_freed, reason_code="lock_busy")
            if started:
                step(channel, history, "remove", "failed")
            return _fail_batch(run, Exit.FAILED, "failed", f"The removal did not finish: {error}",
                               removed, snap_name, remaining_after_current(), total_freed)
        except (OSError, ValueError) as error:
            if started:
                step(channel, history, "remove", "failed")
            code = Exit.INTERRUPTED if started else Exit.FAILED
            status = "interrupted" if started else "failed"
            return _fail_batch(run, code, status, f"snapd stopped answering: {error}",
                               removed, snap_name, remaining_after_current(), total_freed)
        if any(i.name == snap_name for i in prepared.snap_backend.list_items()):
            step(channel, history, "remove", "failed")
            return _fail_batch(run, Exit.FAILED, "failed",
                               f"The removal finished but {snap_name} is still installed.",
                               removed, snap_name, remaining_after_current(), total_freed)
        freed = max(free_space(under(root, SNAP_DIRS), root) - free_before, 0)
        total_freed += freed
        removed.append(snap_name)
        step(channel, history, "remove", "done", freed, cleaned=[snap_name])
        done_units += 1

    for per_user in (False, True):
        for ref in fp_by_scope[per_user]:
            app_name = ref.split("/")[1]
            channel.emit("phase", phase="changing", cancellable=True)
            if channel.cancel_requested():
                return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                           marked_explicit=kept_names)
            channel.emit("phase", phase="changing", cancellable=False)
            installations, transactions = _libflatpak(per_user, run.test_root, run.environ)
            measured = home if per_user else (run.test_root or SYSTEM_INSTALLATION)

            def _remove_one_fp() -> dict:
                from karmel.backends.flatpak import FlatpakBackend, PreviewChanged
                b = FlatpakBackend(installations, transactions, read_catalogs=False)
                before = free_space([measured])
                try:
                    b.uninstall([ref], per_user)
                except PreviewChanged:
                    return {"status": "failed", "message": "The Flatpak transaction changed unexpectedly."}
                except Exception as err:
                    return {"status": "failed", "message": str(err)}
                if b.still_installed([ref], per_user):
                    return {"status": "failed", "message": f"{ref} is still installed."}
                return {"status": "done", "space_freed": max(free_space([measured]) - before, 0)}

            try:
                res = (_remove_one_fp() if not per_user
                       else run_as_user(user.uid, home, _remove_one_fp, _child_env(user)))
            except Exception as error:
                step(channel, history, "remove", "failed")
                return _fail_batch(run, Exit.INTERRUPTED, "interrupted", f"The removal did not finish: {error}",
                                   removed, app_name, remaining_after_current(), total_freed)
            if res["status"] != "done":
                step(channel, history, "remove", "failed")
                return _fail_batch(run, Exit.FAILED, "failed", f"The removal did not finish: {res['message']}",
                                   removed, app_name, remaining_after_current(), total_freed)
            total_freed += res["space_freed"]
            removed.append(app_name)
            step(channel, history, "remove", "done", res["space_freed"], cleaned=[ref])
            done_units += 1

    files_trashed: list[str] = []
    files_deleted: list[str] = []
    files_failed: list[dict] = []
    file_gone: list[Path] = []
    for src, main in file_targets:
        label = file_item(src, main).name
        channel.emit("phase", phase="changing", cancellable=True)
        if channel.cancel_requested():
            return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                       marked_explicit=kept_names)
        channel.emit("phase", phase="changing", cancellable=False)
        in_home, space, reason = _remove_path(main, home, user)
        if reason:
            step(channel, history, "remove", "failed", space, reason=reason, home_folder=str(main) if in_home else "")
            return _fail_batch(run, Exit.FAILED, "failed", f"The removal did not finish: {reason}",
                               removed, label, remaining_after_current(), total_freed)
        total_freed += space
        file_gone.append(main)
        (files_trashed if in_home else files_deleted).append(str(main))
        removed.append(label)
        step(channel, history, "remove", "done", space, home_folder=str(main) if in_home else "", cleaned=[str(main)])
        done_units += 1

    steps: list[StepResult] = []
    channel.emit("phase", phase="cleaning", cancellable=True)
    stopped = channel.cancel_requested()
    if apt_targets and not stopped:
        apt_steps, stopped = run_steps(
            plan.steps, system, AptBackend(system.root), machine, facts.previewed_apt,
            lambda r: step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned),
            lambda d, t: channel.emit("progress", done=d, total=t), channel.cancel_requested,
        )
        steps.extend(apt_steps)
    if plan.old_revisions and not stopped and not (stopped := channel.cancel_requested()):
        assert prepared.snapd is not None
        r = old_revisions_step(plan.old_revisions, prepared.snapd, root)
        step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned)
        steps.append(r)
    if fp_by_scope and UNUSED_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        for per_user, refs in fp_by_scope.items():
            if not refs:
                continue
            installations, transactions = _libflatpak(per_user, run.test_root, run.environ)
            measured = home if per_user else (run.test_root or SYSTEM_INSTALLATION)
            scope_unused = [u for u in fp_unused_all if u.flatpak and u.flatpak.per_user == per_user]

            def _clean_fp() -> dict:
                from karmel.backends.flatpak import FlatpakBackend
                return _unused_runtimes(
                    FlatpakBackend(installations, transactions, read_catalogs=False),
                    per_user, scope_unused, machine, measured,
                ).to_dict()

            raw = _clean_fp() if not per_user else run_as_user(user.uid, home, _clean_fp, _child_env(user))
            r = StepResult.from_dict(raw)
            if r:
                step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned)
                steps.append(r)
    if file_targets and plan.cleanup_files and not stopped and not (stopped := channel.cancel_requested()):
        planner = FilePlanner(root, home)
        cleaned_paths: list[str] = []
        step_freed = 0
        for p_str in plan.cleanup_files:
            p = Path(p_str)
            in_home, sp, err = _remove_path(p, home, user)
            if not err:
                file_gone.append(p)
                (files_trashed if in_home else files_deleted).append(p_str)
                cleaned_paths.append(p_str)
                step_freed += sp
            else:
                files_failed.append({"path": p_str, "reason": err})
        r = StepResult("launchers_and_icons", "failed" if files_failed else "done", step_freed,
                       cleaned=tuple(cleaned_paths))
        step(channel, history, r.name, r.outcome, r.space_freed, cleaned=r.cleaned)
        steps.append(r)
        _refresh_everywhere(file_gone, home, planner, tools, user, channel, history)
    elif file_gone:
        _refresh_everywhere(file_gone, home, FilePlanner(root, home), tools, user, channel, history)
    if LEFT_BEHIND_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        steps.append(run_left_behind(run))

    trashed, failed = (([], []) if stopped or (stopped := channel.cancel_requested())
                       else trash_user_data(prepared.user_data, run))
    total = max(total_freed + sum(r.space_freed for r in steps), 0)
    return end(
        run, "Removed.", stopped=stopped, space_freed=total, removed=removed,
        marked_explicit=kept_names, steps=[r.to_dict() for r in steps],
        trashed=trashed, user_data_failed=failed,
        files_trashed=files_trashed, files_deleted=files_deleted, files_failed=files_failed,
        trash_note=TRASH_NOTE if trashed or files_trashed else "",
    )
