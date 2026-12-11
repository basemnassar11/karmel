"""Per-user work: a forked child that fully drops to the invoking user (ADR 0001).

Work in a user's home folder is never done as root. The child gives up its supplementary
groups, gid and uid (all three ids, so no saved root id is left to regain), then proves it
cannot become root again. The parent stays root and only reads the child's answer.
"""

from __future__ import annotations

import json
import os
import pwd
from collections.abc import Callable, Mapping
from pathlib import Path


class PrivilegeDropFailed(Exception):
    """The process could not be made certain to be the user and nothing more."""


class ChildFailed(Exception):
    """The per-user child raised, or died without an answer."""


def drop_to_user(uid: int) -> None:
    """Become `uid` completely, or raise. Without root the syscalls are skipped (we can
    only be ourselves), and the same checks still run, so tests exercise the verification."""
    if uid == 0:
        raise PrivilegeDropFailed("The per-user work must never run as root.")
    try:
        user = pwd.getpwuid(uid)
    except KeyError:
        raise PrivilegeDropFailed(f"There is no user {uid}.") from None
    gid = user.pw_gid
    if os.geteuid() == 0:
        os.initgroups(user.pw_name, gid)  # first: needs root; replaces root's groups
        os.setresgid(gid, gid, gid)  # the gid before the uid, which takes the right away
        os.setresuid(uid, uid, uid)  # real, effective and saved: no root id is kept
    if os.getresuid() != (uid,) * 3 or os.getresgid() != (gid,) * 3:
        raise PrivilegeDropFailed("The process is not the invoking user.")
    if gid != 0 and 0 in os.getgroups():
        raise PrivilegeDropFailed("The process is still in root's group.")
    for regain in (lambda: os.setuid(0), lambda: os.seteuid(0), lambda: os.setgid(0)):
        try:
            regain()
        except PermissionError:
            continue
        raise PrivilegeDropFailed("The process could become root again.")


def run_as_user(uid: int, home: Path, work: Callable[[], object], env: Mapping[str, str]) -> object:
    """Run work() in a forked child that has dropped to `uid`, with `env` as its whole
    environment and `home` as its working folder. Returns work()'s JSON-able result; raises
    ChildFailed if it raised or died. Nothing the child does changes the parent."""
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:  # the child: always ends in _exit, never returns into the helper
        answer = {"error": "The child did not finish."}
        try:
            os.close(read_fd)
            _close_inherited(keep=write_fd)
            drop_to_user(uid)
            os.environ.clear()
            os.environ.update(env)
            os.umask(0o077)
            os.chdir(home)
            answer = {"result": work()}
        except BaseException as error:  # report everything; the parent decides what it means
            answer = {"error": f"{type(error).__name__}: {error}"}
        try:
            os.write(write_fd, json.dumps(answer).encode())
        finally:
            os._exit(0)
    os.close(write_fd)
    with os.fdopen(read_fd, "rb") as reader:
        raw = reader.read()
    _, status = os.waitpid(pid, 0)
    if not raw:
        how = (f"signal {os.WTERMSIG(status)}" if os.WIFSIGNALED(status) else f"exit {os.WEXITSTATUS(status)}")
        raise ChildFailed(f"The per-user child ended without an answer ({how}).")
    answer = json.loads(raw)
    if "error" in answer:
        raise ChildFailed(answer["error"])
    return answer["result"]


def _close_inherited(keep: int) -> None:
    """The child keeps stdin as /dev/null, stdout and stderr, and its answer pipe: not the
    helper's private protocol pipe or anything else the parent had open."""
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.close(devnull)
    os.closerange(3, keep)
    os.closerange(keep + 1, 4096)  # ponytail: the helper opens a handful; 4096 is far above any
