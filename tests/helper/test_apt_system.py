"""The real AptSystem's guards, run against a fixture root.

Its commit and apt-mark steps change the machine, so they are never called here
(they are exercised in a disposable VM by the LXD scenarios); these tests stop short of them.
"""

import pytest

from karmel.helper.apt_system import AptSystem, NotStarted, is_lock_error


@pytest.fixture
def root(apt_root):
    apt_root.add_installed("app", depends="lib")
    apt_root.add_installed("lib", auto=True)
    apt_root.add_installed("old", auto=True)
    return apt_root.build()


def test_the_marks_are_the_item_and_its_new_orphans_but_not_unused_packages(root):
    _, marked = AptSystem(root).marked_for_removal("app", purge=False)

    assert marked == {"app", "lib"}


def test_a_removal_whose_marks_differ_from_the_preview_does_not_start(root):
    with pytest.raises(NotStarted):
        AptSystem(root).remove("app", False, {"app"}, lambda done, total: None)  # lib is missing


@pytest.mark.parametrize("text, busy", [
    ("E:Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 42 (apt)", True),
    ("Failed to lock directory: held by process 7", True),
    ("E:Could not open lock file /var/lib/dpkg/lock-frontend - open (13: Permission denied)", False),
    ("installArchives() failed", False),
])
def test_only_a_held_lock_counts_as_a_busy_lock(text, busy):
    assert is_lock_error(SystemError(text)) is busy
