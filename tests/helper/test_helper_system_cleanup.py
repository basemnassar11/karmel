"""Seam 2: "Clean up system" through the helper's process boundary: every Source's Cleanup Steps
in one approved Operation, with no Removal. APT runs on a fixture root, snap against a fake snapd,
Flatpak on fake libflatpak (system installation in the root helper, user installation only in the
child that dropped to the user), Left-behind Entries on a fixture home."""

import json

import pytest

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind
from karmel.core.protected import MachineFacts
from karmel.core.system_cleanup import plan_cleanup
from karmel.helper.protocol import Exit, plan_from_cleanup
from karmel.history import read_history
from tests.core.test_flatpak_removal_preview import PLATFORM, app, runtime
from tests.helper.test_helper_removal import installed
from tests.support.fake_flatpak import state_providers
from tests.support.helper_run import plan_json, run_helper

KDE, GNOME = "org.kde.Platform", "org.gnome.Platform"


class Machine:
    def __init__(self, tmp_path, apt_root, snapd):
        apt_root.add_installed("htop")
        apt_root.add_installed("lib-old", auto=True)
        apt_root.add_removed_with_config("long-gone")
        apt_root.add_cached_deb("old_1.0_all.deb", 4096)
        self.root, self.snapd = apt_root.build(), snapd
        snapd.add_snap("gimp")
        snapd.add_old_revision("gimp", "7")
        self.home = tmp_path / "home"
        self.autostart = self.home / ".config/autostart/old.desktop"
        self.autostart.parent.mkdir(parents=True)
        self.autostart.write_text("[Desktop Entry]\nType=Application\nName=X\nExec=/opt/gone/prog\n")
        self.flatpak = tmp_path / "flatpak-state.json"
        self.flatpak.write_text(json.dumps({"installations": [
            {"per_user": False, "refs": [r.spec() for r in (app("a.Sys"), runtime(), runtime(GNOME))]},
            {"per_user": True, "refs": [r.spec() for r in (app("a.Usr", KDE), runtime(KDE), runtime(PLATFORM))]}]}))
        snapd.start()

    def plan(self, ticked=None):
        """The plan the window would send: made from a real Preview of this same machine."""
        installations, transactions = state_providers(self.flatpak)
        preview = plan_cleanup(
            AptBackend(self.root), SnapBackend(self.snapd.socket), FlatpakBackend(installations, transactions),
            machine=MachineFacts(), system_root=self.root, home=self.home)
        return plan_from_cleanup(preview, ticked)

    def run(self, plan, env=None, **kw):
        env = {"KARMEL_HELPER_TEST_SNAPD": str(self.snapd.socket), "KARMEL_HELPER_TEST_FLATPAK": str(self.flatpak),
               "KARMEL_HELPER_TEST_HOME": str(self.home), "HOME": str(self.home), **(env or {})}
        return run_helper(self.root, "cleanup", stdin=plan_json(plan), env=env, **kw)

    def flatpak_refs(self, per_user):
        spec = json.loads(self.flatpak.read_text())["installations"][int(per_user)]["refs"]
        return sorted(r["name"] for r in spec)

    def apt_status(self):
        return (self.root / "var/lib/dpkg/status").read_text()


@pytest.fixture
def machine(tmp_path, apt_root, snapd):
    return Machine(tmp_path, apt_root, snapd)


def outcomes(result):
    return [(s["name"], s["outcome"]) for s in result.result["steps"]]


def test_one_approval_runs_every_sources_steps_and_reports_each(machine):
    result = machine.run(machine.plan())

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert outcomes(result) == [
        ("unused_packages", "done"), ("leftover_config", "done"), ("package_cache", "done"),
        ("old_snap_revisions", "done"), ("unused_runtimes", "done"), ("left_behind", "done")]
    cleaned = {s["name"]: s["cleaned"] for s in result.result["steps"]}
    assert cleaned["unused_packages"] == ["lib-old"]
    assert cleaned["leftover_config"] == ["long-gone"]
    assert cleaned["package_cache"] == ["old_1.0_all.deb"]
    assert cleaned["old_snap_revisions"] == ["gimp 7"]
    assert sorted(cleaned["unused_runtimes"]) == [PLATFORM, GNOME]  # one in each installation
    assert result.result["removed"] == []
    assert all(isinstance(s["space_freed"], int) for s in result.result["steps"])


def test_each_source_really_changed(machine):
    machine.run(machine.plan())

    assert installed(machine.root) == {"htop": True}  # lib-old removed; long-gone purged, not just removed
    assert "long-gone" not in machine.apt_status()
    assert not list((machine.root / "var/cache/apt/archives").glob("*.deb"))
    assert machine.snapd.posts == [("/v2/snaps/gimp", {"action": "remove", "revision": "7"})]
    assert machine.flatpak_refs(per_user=False) == ["a.Sys", PLATFORM]
    assert machine.flatpak_refs(per_user=True) == ["a.Usr", KDE]  # the unused one went, the one in use stayed
    assert not machine.autostart.exists()


