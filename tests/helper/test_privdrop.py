"""The drop to the invoking user. Tests run unprivileged, where the drop is a no-op for the
user we already are; the root path is checked with the syscalls faked, and for real in the
VM scenario (tests/vm/scenarios/user_data_trash.sh)."""

import os
import pwd

import pytest

from karmel.helper import privdrop
from karmel.helper.privdrop import ChildFailed, PrivilegeDropFailed, drop_to_user, run_as_user

needs_user = pytest.mark.skipif(os.geteuid() == 0, reason="these tests run as a normal user")


@needs_user
def test_dropping_to_the_user_we_already_are_is_a_checked_no_op():
    drop_to_user(os.getuid())  # verifies setuid(0) still fails; raises otherwise


@needs_user
def test_it_cannot_become_a_different_user_without_root():
    other = next(u.pw_uid for u in pwd.getpwall() if u.pw_uid not in (0, os.getuid()))
    with pytest.raises(PrivilegeDropFailed):
        drop_to_user(other)


def test_root_is_never_a_target():
    with pytest.raises(PrivilegeDropFailed):
        drop_to_user(0)


class FakeOs:
    """A root process whose syscalls are recorded and obeyed, to check the order and the checks."""

    def __init__(self, regain=False):
        self.calls = []
        self.ids = {"u": (0, 0, 0), "g": (0, 0, 0)}
        self.groups = [0, 4]
        self.regain = regain

    def geteuid(self):
        return self.ids["u"][1]

    def initgroups(self, name, gid):
        self.calls.append("initgroups")
        self.groups = [gid, 1000]

    def setresgid(self, r, e, s):
        self.calls.append("setresgid")
        self.ids["g"] = (r, e, s)

    def setresuid(self, r, e, s):
        self.calls.append("setresuid")
        self.ids["u"] = (r, e, s)

    def getresuid(self):
        return self.ids["u"]

    def getresgid(self):
        return self.ids["g"]

    def getgroups(self):
        return list(self.groups)

    def setuid(self, u):
        self.calls.append("setuid(0)")
        if not self.regain:
            raise PermissionError

    def seteuid(self, u):
        raise PermissionError

    def setgid(self, g):
        raise PermissionError


def fake_root(monkeypatch, regain=False):
    fake = FakeOs(regain)
    monkeypatch.setattr(privdrop, "os", fake)
    me = pwd.getpwuid(1000) if _has(1000) else next(u for u in pwd.getpwall() if u.pw_uid)
    return fake, me


def _has(uid):
    try:
        pwd.getpwuid(uid)
        return True
    except KeyError:
        return False


def test_as_root_it_drops_groups_then_gid_then_uid_and_proves_root_is_gone(monkeypatch):
    fake, me = fake_root(monkeypatch)

    drop_to_user(me.pw_uid)

    assert fake.calls[:3] == ["initgroups", "setresgid", "setresuid"]
    assert "setuid(0)" in fake.calls  # it tried to come back, and failed
    assert fake.ids == {"u": (me.pw_uid,) * 3, "g": (me.pw_gid,) * 3}
    assert 0 not in fake.groups


def test_if_root_can_be_regained_the_drop_fails(monkeypatch):
    fake, me = fake_root(monkeypatch, regain=True)
    with pytest.raises(PrivilegeDropFailed):
        drop_to_user(me.pw_uid)


def test_a_leftover_root_supplementary_group_fails_the_drop(monkeypatch):
    fake, me = fake_root(monkeypatch)
    fake.initgroups = lambda name, gid: setattr(fake, "groups", [gid, 0])
    with pytest.raises(PrivilegeDropFailed):
        drop_to_user(me.pw_uid)


# -- the forked child ---------------------------------------------------------------

@needs_user
def test_the_child_runs_the_work_in_the_home_folder_and_hands_back_its_result(tmp_path):
    result = run_as_user(os.getuid(), tmp_path, lambda: {"pid": os.getpid(), "cwd": os.getcwd()}, env={})
    assert result["cwd"] == str(tmp_path)
    assert result["pid"] != os.getpid()


@needs_user
def test_the_childs_cwd_and_environment_do_not_leak_into_the_parent(tmp_path):
    before = os.getcwd()
    seen = run_as_user(os.getuid(), tmp_path, lambda: os.environ.get("MARKER"), env={"MARKER": "child"})
    assert seen == "child"
    assert os.getcwd() == before and "MARKER" not in os.environ


@needs_user
def test_the_child_inherits_no_descriptors_beyond_the_standard_three(tmp_path):
    leaked = os.dup(2)  # stands in for the helper's private protocol pipe
    try:
        fds = run_as_user(os.getuid(), tmp_path, lambda: sorted(int(f) for f in os.listdir("/proc/self/fd")), env={})
    finally:
        os.close(leaked)
    assert leaked not in fds
    assert len(set(fds) - {0, 1, 2}) <= 2  # only the result pipe and listdir's own handle


@needs_user
def test_a_failing_child_is_reported_in_the_parent(tmp_path):
    def boom():
        raise RuntimeError("it broke")

    with pytest.raises(ChildFailed, match="it broke"):
        run_as_user(os.getuid(), tmp_path, boom, env={})


@needs_user
def test_a_child_that_dies_is_reported(tmp_path):
    with pytest.raises(ChildFailed, match="without an answer"):
        run_as_user(os.getuid(), tmp_path, lambda: os.kill(os.getpid(), 9), env={})
