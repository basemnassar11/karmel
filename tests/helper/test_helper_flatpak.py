"""Seam 2: a Flatpak Removal through the helper's process boundary.

The helper runs unprivileged in test mode with fake libflatpak objects whose state is a JSON
file (tests/support/fake_flatpak.py). The fake logs, per removal, the folder and FLATPAK_USER_DIR
it ran with, which tells a removal made in the root helper from one made by the child that
dropped to the user. Nothing here touches a real Flatpak installation.
"""

import json

import pytest

from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.helper.protocol import Exit, plan_from_preview
from karmel.history import read_history
from tests.support.fake_flatpak import RUNTIME_METADATA, FakeRef, state_providers
from tests.support.helper_run import REPO, plan_json, run_helper

PLATFORM = "org.freedesktop.Platform"


def app(name, runtime=PLATFORM, appdata=None):
    return FakeRef(name=name, metadata=f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n",
                   appdata=appdata)


def appdata(name, summary="A test app"):
    return (f'<component type="desktop-application"><id>{name}.desktop</id>'
            f'<name>{name} App</name><summary>{summary}</summary></component>')


def runtime(name=PLATFORM):
    return FakeRef(kind="runtime", name=name, branch="24.08", metadata=RUNTIME_METADATA)


class Machine:
    """A state file with a system and a user installation, and the helper run against it."""

    def __init__(self, tmp_path, apt_root, system=(), user=()):
        self.root = apt_root.build()
        self.file = tmp_path / "flatpak-state.json"
        self.file.write_text(json.dumps({"installations": [
            {"per_user": False, "refs": [r.spec() for r in system]},
            {"per_user": True, "refs": [r.spec() for r in user]}]}))

    def state(self) -> dict:
        return json.loads(self.file.read_text())

    def refs(self, per_user: bool) -> list[str]:
        spec = self.state()["installations"][int(per_user)]["refs"]
        return sorted(f"{r['kind']}/{r['name']}/x86_64/{r['branch']}" for r in spec)

    def plan(self, name, per_user=False, user_data=(), steps=None, scan=None):
        """The plan the window would send: made from a real Preview over the same fake state."""
        installations, transactions = state_providers(self.file)
        backend = FlatpakBackend(installations, transactions)
        item = next(i for i in backend.list_items() if i.name == name and i.flatpak.per_user == per_user)
        where = {"system_root": self.root, "home": scan} if scan else {}  # also look for Left-behind Entries
        preview = plan_removal(backend, item, RemovalMode.REMOVE, machine=MachineFacts(),
                               inventory=backend.list_items(), **where)
        return plan_from_preview(preview, user_data, steps)

    def run(self, plan, home=None, **kw):
        env = {"KARMEL_HELPER_TEST_FLATPAK": str(self.file), **kw.pop("env", {})}
        if home:
            env |= {"KARMEL_HELPER_TEST_HOME": str(home), "HOME": str(home),
                    "XDG_DATA_HOME": str(home / ".local/share")}
        return run_helper(self.root, "remove", stdin=plan_json(plan), env=env, **kw)


@pytest.fixture
def machine(tmp_path, apt_root):
    return Machine(tmp_path, apt_root,
                   system=[app("a.Sys"), app("a.Shared"), runtime(), runtime("org.gnome.Platform")],
                   user=[app("a.Usr"), runtime()])


def test_a_system_app_and_its_unused_runtime_are_removed_in_the_root_helper(machine):
    result = machine.run(machine.plan("a.Sys"))

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert result.result["removed"] == ["a.Sys"]
    assert [(s["name"], s["outcome"], s["cleaned"]) for s in result.result["steps"]] == [
        ("unused_runtimes", "done", ["org.gnome.Platform"])]
    assert machine.refs(False) == ["app/a.Shared/x86_64/stable", f"runtime/{PLATFORM}/x86_64/24.08"]
    assert machine.refs(True) == ["app/a.Usr/x86_64/stable", f"runtime/{PLATFORM}/x86_64/24.08"]  # untouched
    log = machine.state()["log"]
    assert {e["installation"] for e in log} == {"system"}
    assert {e["cwd"] for e in log} == {str(REPO)} and {e["flatpak_user_dir"] for e in log} == {None}