def test_the_user_installation_is_only_ever_changed_by_the_child_that_dropped_to_the_user(machine):
    machine.run(machine.plan(), env={"FLATPAK_USER_DIR": "/root/must-not-be-used"})

    log = {e["installation"]: e for e in json.loads(machine.flatpak.read_text())["log"]}
    assert log["user"]["flatpak_user_dir"] == str(machine.home / ".local/share/flatpak")
    assert log["system"]["flatpak_user_dir"] != log["user"]["flatpak_user_dir"]


def test_the_steps_are_events_and_History_records_a_cleanup_with_each_step(machine):
    result = machine.run(machine.plan())

    events = [(e["name"], e["outcome"]) for e in result.events if e["event"] == "step"]
    assert events == outcomes(result)
    assert [e["phase"] for e in result.events if e["event"] == "phase"] == ["preparing", "changing"]
    (entry,) = read_history(machine.root / "var/lib/karmel/history.jsonl")
    assert (entry.kind, entry.status, entry.items) == ("cleanup", "done", ())
    assert [(s.name, s.outcome) for s in entry.steps] == events
    assert entry.space_freed == result.result["space_freed"]


def test_an_unticked_step_does_not_run_and_its_entries_stay(machine):
    plan = machine.plan([CleanupKind.UNUSED_PACKAGES, CleanupKind.UNUSED_RUNTIMES])

    result = machine.run(plan)

    assert outcomes(result) == [("unused_packages", "done"), ("unused_runtimes", "done")]
    assert machine.snapd.posts == [] and machine.autostart.exists()
    assert "long-gone" in machine.apt_status()


def test_a_protected_package_in_autoremove_skips_that_step_and_the_rest_still_run(tmp_path, apt_root, snapd):
    apt_root.add_installed("sudo", auto=True)
    machine = Machine(tmp_path, apt_root, snapd)
    preview_kinds = list(CleanupKind)  # the window sends a skipped step too, so the summary can say so

    result = machine.run(machine.plan(preview_kinds))

    steps = {s["name"]: s for s in result.result["steps"]}
    assert steps["unused_packages"]["outcome"] == "skipped" and "sudo" in steps["unused_packages"]["reason"]
    assert steps["package_cache"]["outcome"] == "done" and steps["old_snap_revisions"]["outcome"] == "done"
    assert "sudo" in machine.apt_status() and "lib-old" in machine.apt_status()


def test_a_failing_step_is_reported_and_neither_stops_the_others_nor_undoes_anything(machine):
    result = machine.run(machine.plan(), env={"KARMEL_HELPER_TEST_DPKG": "unused-fails"})

    assert result.code == Exit.OK and result.result["status"] == "done"
    assert dict(outcomes(result))["unused_packages"] == "failed"
    assert dict(outcomes(result))["old_snap_revisions"] == "done"
    assert "lib-old" in machine.apt_status()


def test_a_system_that_changed_since_the_preview_aborts_with_nothing_changed(machine):
    plan = machine.plan()
    machine.snapd.add_old_revision("gimp", "8")

    result = machine.run(plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert machine.snapd.posts == [] and "lib-old" in machine.apt_status()
    assert machine.flatpak_refs(per_user=True) == ["a.Usr", PLATFORM, KDE]


def test_a_change_in_the_user_installation_alone_is_caught(machine):
    plan = machine.plan()
    state = json.loads(machine.flatpak.read_text())
    state["installations"][1]["refs"].append(runtime("org.extra.Platform").spec())
    machine.flatpak.write_text(json.dumps(state))

    result = machine.run(plan)

    assert result.result["status"] == "changed"
    assert "org.extra.Platform" in machine.flatpak_refs(per_user=True)


def test_a_busy_package_lock_changes_nothing(machine):
    (machine.root / "LOCKED").write_text("")

    result = machine.run(machine.plan())

    assert result.code == Exit.LOCK_BUSY and result.result["status"] == "lock_busy"
    assert machine.snapd.posts == []


def test_a_cancel_request_before_the_system_changes_is_honoured(machine):
    stdin = plan_json(machine.plan()) + b'{"cancel": true}\n'

    result = run_helper(machine.root, "cleanup", stdin=stdin, env={
        "KARMEL_HELPER_TEST_SNAPD": str(machine.snapd.socket), "KARMEL_HELPER_TEST_FLATPAK": str(machine.flatpak),
        "KARMEL_HELPER_TEST_HOME": str(machine.home), "HOME": str(machine.home)})

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "cancelled"
    assert machine.snapd.posts == [] and "lib-old" in machine.apt_status()


def test_a_plan_naming_an_active_snap_revision_is_abandoned_even_with_a_matching_fingerprint(machine):
    plan = machine.plan().to_dict()
    plan["old_revisions"].append(["gimp", "42"])  # gimp's active revision, which no Preview ever listed

    result = machine.run(plan)

    assert result.code == Exit.NOTHING_CHANGED and result.result["status"] == "changed"
    assert machine.snapd.posts == [] and "lib-old" in machine.apt_status()
