"""The .deb, built without root and inspected with dpkg-deb. It is never installed here (see
tests/vm/scenarios/deb_install.sh for that). Seams: the package's file list and control data,
and the Trust Rating page against the rules."""

import importlib.util
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from karmel.launcher import HELPER_PATH

REPO = Path(__file__).resolve().parents[1]
NEEDS = ("dpkg-buildpackage", "dpkg-deb", "dh")


@pytest.fixture(scope="module")
def deb(tmp_path_factory):
    if not all(shutil.which(t) for t in NEEDS):
        pytest.skip("dpkg-dev and debhelper are not installed")
    work = tmp_path_factory.mktemp("deb")
    src = work / "karmel-src"
    shutil.copytree(REPO, src, ignore=shutil.ignore_patterns(
        ".git", ".claude", ".agents", "__pycache__", ".karmel-test-tmp", ".pytest_cache"))
    built = subprocess.run(["dpkg-buildpackage", "-us", "-uc", "-b"], cwd=src,
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    (path,) = work.glob("karmel_*_all.deb")
    return path


def dpkg_deb(deb, flag, *fields):
    return subprocess.run(["dpkg-deb", flag, str(deb), *fields], check=True, capture_output=True, text=True).stdout


def listing(deb) -> dict[str, tuple[str, str]]:
    """Path in the package -> (mode, owner/group)."""
    files = {}
    for line in dpkg_deb(deb, "-c").splitlines():
        mode, owner, _size, _date, _time, path = line.split(None, 5)
        files[path.removeprefix(".")] = (mode, owner)
    return files


def test_the_helper_sits_at_the_path_the_launcher_calls_owned_by_root_and_not_writable(deb):
    assert listing(deb)[HELPER_PATH] == ("-rwxr-xr-x", "root/root")


def test_the_polkit_policy_names_that_same_helper_and_is_owned_by_root(deb, tmp_path):
    policy = "/usr/share/polkit-1/actions/io.github.basemnassar11.Karmel.policy"
    assert listing(deb)[policy] == ("-rw-r--r--", "root/root")
    subprocess.run(["dpkg-deb", "-x", str(deb), str(tmp_path)], check=True)
    paths = {a.text for a in ET.parse(tmp_path / policy.lstrip("/")).iter("annotate")
             if a.get("key") == "org.freedesktop.policykit.exec.path"}
    assert paths == {HELPER_PATH}


def test_every_file_in_the_package_is_owned_by_root_and_no_one_else_can_write_it(deb):
    for path, (mode, owner) in listing(deb).items():
        assert owner == "root/root", path
        assert mode[5] == mode[8] == "-", f"{path} is writable by group or others: {mode}"


def test_the_app_the_launcher_and_the_desktop_entry_are_installed(deb):
    files = listing(deb)
    assert files["/usr/bin/karmel"][0] == "-rwxr-xr-x"
    assert "/usr/lib/karmel/karmel/ui/app.py" in files
    assert "/usr/share/applications/io.github.basemnassar11.Karmel.desktop" in files
    assert not [p for p in files if "__pycache__" in p or "/tests/" in p]


def test_it_depends_on_what_the_app_and_the_helper_import_and_run(deb):
    depends = dpkg_deb(deb, "-f", "Depends")
    for package in ("python3-apt", "python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1",
                    "gir1.2-flatpak-1.0", "pkexec", "polkitd"):
        assert re.search(rf"\b{re.escape(package)}\b", depends), package


def test_the_licence_is_gpl_3_or_later_and_the_version_is_the_projects(deb):
    pyproject = (REPO / "pyproject.toml").read_text()
    assert 'license = "GPL-3.0-or-later"' in pyproject
    assert dpkg_deb(deb, "-f", "Version").strip() == re.search(r'^version = "(.+)"', pyproject, re.M)[1]
    assert "License: GPL-3+" in (REPO / "debian/copyright").read_text()
    assert "/usr/share/doc/karmel/copyright" in listing(deb)


def test_the_launcher_and_the_helper_find_the_same_package_in_the_same_place():
    for script in ("data/karmel", "data/karmel-helper"):
        assert 'sys.path.insert(0, "/usr/lib/karmel")' in (REPO / script).read_text(), script


def trust_doc():
    spec = importlib.util.spec_from_file_location("trust_doc", REPO / "scripts/trust_doc.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_trust_rating_page_is_the_rules_table_rendered():
    assert (REPO / "docs/trust-rating.md").read_text() == trust_doc().render(), \
        "run: python3 scripts/trust_doc.py"


def test_the_trust_rating_page_has_one_row_per_rule_with_its_level():
    from karmel.core.trust import RULES

    rows = re.findall(r"^\| (Trusted|Likely safe|Unverified|Risky) \|",
                      (REPO / "docs/trust-rating.md").read_text(), re.M)
    names = {0: "Risky", 1: "Unverified", 2: "Likely safe", 3: "Trusted"}
    assert rows == [names[int(r.highest_level)] for r in RULES]


def test_the_repository_ships_the_gpl_3_licence_text():
    text = (REPO / "LICENSE").read_text()
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Version 3, 29 June 2007" in text


def test_no_tracked_file_still_names_the_repository_by_its_old_name():
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True,
                             capture_output=True).stdout.decode().split("\0")
    stale = [f for f in tracked if f and (REPO / f).is_file()
             and b"ubuntu-pm-" + b"karmel" in (REPO / f).read_bytes()]
    assert stale == []