def test_a_user_app_is_removed_by_the_child_that_dropped_to_the_user(machine, user_home):
    result = machine.run(machine.plan("a.Usr", per_user=True), home=user_home)

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert result.result["removed"] == ["a.Usr"]
    assert [(s["name"], s["cleaned"]) for s in result.result["steps"]] == [("unused_runtimes", [PLATFORM])]
    assert machine.refs(True) == []
    assert len(machine.refs(False)) == 4  # the system installation is untouched
    log = machine.state()["log"]
    assert {e["installation"] for e in log} == {"user"}
    # the child is in the user's home with the user's installation, not the helper's folder
    assert {e["cwd"] for e in log} == {str(user_home)}
    assert {e["flatpak_user_dir"] for e in log} == {str(user_home / ".local/share/flatpak")}


def test_ticked_leftover_user_data_of_a_flatpak_is_trashed_after_the_removal(machine, user_home):
    (user_home / ".var/app/a.Usr/config").mkdir(parents=True)
    (user_home / ".var/app/a.Usr/config/x").write_text("mine")

    result = machine.run(machine.plan("a.Usr", True, user_data=[user_home / ".var/app/a.Usr"]), home=user_home)

    assert result.code == Exit.OK and result.result["trashed"] == [str(user_home / ".var/app/a.Usr")]
    assert not (user_home / ".var/app/a.Usr").exists()
    assert (user_home / ".local/share/Trash/files/a.Usr/config/x").exists()


def test_a_folder_of_another_app_is_refused_before_anything_is_removed(machine, user_home):
    (user_home / ".var/app/a.Other").mkdir(parents=True)

    result = machine.run(machine.plan("a.Usr", True, user_data=[user_home / ".var/app/a.Other"]), home=user_home)

    assert result.code == Exit.REFUSED
    assert len(machine.refs(True)) == 2 and (user_home / ".var/app/a.Other").exists()


def test_the_appstream_name_never_authorizes_a_leftover_user_data_path(tmp_path, apt_root, user_home):
    machine = Machine(tmp_path, apt_root, system=[app("a.Sys", appdata=appdata("a.Sys")), runtime()])
    folder = user_home / ".var/app/a.Sys App"
    folder.mkdir(parents=True)

    result = machine.run(machine.plan("a.Sys", user_data=[folder]), home=user_home)

    assert result.code == Exit.REFUSED
    assert "Leftover User Data" in result.result["message"]
    assert folder.exists() and "log" not in machine.state()


def test_a_runtime_an_app_still_uses_is_refused_and_nothing_is_uninstalled(machine):
    plan = machine.plan(PLATFORM)  # the Preview would refuse it; the helper must say no on its own

    result = machine.run(plan)

    assert result.code == Exit.REFUSED
    assert "a.Sys" in result.result["message"] and "a.Shared" in result.result["message"]
    assert len(machine.refs(False)) == 4 and "log" not in machine.state()


def test_an_extension_in_use_through_a_runtime_that_is_not_installed_is_refused(tmp_path, apt_root):
    gnome = FakeRef(kind="runtime", name="org.gnome.Platform", branch="47",
                    metadata=f"[Runtime]\nname=g\n\n[Extension {PLATFORM}.GL]\nsubdirectories=true\n")
    gl = FakeRef(kind="runtime", name=f"{PLATFORM}.GL.default", branch="24.08",
                 metadata=f"[Runtime]\nname=gl\n\n[ExtensionOf]\nref=runtime/{PLATFORM}/x86_64/24.08\n")
    gnome_app = FakeRef(name="a.Gnome", metadata="[Application]\nname=a.Gnome\nruntime=org.gnome.Platform/x86_64/47\n")
    machine = Machine(tmp_path, apt_root, system=[gnome_app, gnome, gl])

    result = machine.run(machine.plan(f"{PLATFORM}.GL.default"))

    assert result.code == Exit.REFUSED and "a.Gnome" in result.result["message"]
    assert len(machine.refs(False)) == 3


def test_a_system_change_since_the_preview_changes_nothing(machine):
    plan = machine.plan("a.Sys")
    state = machine.state()
    state["installations"][0]["refs"].append(app("a.New", "org.gnome.Platform").spec())  # a runtime is now used
    machine.file.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert "log" not in machine.state()


def test_a_cleanup_step_that_fails_leaves_the_removal_done_and_says_why(machine):
    state = machine.state()
    state["fail_on"] = "runtime/org.gnome.Platform/x86_64/24.08"
    machine.file.write_text(json.dumps(state))

    result = machine.run(machine.plan("a.Sys"))

    assert result.code == Exit.OK and result.result["status"] == "done"
    (step,) = result.result["steps"]
    assert step["name"] == "unused_runtimes" and step["outcome"] == "failed" and "Could not remove" in step["reason"]
    assert "app/a.Sys/x86_64/stable" not in machine.refs(False)
    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert [(s.name, s.outcome) for s in entry.steps] == [("remove", "done"), ("unused_runtimes", "failed")]
    assert entry.status == "done"


