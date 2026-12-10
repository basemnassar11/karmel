"""The window-side launcher, with a fake pkexec (seam 2): it never touches the real pkexec."""

import os
import stat
import sys

import pytest

from karmel.backends.apt import AptBackend
from karmel.helper.protocol import Plan
from karmel.launcher import Launcher, OutcomeKind
from tests.support.helper_run import APT_STEPS, REPO, preview_plan


def fake_pkexec(tmp_path, body: str) -> str:
    path = tmp_path / "pkexec"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    return apt_root.build()


def launcher(tmp_path, root, pkexec_body: str) -> Launcher:
    """A Launcher whose pkexec is a script, and whose helper is the real one in test mode."""
    return Launcher(
        pkexec=fake_pkexec(tmp_path, pkexec_body),
        helper=(sys.executable, "-m", "karmel.helper"),
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(REPO), "KARMEL_HELPER_TEST_ROOT": str(root)},
    )


# What the real pkexec does once the user authenticates: run the program with its arguments.
AUTHORISED = 'while [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n'


def installed(root) -> set[str]:
    return {i.name for i in AptBackend(root).list_items()}


def test_a_dismissed_password_dialog_runs_nothing_and_says_nothing_changed(tmp_path, root):
    ran = tmp_path / "helper-ran"
    outcome = launcher(tmp_path, root, f"touch {ran}\nexit 126\n").run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.DISMISSED
    assert outcome.nothing_changed
    assert "dismissed" in outcome.message and "nothing changed" in outcome.message.lower()
    assert installed(root) == {"app", "lib"}


def test_failed_authentication_or_a_non_administrator_runs_nothing(tmp_path, root):
    outcome = launcher(tmp_path, root, "exit 127\n").run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.NOT_AUTHORIZED
    assert outcome.nothing_changed
    assert "nothing changed" in outcome.message.lower()
    assert installed(root) == {"app", "lib"}


def test_a_missing_pkexec_means_nothing_changed(tmp_path, root):
    missing = Launcher(pkexec=str(tmp_path / "no-such-pkexec"), helper=("x",))

    outcome = missing.run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.UNAVAILABLE
    assert outcome.nothing_changed


def test_pkexec_is_started_without_a_text_fallback_and_with_the_polkit_action_name(tmp_path, root):
    record = tmp_path / "argv"
    body = f'printf "%s\\n" "$@" > {record}\nexit 126\n'

    launcher(tmp_path, root, body).run(preview_plan(root, "app"))

    args = record.read_text().split()
    assert args[0] == "--disable-internal-agent"
    assert args[-1] == "remove"  # argv1, which polkit matches to pick the action


def test_an_approved_removal_streams_progress_and_reports_success(tmp_path, root):
    seen = []

    outcome = launcher(tmp_path, root, AUTHORISED).run(preview_plan(root, "app"), seen.append)

    assert outcome.kind is OutcomeKind.DONE
    assert not outcome.nothing_changed
    assert outcome.removed == ("app", "lib")
    assert [e["phase"] for e in seen if e["event"] == "phase"] == ["preparing", "changing", "verifying"]
    assert installed(root) == set()


def test_a_changed_system_comes_back_as_changed_so_the_window_can_preview_again(tmp_path, root):
    plan = preview_plan(root, "app")
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text().replace("Version: 1.0", "Version: 2.0", 1))

    outcome = launcher(tmp_path, root, AUTHORISED).run(plan)

    assert outcome.kind is OutcomeKind.CHANGED
    assert outcome.nothing_changed
    assert installed(root) == {"app", "lib"}


def test_a_refusal_carries_the_helpers_reason(tmp_path, root):
    plan = preview_plan(root, "app")
    ghost = Plan(plan.action, plan.source, plan.mode, ("ghost",), (), plan.fingerprint)

    outcome = launcher(tmp_path, root, AUTHORISED).run(ghost)

    assert outcome.kind is OutcomeKind.REFUSED
    assert outcome.nothing_changed
    assert outcome.message == "ghost is not installed."


def test_cancel_is_sent_while_preparing(tmp_path, root):
    box = {}

    def on_event(event):
        if event["event"] == "phase" and event["phase"] == "preparing":
            box["sent"] = box["launcher"].cancel()

    box["launcher"] = launcher(tmp_path, root, AUTHORISED)
    outcome = box["launcher"].run(preview_plan(root, "app"), on_event)

    assert box["sent"] is True
    assert outcome.kind is OutcomeKind.CANCELLED
    assert outcome.nothing_changed
    assert installed(root) == {"app", "lib"}


def test_cancel_is_refused_once_the_system_is_changing(tmp_path, root):
    box = {}

    def on_event(event):
        if event["event"] == "phase" and event["phase"] == "changing":
            box["sent"] = box["launcher"].cancel()

    box["launcher"] = launcher(tmp_path, root, AUTHORISED)
    outcome = box["launcher"].run(preview_plan(root, "app"), on_event)

    assert box["sent"] is False
    assert outcome.kind is OutcomeKind.DONE


