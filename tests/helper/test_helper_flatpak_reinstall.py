"""Seam 2: a Flatpak Reinstall through the helper's process boundary, on fake libflatpak.

A real Removal (through the helper) writes the History; the Reinstall reads it. The state file
(tests/support/fake_flatpak.py) holds what is installed and what each remote offers, and logs what
the transactions ran as, which tells a root-side install from one made by the child that dropped
to the user. Nothing here touches a real Flatpak installation.
"""

import json

import pytest

from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.helper.protocol import Exit, plan_from_preview
from karmel.history import history_path, read_history
from tests.support.fake_flatpak import RUNTIME_METADATA, FakeRef, state_providers
from tests.support.helper_run import REPO, plan_json, run_helper
from tests.support.reinstall_run import last_removal, reinstall_plan, run_reinstall, steps_of

PLATFORM = "org.freedesktop.Platform"


def app(name, commit="commit-1", appdata=None):
    return FakeRef(name=name, commit=commit, appdata=appdata,
                   metadata=f"[Application]\nname={name}\nruntime={PLATFORM}/x86_64/24.08\n")


def appdata(name):
    return (f'<component type="desktop-application"><id>{name}.desktop</id>'
            f'<name>{name} App</name><summary>A test app</summary></component>')


def runtime():
    return FakeRef(kind="runtime", name=PLATFORM, branch="24.08", metadata=RUNTIME_METADATA)


class Machine:
    """Two installations, each with an app and its runtime, and a remote offering newer commits."""

    def __init__(self, tmp_path, root):
        self.root, self.file = root, tmp_path / "flatpak-state.json"
        offered = {"flathub": [app("a.Sys", "commit-2"), app("a.Usr", "commit-2"), runtime()]}
        self.file.write_text(json.dumps({"installations": [
            {"per_user": per_user, "refs": [r.spec() for r in refs], "remote_refs": {
                remote: [r.spec() for r in found] for remote, found in offered.items()}}
            for per_user, refs in ((False, [app("a.Sys"), runtime()]), (True, [app("a.Usr"), runtime()]))]}))

    def state(self) -> dict:
        return json.loads(self.file.read_text())

    def refs(self, per_user: bool) -> list[str]:
        return sorted(f"{r['kind']}/{r['name']}/x86_64/{r['branch']}" for r in self.state()["installations"][int(per_user)]["refs"])

    def backend(self):
        return FlatpakBackend(*state_providers(self.file))

    def env(self, home=None, **more):
        env = {"KARMEL_HELPER_TEST_FLATPAK": str(self.file), **more}
        if home:
            env |= {"KARMEL_HELPER_TEST_HOME": str(home), "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share")}
        return env

    def remove(self, name, per_user, home=None):
        backend = self.backend()
        item = next(i for i in backend.list_items() if i.name == name and i.flatpak.per_user == per_user)
        preview = plan_removal(backend, item, RemovalMode.REMOVE, machine=MachineFacts(), inventory=backend.list_items())
        result = run_helper(self.root, "remove", stdin=plan_json(plan_from_preview(preview)), env=self.env(home))
        assert result.code == Exit.OK, result.result
        return last_removal(self.root, f"app/{name}/x86_64/stable")

    def plan(self, entry):
        return reinstall_plan(entry, self.backend())

    def run(self, plan, home=None, **kw):
        return run_reinstall(self.root, plan, env=self.env(home, **kw.pop("env", {})), **kw)


@pytest.fixture
def machine(tmp_path, apt_root):
    return Machine(tmp_path, apt_root.build())


def test_a_removal_records_the_remote_and_installation_it_came_from(machine, user_home):
    entry = machine.remove("a.Usr", True, user_home)

    assert entry.source == "flatpak"
    assert (entry.details["origin"], entry.details["per_user"], entry.details["build"]) == ("flathub", True, "commit-1")


def test_a_reinstall_history_record_carries_the_recorded_appstream_name_forward(machine):
    state = machine.state()
    state["installations"][0]["refs"][0]["appdata"] = appdata("a.Sys")
    machine.file.write_text(json.dumps(state))
    entry = machine.remove("a.Sys", False)
    assert entry.details["name"] == "a.Sys App"

    result = machine.run(machine.plan(entry))

    assert result.code == Exit.OK, result.result
    record = [e for e in read_history(history_path(machine.root)) if e.kind == "reinstall"][-1]
    assert record.details.get("name") == "a.Sys App"


