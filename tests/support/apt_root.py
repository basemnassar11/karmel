"""Build a fixture APT root: a fake machine's dpkg state in a temp dir.

The real APT backend (python-apt) is pointed at the result, so apt's actual
code runs with no root and no change to the real system. Describe a system
state with the add_* methods, then call build() to get the root path.
"""

from __future__ import annotations

import gzip
import hashlib
import os
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

ARCH = "amd64"
_SUITE = "noble"
_LISTS_FILE = f"fixture.test_ubuntu_dists_{_SUITE}_main_binary-{ARCH}_Packages"


@dataclass(frozen=True)
class Repo:
    """A configured repository, as apt sees it in its lists."""

    site: str = "archive.ubuntu.test"
    origin: str = "Ubuntu"
    suite: str = "noble"
    component: str = "main"
    signed: bool = True


UBUNTU_MAIN = Repo()


@dataclass
class _Package:
    name: str
    version: str
    installed_size_kb: int
    section: str
    priority: str
    essential: bool
    depends: str
    description: str
    repos: tuple[Repo, ...] = ()
    config_files_only: bool = False  # dpkg's "rc" state: removed, configuration kept


@dataclass
class AptRoot:
    path: Path
    _installed: list[_Package] = field(default_factory=list)
    _available: list[_Package] = field(default_factory=list)
    _auto: set[str] = field(default_factory=set)
    _initial: set[str] = field(default_factory=set)
    _files: dict[str, list[str]] = field(default_factory=dict)
    _desktop: dict[str, str] = field(default_factory=dict)
    _installed_at: dict[str, datetime] = field(default_factory=dict)
    _payload: dict[str, dict[str, bytes]] = field(default_factory=dict)
    _conffiles: dict[str, list[str]] = field(default_factory=dict)
    _contents: dict[str, tuple[str, int]] = field(default_factory=dict)
    _rc: list[_Package] = field(default_factory=list)
    _cache: dict[str, int] = field(default_factory=dict)

    def add_files(self, name: str, files: dict[str, tuple[str, int]]) -> None:
        """Make an installed package own files: {absolute path: (text, mode)}."""
        self._files.setdefault(name, []).extend(files)
        self._contents.update(files)

    def add_payload(self, name: str, files: dict[str, bytes], *, conffiles: tuple[str, ...] = ()) -> None:
        """Give an added package real files (path -> content) under the root.

        build() writes them and the package's md5sums (conffiles included, as
        dpkg-deb does) from this content; change a file afterwards to make it
        fail its checksum.
        """
        self._payload[name] = files
        self._conffiles[name] = list(conffiles)

    def add_installed(
        self,
        name: str,
        version: str = "1.0",
        *,
        installed_size_kb: int = 100,
        auto: bool = False,
        in_os_install: bool = False,
        section: str = "misc",
        priority: str = "optional",
        essential: bool = False,
        depends: str = "",
        description: str = "A fixture package",
        launcher: str | None = None,
        launcher_id: str | None = None,
        installed_at: datetime | None = None,
        repos: tuple[Repo, ...] = (),
    ) -> None:
        """Add a package to the dpkg status file.

        auto: pulled in as a dependency (listed in apt's extended_states).
        in_os_install: present in the installer's initial package status.
        launcher: the text of the package's .desktop file, installed under
        /usr/share/applications (see desktop_entry()), as <launcher_id>.desktop
        (the package name by default).
        installed_at: when dpkg last installed it (the mtime of its .list file).
        repos: the repositories offering exactly this version; none means a
        local .deb or a repository that has since been removed.
        """
        self._installed.append(
            _Package(name, version, installed_size_kb, section, priority,
                     essential, depends, description, repos)
        )
        if auto:
            self._auto.add(name)
        if in_os_install:
            self._initial.add(name)
        if installed_at is not None:
            self._installed_at[name] = installed_at
        if launcher is not None:
            app = f"/usr/share/applications/{launcher_id or name}.desktop"
            self._files[name] = ["/usr", "/usr/share", app]
            self._desktop[app] = launcher

    def add_removed_with_config(self, name: str, version: str = "1.0", *, priority: str = "optional",
                                essential: bool = False) -> None:
        """Add a package dpkg lists as removed but not purged (the "rc" state)."""
        self._rc.append(_Package(name, version, 0, "misc", priority, essential, "",
                                 "A fixture package", config_files_only=True))

    def add_cached_deb(self, filename: str, size: int) -> None:
        """Leave a downloaded package file of this size in the apt package cache."""
        self._cache[filename] = size

    def add_available(self, name: str, version: str, *, depends: str = "", repos: tuple[Repo, ...] = ()) -> None:
        """Add a package to the repository's Packages list (not installed). Give `repos` to say which
        configured repositories offer it, as for add_installed."""
        self._available.append(
            _Package(name, version, 100, "misc", "optional", False, depends,
                     "A fixture package", repos)
        )

    def build(self) -> Path:
        root = self.path
        for d in ("etc/apt", "var/lib/dpkg/info", "var/lib/apt/lists",
                  "var/log/installer", "usr/share/applications"):
            (root / d).mkdir(parents=True, exist_ok=True)
        (root / "etc/apt/apt.conf").write_text(
            f'APT::Architecture "{ARCH}";\nAPT::Architectures {{ "{ARCH}"; }};\n'
        )
        repos = sorted({r for p in (*self._installed, *self._available) for r in p.repos},
                       key=lambda r: (r.site, r.suite, r.component))
        (root / "etc/apt/sources.list").write_text(
            f"deb [trusted=yes] http://fixture.test/ubuntu {_SUITE} main\n"
            + "".join(_sources_line(r) for r in repos)
        )
        for repo in repos:
            self._write_repo_lists(root / "var/lib/apt/lists", repo, repos)
        (root / "var/lib/dpkg/status").write_text(
            "".join(_stanza(p, installed=True) for p in (*self._installed, *self._rc))
        )
        (root / "var/lib/apt/lists" / _LISTS_FILE).write_text(
            "".join(_stanza(p, installed=False) for p in self._available if not p.repos)
        )
        (root / "var/lib/apt/extended_states").write_text(
            "".join(f"Package: {n}\nArchitecture: {ARCH}\nAuto-Installed: 1\n\n"
                    for n in sorted(self._auto))
        )
        initial = "".join(
            _stanza(p, installed=True) for p in self._installed if p.name in self._initial
        )
        with gzip.open(root / "var/log/installer/initial-status.gz", "wt") as f:
            f.write(initial)
        for p in self._installed:
            listing = root / f"var/lib/dpkg/info/{p.name}.list"
            listing.write_text("\n".join(self._files.get(p.name, [])) + "\n")
            if p.name in self._installed_at:
                ts = self._installed_at[p.name].timestamp()
                os.utime(listing, (ts, ts))
        info = root / "var/lib/dpkg/info"
        for name, files in self._payload.items():
            for path, content in files.items():
                target = root / path.lstrip("/")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            (info / f"{name}.md5sums").write_text("".join(
                f"{hashlib.md5(c).hexdigest()}  {p.lstrip('/')}\n" for p, c in files.items()))
            if self._conffiles[name]:
                (info / f"{name}.conffiles").write_text("\n".join(self._conffiles[name]) + "\n")
        archives = root / "var/cache/apt/archives"
        archives.mkdir(parents=True, exist_ok=True)
        for filename, size in self._cache.items():
            (archives / filename).write_bytes(b"x" * size)
        for app, text in self._desktop.items():
            (root / app.lstrip("/")).write_text(text)
        for file, (text, mode) in self._contents.items():
            target = root / file.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
            target.chmod(mode)
        return root


    def _write_repo_lists(self, lists: Path, repo: Repo, repos: list[Repo]) -> None:
        prefix = f"{repo.site}_ubuntu_dists_{repo.suite}"
        siblings = [r for r in repos if (r.site, r.suite) == (repo.site, repo.suite)]
        if repo is siblings[0]:
            (lists / f"{prefix}_InRelease").write_text(
                f"Origin: {repo.origin}\nLabel: {repo.origin}\nSuite: {repo.suite}\n"
                f"Codename: {repo.suite}\nArchitectures: {ARCH}\n"
                f"Components: {' '.join(r.component for r in siblings)}\n"
            )
        packages = [p for p in (*self._installed, *self._available) if repo in p.repos]
        (lists / f"{prefix}_{repo.component}_binary-{ARCH}_Packages").write_text(
            "".join(_stanza(p, installed=False) for p in packages)
        )


