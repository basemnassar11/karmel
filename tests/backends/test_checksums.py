"""Checksum verification of installed APT files against dpkg's md5sums."""

import os

import pytest

from karmel.backends.checksums import verify_package


@pytest.fixture
def root(tool_root):
    return tool_root


def test_intact_files_pass(root):
    result = verify_package(root, "tool")

    assert result.done and result.failed == () and result.unreadable == ()
    assert result.checked == 2  # the configuration file is not counted


def test_a_modified_file_fails_and_is_named(root):
    (root / "usr/bin/tool").write_bytes(b"tampered")

    assert verify_package(root, "tool").failed == ("/usr/bin/tool",)


def test_configuration_files_are_excluded(root):
    (root / "etc/tool.conf").write_bytes(b"edited by the user")

    result = verify_package(root, "tool")

    assert result.failed == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_files_are_noted_and_do_not_fail(root):
    (root / "usr/share/tool/data").chmod(0)

    result = verify_package(root, "tool")

    assert result.unreadable == ("/usr/share/tool/data",)
    assert result.failed == ()
    assert result.checked == 1


def test_a_package_without_md5sums_checks_nothing(apt_root):
    apt_root.add_installed("bare")

    result = verify_package(apt_root.build(), "bare")

    assert result.done and result.checked == 0 and result.failed == ()