def test_a_system_flatpak_is_reinstalled_in_the_root_helper_with_the_runtime_it_needs(machine):
    entry = machine.remove("a.Sys", False)
    assert machine.refs(False) == []  # the Removal's "unused runtimes" step took the runtime too

    result = machine.run(machine.plan(entry))

    assert result.code == Exit.OK and result.result["installed"] == ["a.Sys"]
    assert machine.refs(False) == ["app/a.Sys/x86_64/stable", f"runtime/{PLATFORM}/x86_64/24.08"]
    log = [e for e in machine.state()["log"] if "installed" in e]
    assert [e["installed"] for e in log] == [f"runtime/{PLATFORM}/x86_64/24.08", "app/a.Sys/x86_64/stable"]
    assert {e["installation"] for e in log} == {"system"} and {e["flatpak_user_dir"] for e in log} == {None}
    assert {e["cwd"] for e in log} == {str(REPO)}


def test_a_user_flatpak_is_reinstalled_by_the_child_that_dropped_to_the_user(machine, user_home):
    entry = machine.remove("a.Usr", True, user_home)

    result = machine.run(machine.plan(entry), home=user_home)

    assert result.code == Exit.OK and result.result["installed"] == ["a.Usr"]
    assert "app/a.Usr/x86_64/stable" in machine.refs(True)
    assert len(machine.refs(False)) == 2  # the system installation is untouched
    log = [e for e in machine.state()["log"] if "installed" in e]
    assert {e["installation"] for e in log} == {"user"}
    assert {e["cwd"] for e in log} == {str(user_home)}
    assert {e["flatpak_user_dir"] for e in log} == {str(user_home / ".local/share/flatpak")}


def test_a_reinstall_is_recorded_in_the_history_and_reports_phases(machine):
    entry = machine.remove("a.Sys", False)

    result = machine.run(machine.plan(entry))

    phases = [(e["phase"], e["cancellable"]) for e in result.events if e["event"] == "phase"]
    assert phases == [("preparing", True), ("changing", False), ("verifying", False)]
    record = [e for e in read_history(history_path(machine.root)) if e.kind == "reinstall"][-1]
    assert (record.status, record.items, record.source) == ("done", entry.items, "flatpak")
    assert steps_of(machine.root) == [("install", "done")]


def test_a_flatpak_installed_again_is_refused(machine):
    entry = machine.remove("a.Sys", False)
    plan = machine.plan(entry)
    machine.run(plan)

    result = machine.run(plan)

    assert result.code == Exit.REFUSED and "installed again already" in result.result["message"]


def test_a_ref_the_remote_dropped_is_refused_and_nothing_is_installed(machine):
    entry = machine.remove("a.Sys", False)
    plan = machine.plan(entry)
    state = machine.state()
    state["installations"][0]["remote_refs"] = {"flathub": []}
    machine.file.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.code == Exit.REFUSED and "no longer offered" in result.result["message"]
    assert "app/a.Sys/x86_64/stable" not in machine.refs(False)


def test_a_remote_that_was_removed_is_refused_with_the_reason(machine):
    entry = machine.remove("a.Sys", False)
    plan = machine.plan(entry)
    state = machine.state()
    state["installations"][0]["remotes"] = []
    machine.file.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.code == Exit.REFUSED and "no longer set up" in result.result["message"]


def test_a_new_commit_since_the_preview_aborts_with_nothing_changed(machine):
    entry = machine.remove("a.Sys", False)
    plan = machine.plan(entry)
    state = machine.state()
    for ref in state["installations"][0]["remote_refs"]["flathub"]:
        ref["commit"] = "commit-3"
    machine.file.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert "app/a.Sys/x86_64/stable" not in machine.refs(False)


def test_a_failing_transaction_is_reported_with_the_state_it_left(machine):
    entry = machine.remove("a.Sys", False)
    state = machine.state()
    state["fail_on"] = "app/a.Sys/x86_64/stable"
    machine.file.write_text(json.dumps(state))

    result = machine.run(machine.plan(entry))

    assert result.code == Exit.FAILED and "Could not install" in result.result["message"]
    assert result.result["state"] == "a.Sys is not installed."
    assert steps_of(machine.root) == [("install", "failed")]


def test_the_plan_must_name_the_installation_the_item_was_removed_from(machine, user_home):
    entry = machine.remove("a.Usr", True, user_home)
    plan = machine.plan(entry).to_dict()

    result = machine.run({**plan, "per_user": False}, home=user_home)

    assert result.code == Exit.REFUSED and "different Flatpak installation" in result.result["message"]


def test_a_flatpak_plan_must_say_which_installation(machine):
    entry = machine.remove("a.Sys", False)
    plan = machine.plan(entry).to_dict()
    del plan["per_user"]

    assert machine.run(plan).code == Exit.REFUSED
