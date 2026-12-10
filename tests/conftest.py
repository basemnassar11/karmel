import pytest

from tests.support.apt_root import AptRoot
from tests.support.fs_tree import FsTree


@pytest.fixture
def apt_root(tmp_path):
    """An empty fixture APT root; add packages, then call .build()."""
    return AptRoot(tmp_path / "apt-root")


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
