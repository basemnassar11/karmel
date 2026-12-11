"""Multi-item and cross-Source Removal execution in the helper (ADR 0001, ADR 0004)."""

from __future__ import annotations

from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.file_removal import FilePlanner
from karmel.core.model import RemovalMode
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


def remove_batch(run: Run, tools: Path) -> Exit:
    """Validate, re-simulate, verify fingerprint, and execute a multi-item Removal fail-fast."""
    prepared = prepare_batch(run)
    if not isinstance(prepared, PreparedBatch):
        return prepared

    plan, channel, history, user, system = run.plan, run.channel, run.history, run.user, run.system
    root, home = run.root, user.home
    machine = machine_facts(run)

    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()
    removed: list[str] = []
    total_freed = 0

    if prepared.apt_targets:
        free_before = free_space(under(system.root, APT_DIRS), system.root)
        started = False
        try:
            if prepared.kept_names:
                system.mark_manual(prepared.kept_names)
                step(channel, history, "keep")
            started = True
            system.remove(prepared.apt_targets, plan.mode is RemovalMode.REMOVE_COMPLETELY,
                          prepared.apt_expected, lambda d, t: channel.emit("progress", done=d, total=t))
        except LockBusy:
            reason = "Another program is installing or removing software."
            history.finish("failed", reason)
            return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, removed=removed, reason_code="lock_busy")
        except Exception as error:
            code, status = ((Exit.INTERRUPTED, "interrupted") if started and not isinstance(error, NotStarted)
                            else (Exit.FAILED, "failed"))
            if started:
                step(channel, history, "remove", "failed")
            reason = f"The removal did not finish: {error}"
            history.finish(status, reason)
            return finish(channel, code, status, reason, removed=removed)
        if AptBackend(system.root).installed_items(prepared.apt_expected):
            step(channel, history, "remove", "failed")
            reason = "The removal finished but some packages are still installed."
            history.finish("failed", reason)
            return finish(channel, Exit.FAILED, "failed", reason, removed=removed)
        freed = max(free_space(under(system.root, APT_DIRS), system.root) - free_before, 0)
        total_freed += freed
        removed.extend(sorted(prepared.apt_expected))
        step(channel, history, "remove", "done", freed, cleaned=sorted(prepared.apt_expected))

    for snap_name in prepared.snap_targets:
        if channel.cancel_requested():
            return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                       marked_explicit=prepared.kept_names)
        assert prepared.snapd is not None and prepared.snap_backend is not None
        free_before = free_space(under(root, SNAP_DIRS), root)
        started = False
        try:
            change = prepared.snapd.remove(snap_name, purge=plan.mode is RemovalMode.REMOVE_COMPLETELY)
            started = True
            prepared.snapd.wait(change, lambda d, t: channel.emit("progress", done=d, total=t))
        except SnapdError as error:
            if not started and error.kind == CHANGE_CONFLICT:
                reason = "Another program is installing or removing software."
                history.finish("failed", reason)
                return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, removed=removed, reason_code="lock_busy")
            if started:
                step(channel, history, "remove", "failed")
            reason = f"The removal did not finish: {error}"
            history.finish("failed", reason)
            return finish(channel, Exit.FAILED, "failed", reason, removed=removed)
        except (OSError, ValueError) as error:
            if started:
                step(channel, history, "remove", "failed")
            code = Exit.INTERRUPTED if started else Exit.FAILED
            status = "interrupted" if started else "failed"
            reason = f"snapd stopped answering: {error}"
            history.finish(status, reason)
            return finish(channel, code, status, reason, removed=removed)
        if any(i.name == snap_name for i in prepared.snap_backend.list_items()):
            step(channel, history, "remove", "failed")
            reason = f"The removal finished but {snap_name} is still installed."
            history.finish("failed", reason)
            return finish(channel, Exit.FAILED, "failed", reason, removed=removed)
        freed = max(free_space(under(root, SNAP_DIRS), root) - free_before, 0)
        total_freed += freed
        removed.append(snap_name)
        step(channel, history, "remove", "done", freed, cleaned=[snap_name])

    for per_user, refs in prepared.fp_by_scope.items():
        for ref in refs:
            if channel.cancel_requested():
                return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                           marked_explicit=prepared.kept_names)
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
                reason = f"The removal did not finish: {error}"
                history.finish("interrupted", reason)
                return finish(channel, Exit.INTERRUPTED, "interrupted", reason, removed=removed)
            if res["status"] != "done":
                step(channel, history, "remove", "failed")
                reason = f"The removal did not finish: {res['message']}"
                history.finish("failed", reason)
                return finish(channel, Exit.FAILED, "failed", reason, removed=removed)
            total_freed += res["space_freed"]
            removed.append(ref.split("/")[1])
            step(channel, history, "remove", "done", res["space_freed"], cleaned=[ref])

    files_trashed: list[str] = []
    files_deleted: list[str] = []
    files_failed: list[dict] = []
    file_gone: list[Path] = []
    for src, main in prepared.file_targets:
        if channel.cancel_requested():
            return end(run, "Removed.", stopped=True, space_freed=total_freed, removed=removed,
                       marked_explicit=prepared.kept_names)
        in_home = home in main.parents
        space = 0
        if in_home:
            reason = _trash_as_user(user, [main], home)[str(main)]
        else:
            before = free_space([main.parent])
            reason = _delete(main)
            space = max(free_space([main.parent]) - before, 0) if not reason else 0
        if reason:
            step(channel, history, "remove", "failed", space, reason=reason, home_folder=str(main) if in_home else "")
            msg = f"The removal did not finish: {reason}"
            history.finish("failed", msg, total_freed)
            return finish(channel, Exit.FAILED, "failed", msg, removed=removed)
        total_freed += space
        file_gone.append(main)
        (files_trashed if in_home else files_deleted).append(str(main))
        removed.append(file_item(src, main).name)
        step(channel, history, "remove", "done", space, home_folder=str(main) if in_home else "", cleaned=[str(main)])

    steps: list[StepResult] = []
    stopped = channel.cancel_requested()
    if prepared.apt_targets and not stopped:
        channel.emit("phase", phase="cleaning", cancellable=False)
        apt_steps, stopped = run_steps(
            plan.steps, system, AptBackend(system.root), machine, prepared.previewed_apt,
            lambda r: step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned),
            lambda d, t: channel.emit("progress", done=d, total=t), channel.cancel_requested,
        )
        steps.extend(apt_steps)
    if plan.old_revisions and not stopped and not (stopped := channel.cancel_requested()):
        assert prepared.snapd is not None
        r = old_revisions_step(plan.old_revisions, prepared.snapd, root)
        step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned)
        steps.append(r)
    if prepared.fp_by_scope and UNUSED_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        for per_user, refs in prepared.fp_by_scope.items():
            if not refs:
                continue
            installations, transactions = _libflatpak(per_user, run.test_root, run.environ)
            measured = home if per_user else (run.test_root or SYSTEM_INSTALLATION)
            scope_unused = [u for u in prepared.fp_unused_all if u.flatpak and u.flatpak.per_user == per_user]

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
    if prepared.file_targets and plan.cleanup_files and not stopped and not (stopped := channel.cancel_requested()):
        planner = FilePlanner(root, home)
        cleaned_paths: list[str] = []
        step_freed = 0
        for p_str in plan.cleanup_files:
            p = Path(p_str)
            in_home = home in p.parents
            sp = 0
            if in_home:
                err = _trash_as_user(user, [p], home)[p_str]
            else:
                before = free_space([p.parent])
                err = _delete(p)
                sp = max(free_space([p.parent]) - before, 0) if not err else 0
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
        marked_explicit=prepared.kept_names, steps=[r.to_dict() for r in steps],
        trashed=trashed, user_data_failed=failed,
        files_trashed=files_trashed, files_deleted=files_deleted, files_failed=files_failed,
        trash_note=TRASH_NOTE if trashed or files_trashed else "",
    )
