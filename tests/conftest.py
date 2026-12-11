import os

# The words and number formats the tests expect are the C locale's, whatever this machine speaks.
# Set before anything imports GLib or Gtk, and inherited by every subprocess a test starts.
os.environ["LC_ALL"] = "C.UTF-8"
os.environ.pop("LANGUAGE", None)

import pytest  # noqa: E402

from tests.support.apt_root import AptRoot  # noqa: E402
from tests.support.fs_tree import FsTree  # noqa: E402


@pytest.fixture
def apt_root(tmp_path):
    """An empty fixture APT root; add packages, then call .build()."""
    return AptRoot(tmp_path / "apt-root")


@pytest.fixture
def tool_root(apt_root):
    """A built APT root whose package `tool` 1.0 has real files and checksums."""
    apt_root.add_installed("tool", "1.0")
    apt_root.add_payload(
        "tool",
        {"/usr/bin/tool": b"binary", "/usr/share/tool/data": b"data", "/etc/tool.conf": b"default"},
        conffiles=("/etc/tool.conf",),
    )
    return apt_root.build()


@pytest.fixture
def fs(tmp_path):
    """A fixture filesystem tree (fake home, /opt, /usr/local)."""
    return FsTree(tmp_path / "fs")


@pytest.fixture
def snapd(tmp_path):
    """A fake snapd on a Unix socket; add snaps, then call .start()."""
    from tests.support.fake_snapd import FakeSnapd

    fake = FakeSnapd(tmp_path)
    yield fake
    fake.stop()


@pytest.fixture
def user_home():
    """A fake home folder for Trash tests. Gio refuses to trash on a tmpfs such as /tmp, so
    it lives inside the repository (a normal filesystem) and is removed afterwards."""
    import shutil
    import tempfile
    from pathlib import Path

    base = Path(__file__).resolve().parents[1] / ".karmel-test-tmp"
    base.mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="home-", dir=base))
    yield home
    shutil.rmtree(home, ignore_errors=True)
