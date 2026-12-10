import pytest

from tests.support.apt_root import AptRoot


@pytest.fixture
def apt_root(tmp_path):
    """An empty fixture APT root; add packages, then call .build()."""
    return AptRoot(tmp_path / "apt-root")
