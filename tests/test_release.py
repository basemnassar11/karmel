"""Tests for version bumping and release packaging helpers."""

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import shutil
import subprocess

import pytest

REPO = Path(__file__).resolve().parents[1]


def load_bump_module():
    spec = importlib.util.spec_from_file_location("bump_version", REPO / "scripts/bump_version.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sample_repo(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "karmel"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    debian = tmp_path / "debian"
    debian.mkdir()
    (debian / "control").write_text(
        "Source: karmel\nMaintainer: Basem Nassar <basemnassar11@users.noreply.github.com>\n",
        encoding="utf-8",
    )
    (debian / "changelog").write_text(
        "karmel (0.1.0) noble; urgency=medium\n\n"
        "  * First release.\n\n"
        " -- Basem Nassar <basemnassar11@users.noreply.github.com>  Fri, 11 Dec 2026 02:20:38 +0300\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.mark.parametrize(
    ("bump", "expected"),
    [
        ("patch", "0.1.1"),
        ("minor", "0.2.0"),
        ("major", "1.0.0"),
        ("0.5.0", "0.5.0"),
    ],
)
def test_next_version_computes_semver_bumps(bump, expected):
    mod = load_bump_module()
    assert mod.next_version("0.1.0", bump) == expected


@pytest.mark.parametrize("bad", ["0.1.0", "0.0.9", "v0.2.0", "1.2", "invalid"])
def test_next_version_rejects_invalid_or_non_increasing_versions(bad):
    mod = load_bump_module()
    with pytest.raises(ValueError):
        mod.next_version("0.1.0", bad)


def test_bump_version_updates_pyproject_and_debian_changelog(sample_repo):
    mod = load_bump_module()
    now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)

    new_ver = mod.bump_version(
        sample_repo,
        "patch",
        messages=["Fix Flatpak icon lookup."],
        now=now,
    )

    assert new_ver == "0.1.1"
    assert 'version = "0.1.1"' in (sample_repo / "pyproject.toml").read_text(encoding="utf-8")

    changelog = (sample_repo / "debian/changelog").read_text(encoding="utf-8")
    assert changelog.startswith("karmel (0.1.1) noble; urgency=medium\n\n  * Fix Flatpak icon lookup.\n")
    assert "karmel (0.1.0) noble; urgency=medium" in changelog

    if shutil.which("dpkg-parsechangelog"):
        parsed = subprocess.run(
            ["dpkg-parsechangelog", "-l", str(sample_repo / "debian/changelog"), "-S", "Version"],
            check=True,
            capture_output=True,
            text=True,
        )
        assert parsed.stdout.strip() == "0.1.1"


def test_bump_version_cli_prints_new_version(sample_repo):
    result = subprocess.run(
        ["python3", str(REPO / "scripts/bump_version.py"), "minor", "--root", str(sample_repo), "-m", "Add search"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "0.2.0"
    assert 'version = "0.2.0"' in (sample_repo / "pyproject.toml").read_text(encoding="utf-8")
