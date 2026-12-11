"""The helper's Protected Item check knows the desktop session the window runs in (spec #15 > Protected Items).

The window names its session in the plan; the helper has no desktop session of its own as root.
The name can only add protections: a missing or empty one is today's behaviour.
"""

import pytest

from karmel.backends.apt import AptBackend
from karmel.helper.protocol import Exit
from karmel.launcher import Launcher
from tests.support.helper_run import plan_json, preview_plan, run_helper


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("gnome-shell")
    apt_root.add_installed("xfce4-session")
    return apt_root.build()


def installed(root) -> set[str]:
    return {i.name for i in AptBackend(root).list_items()}


def with_session(root, name, session) -> bytes:
    return plan_json({**preview_plan(root, name).to_dict(), "session": session})


def test_a_package_of_the_desktop_the_window_runs_in_is_refused(root):
    result = run_helper(root, "remove", stdin=with_session(root, "gnome-shell", "ubuntu:GNOME"))

    assert result.code == Exit.REFUSED and "needs" in result.result["message"]
    assert installed(root) == {"gnome-shell", "xfce4-session"}


def test_the_session_only_protects_its_own_desktop(root):
    result = run_helper(root, "remove", stdin=with_session(root, "xfce4-session", "ubuntu:GNOME"))

    assert result.code == Exit.OK
    assert installed(root) == {"gnome-shell"}


def test_a_plan_without_a_session_removes_what_the_preview_allowed(root):
    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "gnome-shell")))

    assert result.code == Exit.OK


@pytest.mark.parametrize("session", ["GNOME; rm -rf /", 7, "x" * 300, "ubuntu GNOME"])
def test_a_session_that_is_not_plain_desktop_names_is_rejected(root, session):
    result = run_helper(root, "remove", stdin=with_session(root, "xfce4-session", session))

    assert result.code == Exit.REFUSED
    assert installed(root) == {"gnome-shell", "xfce4-session"}


def test_the_launcher_sends_the_windows_session_to_the_helper(tmp_path, monkeypatch, root):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    sent = tmp_path / "sent"
    pkexec = tmp_path / "pkexec"
    pkexec.write_text(f"#!/bin/sh\nhead -n1 > {sent}\nexit 126\n")
    pkexec.chmod(0o755)

    Launcher(pkexec=str(pkexec), helper=("x",)).run(preview_plan(root, "xfce4-session"))

    assert '"session": "ubuntu:GNOME"' in sent.read_text()