def test_an_unticked_cleanup_step_leaves_the_runtimes_installed(machine):
    result = machine.run(machine.plan("a.Sys", steps=[]))

    assert result.code == Exit.OK and result.result["steps"] == []
    assert machine.refs(False) == ["app/a.Shared/x86_64/stable", f"runtime/{PLATFORM}/x86_64/24.08",
                                   "runtime/org.gnome.Platform/x86_64/24.08"]


def test_a_removal_that_fails_says_the_app_is_still_installed(machine):
    state = machine.state()
    state["fail_on"] = "app/a.Sys/x86_64/stable"
    machine.file.write_text(json.dumps(state))

    result = machine.run(machine.plan("a.Sys"))

    assert result.code == Exit.FAILED and result.result["status"] == "failed"
    assert result.result["state"] == "a.Sys is still installed."
    assert len(machine.refs(False)) == 4  # and no cleanup was attempted
    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert entry.status == "failed" and [(s.name, s.outcome) for s in entry.steps] == [("remove", "failed")]


def test_the_history_records_a_flatpak_removal(machine):
    machine.run(machine.plan("a.Sys"))

    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert entry.kind == "remove" and entry.items == ("app/a.Sys/x86_64/stable",) and entry.status == "done"
    assert [(s.name, s.outcome) for s in entry.steps] == [("remove", "done"), ("unused_runtimes", "done")]
    assert "name" not in entry.details  # no AppStream name: the UI falls back to the app ID


def test_the_history_records_the_appstream_name_from_the_helpers_own_read(tmp_path, apt_root):
    machine = Machine(tmp_path, apt_root, system=[app("a.Sys", appdata=appdata("a.Sys")), runtime()])

    result = machine.run(machine.plan("a.Sys"))

    assert result.code == Exit.OK
    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert entry.details["name"] == "a.Sys App"
    assert (entry.details["origin"], entry.details["per_user"]) == ("flathub", False)


def test_the_history_uses_the_helpers_fresh_read_when_the_name_changes_after_the_preview(tmp_path, apt_root):
    machine = Machine(tmp_path, apt_root, system=[app("a.Sys", appdata=appdata("a.Sys")), runtime()])
    plan = machine.plan("a.Sys")
    state = machine.state()
    for spec in state["installations"][0]["refs"]:
        if spec["name"] == "a.Sys":
            spec["appdata"] = appdata("a.Sys").replace("a.Sys App", "Fresh Name")
    machine.file.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.code == Exit.OK  # the display name is not part of the fingerprint
    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert entry.details["name"] == "Fresh Name"


def test_a_plan_cannot_supply_or_override_the_history_name(tmp_path, apt_root):
    machine = Machine(tmp_path, apt_root, system=[app("a.Sys", appdata=appdata("a.Sys")), runtime()])
    plan = machine.plan("a.Sys").to_dict()
    assert "name" not in plan and "display_name" not in plan

    result = machine.run(plan | {"name": "Spoofed Name"})

    assert result.code == Exit.REFUSED and "log" not in machine.state()
    assert not (machine.root / "var/lib/karmel/history.jsonl").exists()


def test_karmel_itself_is_never_removed(tmp_path, apt_root):
    karmel = FakeRef(name="io.github.basemnassar11.Karmel", metadata=app("x").spec()["metadata"])
    machine = Machine(tmp_path, apt_root, system=[karmel, runtime()])

    result = machine.run(machine.plan("io.github.basemnassar11.Karmel"))

    assert result.code == Exit.REFUSED and "log" not in machine.state()
    assert "needs" in result.result["message"]


@pytest.mark.parametrize("change", [
    {"items": ["app/a.Sys/x86_64/stable;rm"]},  # not a ref
    {"items": ["app/a.Sys/x86_64/stable", "app/a.Usr/x86_64/stable"]},  # two
    {"items": ["--help"]},
    {"per_user": "yes"},
    {"mark_explicit": ["libfoo"]},
])
def test_a_malformed_flatpak_plan_is_refused(machine, change):
    plan = machine.plan("a.Sys").to_dict() | change

    result = machine.run(plan)

    assert result.code == Exit.REFUSED and "log" not in machine.state()


def test_an_apt_plan_cannot_claim_to_be_per_user(machine):
    plan = machine.plan("a.Sys").to_dict() | {"source": "apt", "items": ["libfoo"]}

    assert machine.run(plan).code == Exit.REFUSED