def _sources_line(repo: Repo) -> str:
    trust = "yes" if repo.signed else "no"
    return f"deb [trusted={trust}] http://{repo.site}/ubuntu {repo.suite} {repo.component}\n"


def desktop_entry(
    *, no_display: bool = False, icon: str | None = None, wm_class: str | None = None
) -> str:
    return (
        "[Desktop Entry]\nType=Application\nName=Fixture App\nExec=fixture\n"
        + ("NoDisplay=true\n" if no_display else "")
        + (f"Icon={icon}\n" if icon else "")
        + (f"StartupWMClass={wm_class}\n" if wm_class else "")
    )


def _stanza(p: _Package, *, installed: bool) -> str:
    lines = [f"Package: {p.name}"]
    if installed:
        lines.append("Status: deinstall ok config-files" if p.config_files_only
                     else "Status: install ok installed")
    lines += [f"Priority: {p.priority}", f"Section: {p.section}"]
    if p.essential:
        lines.append("Essential: yes")
    lines += [
        f"Installed-Size: {p.installed_size_kb}",
        "Maintainer: Fixture <fixture@example.test>",
        f"Architecture: {ARCH}",
        f"Version: {p.version}",
    ]
    if p.depends:
        lines.append(f"Depends: {p.depends}")
    if not installed:
        lines += [f"Filename: pool/main/{p.name}_{p.version}_{ARCH}.deb",
                  "Size: 1000", "SHA256: " + "0" * 64]
    lines.append(f"Description: {p.description}")
    return "\n".join(lines) + "\n\n"