def test_cancel_with_nothing_running_does_nothing(tmp_path, root):
    assert launcher(tmp_path, root, AUTHORISED).cancel() is False


def test_a_helper_that_dies_without_a_result_is_a_failure_that_says_to_check(tmp_path, root):
    outcome = launcher(tmp_path, root, "kill -9 $$\n").run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.FAILED
    assert not outcome.nothing_changed
    assert "Repair" in outcome.state


def test_a_busy_lock_is_reported_as_retryable(tmp_path, root):
    (root / "LOCKED").write_text("")

    outcome = launcher(tmp_path, root, AUTHORISED).run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.LOCK_BUSY
    assert outcome.nothing_changed


def test_an_interrupted_dpkg_is_reported_as_nothing_changed_with_the_state_described(tmp_path, root):
    plan = preview_plan(root, "app")
    status = root / "var/lib/dpkg/status"
    marker = "Package: lib\nStatus: install ok installed"
    status.write_text(status.read_text().replace(marker, "Package: lib\nStatus: install ok half-configured"))

    outcome = launcher(tmp_path, root, AUTHORISED).run(plan)

    assert outcome.kind is OutcomeKind.BROKEN
    assert outcome.nothing_changed
    assert "lib" in outcome.state and "Repair" in outcome.state
    assert installed(root) == {"app", "lib"}


def test_a_removal_interrupted_part_way_reports_the_state_it_left(tmp_path, root):
    box = Launcher(
        pkexec=fake_pkexec(tmp_path, AUTHORISED), helper=(sys.executable, "-m", "karmel.helper"),
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(REPO), "KARMEL_HELPER_TEST_ROOT": str(root),
             "KARMEL_HELPER_TEST_DPKG": "dies-mid-package"})

    outcome = box.run(preview_plan(root, "app"))

    assert outcome.kind is OutcomeKind.INTERRUPTED
    assert not outcome.nothing_changed
    assert "app" in outcome.state and "Repair" in outcome.state


def test_trashed_user_data_comes_back_in_the_outcome(tmp_path, root, user_home):
    (user_home / ".config/app").mkdir(parents=True)
    mine = launcher(tmp_path, root, AUTHORISED)
    mine._env.update(KARMEL_HELPER_TEST_HOME=str(user_home), XDG_DATA_HOME=str(user_home / ".local/share"))
    outcome = mine.run(preview_plan(root, "app", user_data=[user_home / ".config/app"]))

    assert outcome.kind is OutcomeKind.DONE
    assert outcome.trashed == (str(user_home / ".config/app"),) and outcome.trash_failed == ()


def test_removed_files_come_back_in_the_outcome(tmp_path, root, user_home):
    from karmel.backends.appimage import AppImageBackend
    from tests.support.fs_tree import APPIMAGE_MAGIC
    from tests.support.helper_run import file_preview_plan

    app = user_home / "Applications/Krita.AppImage"
    app.parent.mkdir()
    app.write_bytes(APPIMAGE_MAGIC)
    mine = launcher(tmp_path, root, AUTHORISED)
    mine._env.update(KARMEL_HELPER_TEST_HOME=str(user_home), XDG_DATA_HOME=str(user_home / ".local/share"))

    outcome = mine.run(file_preview_plan(AppImageBackend(user_home, root=root), "Krita", home=user_home))

    assert outcome.kind is OutcomeKind.DONE and outcome.removed == ("Krita",)
    assert outcome.files_trashed == (str(app),) and outcome.files_failed == ()


def test_the_cleanup_steps_that_followed_a_removal_come_back_in_the_outcome(tmp_path, apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("old", auto=True)
    apt_root.add_cached_deb("old_1.0_all.deb", 10)
    root = apt_root.build()
    plan = preview_plan(root, "app", steps=APT_STEPS)

    outcome = launcher(tmp_path, root, AUTHORISED).run(plan)

    assert outcome.kind is OutcomeKind.DONE
    assert [(s.name, s.outcome, s.cleaned) for s in outcome.steps] == [
        ("unused_packages", "done", ("old",)), ("leftover_config", "done", ()),
        ("package_cache", "done", ("old_1.0_all.deb",))]


def test_a_reinstall_runs_through_the_launcher_and_reports_what_went_back(tmp_path, apt_root):
    from tests.support.apt_root import UBUNTU_MAIN
    from tests.support.reinstall_run import last_removal, reinstall_plan

    apt_root.add_installed("app", depends="lib", repos=(UBUNTU_MAIN,))
    apt_root.add_installed("lib", auto=True, repos=(UBUNTU_MAIN,))
    root = apt_root.build()
    runs = launcher(tmp_path, root, AUTHORISED)
    assert runs.run(preview_plan(root, "app")).kind is OutcomeKind.DONE

    outcome = runs.run(reinstall_plan(last_removal(root, "app"), AptBackend(root)))

    assert outcome.kind is OutcomeKind.DONE and outcome.installed == ("app", "lib")
    assert installed(root) == {"app", "lib"}
