"""Seam 2: everything the helper must refuse, driven through its process boundary.

Each case runs the real helper as a subprocess in test mode against a fixture
APT root, and checks three things: it exits with its "refused" code (never
pkexec's 126 or 127), it says why in a result line, and the fixture is untouched.
"""

import pytest

from karmel.helper.protocol import Exit
from tests.support.helper_run import plan_json, preview_plan, run_helper, valid_plan


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("old", auto=True)
    apt_root.add_installed("htop")
    apt_root.add_installed("sudo")
    return apt_root.build()


def state(root):
    """The package system's files; the History (var/lib/karmel) is the helper's own log, not state."""
    return {p.name: p.read_bytes() for p in (root / "var/lib").rglob("*")
            if p.is_file() and "karmel" not in p.parts}


def assert_refused(result, root, before, code=Exit.REFUSED):
    assert result.code == code
    assert result.code not in (126, 127)
    assert result.result["status"] == ("refused" if code is Exit.REFUSED else "changed")
    assert result.result["message"]
    assert state(root) == before


def refused(root, *argv, stdin=b"", **kw):
    before = state(root)
    result = run_helper(root, *argv, stdin=stdin, **kw)
    assert_refused(result, root, before)
    return result


# -- who started it -------------------------------------------------------------

def test_without_pkexec_or_test_mode_it_refuses_to_run(root):
    refused(root, "remove", stdin=plan_json(valid_plan(root)), test_mode=False)


@pytest.mark.parametrize("uid", ["0", "abc", "-5", "", "99999999", "1 ", "0x10"])
def test_a_bad_invoking_uid_is_refused(root, uid):
    refused(root, "remove", stdin=plan_json(valid_plan(root)), env={"PKEXEC_UID": uid})


def test_test_mode_never_runs_as_root():
    from karmel.helper.main import RunMode, resolve_run_mode

    mode = resolve_run_mode(euid=0, environ={"KARMEL_HELPER_TEST_ROOT": "/tmp/x"})

    assert mode.error and "pkexec" in mode.error
    assert isinstance(mode, RunMode) and mode.uid is None


# -- the command line -------------------------------------------------------------

@pytest.mark.parametrize("argv", [(), ("rm",), ("Remove",), ("remove", "extra"), ("--test-mode",),
                                  ("remove; id",), ("",)])
def test_only_one_known_action_is_accepted_as_the_argument(root, argv):
    refused(root, *argv, stdin=plan_json(valid_plan(root)))


def test_the_plan_must_name_the_action_polkit_authorised(root):
    # Authorised for "cleanup" (the dialog said so) but the plan asks for a removal.
    refused(root, "cleanup", stdin=plan_json(valid_plan(root)))


# -- the plan on stdin ----------------------------------------------------------

@pytest.mark.parametrize("stdin", [
    b"", b"\n", b"not json\n", b"[]\n", b"null\n", b'"remove"\n', b"\xff\xfe\n",
    b"x" * 200_000 + b"\n", b"[" * 50_000 + b"\n", b'{"action": "remove"\n',
])
def test_a_plan_that_is_not_one_json_object_is_refused(root, stdin):
    refused(root, "remove", stdin=stdin)


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"version": 2}, {"version": "1"}, {"source": "snap"}, {"source": "APT"},
    {"mode": "purge"}, {"mode": None}, {"action": "cleanup"}, {"action": ["remove"]},
    {"items": []}, {"items": ["app", "htop"]}, {"items": "app"}, {"items": [1]}, {"items": None},
    {"mark_explicit": "lib"}, {"mark_explicit": [3]}, {"mark_explicit": ["lib"] * 1000},
    {"fingerprint": "xyz"}, {"fingerprint": 5}, {"fingerprint": "A" * 64}, {"fingerprint": "0" * 63},
])
def test_a_plan_with_bad_fields_is_refused(root, change):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), **change}))


@pytest.mark.parametrize("key", ["action", "source", "mode", "items", "mark_explicit", "fingerprint", "version"])
def test_a_plan_missing_a_field_is_refused(root, key):
    plan = valid_plan(root)
    del plan[key]

    refused(root, "remove", stdin=plan_json(plan))


BAD_NAMES = [
    "htop; rm -rf /", "$(id)", "`id`", "a b", "app\nlib", "../etc/passwd", "/usr/bin/x", "-rf",
    "--purge", "", "a", "App", "app|lib", "app&", "app>x", "app'", 'app"', "app*", "app\x00",
    "é" * 3, "x" * 300, "app:", ":amd64", "app:amd 64",
]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_an_item_name_that_is_not_a_package_name_is_refused(root, name):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), "items": [name]}))


@pytest.mark.parametrize("name", BAD_NAMES)
def test_a_dependency_name_that_is_not_a_package_name_is_refused(root, name):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), "mark_explicit": [name]}))


# -- names that look fine but are not installed ----------------------------------------

def test_a_package_that_is_not_installed_is_refused(root):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), "items": ["ghost"]}))


def test_a_package_that_is_only_available_is_refused(apt_root):
    apt_root.add_installed("app")
    apt_root.add_available("elsewhere", "1.0")
    root = apt_root.build()

    refused(root, "remove", stdin=plan_json({**valid_plan(root), "items": ["elsewhere"]}))


def test_a_dependency_to_keep_that_is_not_installed_is_refused(root):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), "mark_explicit": ["ghost"]}))


def test_the_item_cannot_also_be_a_dependency_to_keep(root):
    refused(root, "remove", stdin=plan_json({**valid_plan(root), "mark_explicit": ["app"]}))


# -- the helper's own checks, not the window's -----------------------------------------

def test_a_protected_item_is_refused_even_with_a_matching_fingerprint(root):
    plan = preview_plan(root, "sudo")  # the window would never send this; a hand-made plan might

    refused(root, "remove", stdin=plan_json(plan))


def test_a_dependency_to_keep_that_is_no_orphan_of_this_removal_is_a_changed_system(root):
    plan = preview_plan(root, "app").to_dict()
    plan["mark_explicit"] = ["htop"]  # installed, but not something this Removal would take

    before = state(root)
    result = run_helper(root, "remove", stdin=plan_json(plan))

    assert_refused(result, root, before, code=Exit.NOTHING_CHANGED)


def test_exit_codes_stay_clear_of_pkexecs_own():
    assert all(code < 126 for code in Exit)


def test_every_rejection_is_one_json_line_a_launcher_can_read(root):
    result = run_helper(root, "nope", stdin=b"")

    assert [e["event"] for e in result.events] == ["result"]
