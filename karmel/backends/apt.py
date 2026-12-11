"""APT Source backend, reading dpkg state through python-apt."""

from __future__ import annotations

import gzip
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import apt
import apt_pkg

from karmel.backends.base import (
    CancelledFn, ProgressFn, ScanCancelled, SimulationCancelled, SourceBackend,
)
from karmel.backends.desktop_entry import is_visible_launcher, read_entry
from karmel.backends.privileges import shipped_by_package
from karmel.core.model import (
    AptRepo, CleanupEntry, InstalledItem, RemovalMode, Simulation, Source,
)
from karmel.core.reinstall import Offer
from karmel.i18n import _

# ponytail: a hand-picked list of the Ubuntu flavours' desktop metapackages.
DESKTOP_METAPACKAGES = frozenset({
    "ubuntu-desktop", "ubuntu-desktop-minimal", "kubuntu-desktop", "xubuntu-desktop",
    "lubuntu-desktop", "ubuntu-mate-desktop", "ubuntu-budgie-desktop",
    "ubuntu-cinnamon-desktop", "ubuntu-unity-desktop", "ubuntu-studio-desktop",
})


class AptBackend(SourceBackend):
    source = Source.APT

    def __init__(self, root: str | Path = "/"):
        # root is "/" on a real machine; tests pass a fixture APT root.
        self._root = Path(root)

    def is_available(self) -> bool:
        return (self._root / "var/lib/dpkg/status").is_file()

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        rootdir = None if str(self._root) == "/" else str(self._root)
        cache = apt.Cache(rootdir=rootdir, memonly=True)
        packages = [p for p in cache if p.is_installed]
        initial = self._initial_packages()
        items = []
        for done, pkg in enumerate(packages):
            if cancelled and cancelled():
                raise ScanCancelled
            items.append(self._item(pkg, initial))
            if progress:
                progress(done + 1, len(packages))
        return items

    def installed_items(self, names) -> dict[str, InstalledItem]:
        """The named packages that are installed right now, read fresh (the helper's own check)."""
        rootdir = None if str(self._root) == "/" else str(self._root)
        cache = apt.Cache(rootdir=rootdir, memonly=True)
        initial = self._initial_packages()
        return {
            n: self._item(cache[n], initial)
            for n in names if n in cache and cache[n].is_installed
        }

    def _item(self, pkg: apt.Package, initial: set[str]) -> InstalledItem:
        listing = self._listing(pkg)
        desktops = self._desktop_files(listing)
        launcher = next((d for d in desktops if is_visible_launcher(d)), None)
        return InstalledItem(
            name=pkg.name,  # arch suffix only for non-native architectures
            version=pkg.installed.version,
            source=Source.APT,
            installed_size=pkg.installed.installed_size,
            explicitly_installed=not pkg.is_auto_installed,
            has_visible_launcher=launcher is not None,
            in_os_install=pkg.name in initial,
            description=pkg.installed.summary,
            apt_essential=pkg.essential,
            apt_priority=pkg.installed.priority,
            icon=_desktop_icon(launcher) if launcher else "",
            launcher_ids=tuple(d.stem for d in desktops),
            wm_classes=tuple(
                w for d in desktops if (w := (read_entry(d) or {}).get("StartupWMClass"))),
            installed_date=_mtime(listing),
            privileges=shipped_by_package(self._root, _listed_files(listing)),
            apt_repos=self._repos(pkg),
        )

    @staticmethod
    def _repos(pkg: apt.Package) -> tuple[AptRepo, ...]:
        """The repositories offering the installed version. When none lists it any more but one offers the
        package at another version (a pending upgrade), that origin's provenance; with none at all
        (a local deb, a removed repository) there is no origin."""
        def of(versions) -> tuple[AptRepo, ...]:
            return tuple(dict.fromkeys(  # dpkg's own record ("now") is not a repository
                AptRepo(o.origin, o.archive, o.component, o.site, o.trusted)
                for v in versions for o in v.origins if o.archive != "now"))

        return of([pkg.installed]) or of(pkg.versions)

    def _initial_packages(self) -> set[str]:
        """Names the OS installer left installed (its initial package status).

        ponytail: a machine without this file (not set up by Ubuntu's installer)
        counts nothing as OS-installed, so every explicit deb shows as an Application.
        """
        path = self._root / "var/log/installer/initial-status.gz"
        if not path.is_file():
            return set()
        with gzip.open(path, "rt", errors="replace") as f:
            stanzas = apt_pkg.TagFile(f)
            return {
                s["Package"] for s in stanzas
                if s.get("Status", "").endswith(" installed")
            }

    def _listing(self, pkg: apt.Package) -> Path | None:
        """The package's dpkg file list, whose mtime is when dpkg last changed it."""
        arch = pkg.installed.architecture
        for list_name in (f"{pkg.shortname}:{arch}.list", f"{pkg.shortname}.list"):
            listing = self._root / "var/lib/dpkg/info" / list_name
            if listing.is_file():
                return listing
        return None

    def _desktop_files(self, listing: Path | None) -> list[Path]:
        """The .desktop files the package installed that exist on disk."""
        if listing is None:
            return []
        files = (
            self._root / line.lstrip("/")
            for line in listing.read_text(errors="replace").splitlines()
            if line.startswith("/usr/share/applications/") and line.endswith(".desktop")
        )
        return [f for f in files if f.is_file()]

    def simulate(
        self,
        item: InstalledItem,
        mode: RemovalMode,
        keep: frozenset[str] = frozenset(),
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> Simulation:
        """Run apt's own resolver in memory for one Installed Item."""
        return self.simulate_many((item,), mode, keep, progress, cancelled)

    def simulate_many(
        self,
        items: Sequence[InstalledItem],
        mode: RemovalMode,
        keep: frozenset[str] = frozenset(),
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> Simulation:
        """Run apt's own resolver in memory for one or more APT items: nothing on disk changes.

        ponytail: opens a fresh Cache per call (about half a second on a real
        system) so every re-plan starts clean; keep one open if that gets slow.
        An Essential package that needs one of the items is reported as a Dependent Item,
        which the core then refuses as a Protected Item.
        """
        if not items:
            return Simulation()
        steps = 4

        def step(n: int) -> None:
            if cancelled and cancelled():
                raise SimulationCancelled
            if progress:
                progress(n, steps)

        purge = mode is RemovalMode.REMOVE_COMPLETELY
        rootdir = None if str(self._root) == "/" else str(self._root)
        cache = apt.Cache(rootdir=rootdir, memonly=True)
        initial = self._initial_packages()
        step(1)
        unused_before = {p.name for p in cache if p.is_installed and p.is_auto_removable}
        leftover_config = [p for p in cache if p._pkg.current_state == apt_pkg.CURSTATE_CONFIG_FILES]
        step(2)

        names = [i.name for i in items]
        requested = set(names)
        candidates = self.removal_set(cache, names, purge, unused_before)
        orphan_names = {p.name for p in candidates[1]}
        cache.clear()
        step(3)
        # Keep an orphan the user unticked; a Desktop Metapackage also keeps what it pulled in that others use.
        wanted = set().union(*(self._dependency_names(cache, n) for n in names if n in DESKTOP_METAPACKAGES))
        kept = {n for n in keep if (n in orphan_names or n in wanted) and n not in requested}
        for name in kept:
            cache[name].mark_auto(False)
        dependents, orphans = self.removal_set(cache, names, purge, unused_before)
        freed = -cache.required_space
        step(4)

        def to_items(pkgs):
            return tuple(self._item(p, initial) for p in sorted(pkgs, key=lambda p: p.name))

        return Simulation(
            orphaned_dependencies=to_items(orphans),
            kept_dependencies=to_items(cache[n] for n in kept),
            dependent_items=to_items(dependents),
            space_freed=freed,
            # What autoremove still finds once this Removal is done: never its own packages.
            unused_packages=to_items(
                cache[n] for n in unused_before - requested - {p.name for p in dependents}),
            leftover_config=tuple(
                self._rc_item(p) for p in sorted(leftover_config, key=lambda p: p.name)),
            cached_files=self._cached_files(),
        )

    def cleanup_candidates(self) -> tuple[
            tuple[InstalledItem, ...], tuple[InstalledItem, ...], tuple[CleanupEntry, ...]]:
        """What the APT Cleanup Steps would take right now, read fresh (the helper's re-simulation):
        Unused Packages, packages in the rc state, and downloaded package files."""
        rootdir = None if str(self._root) == "/" else str(self._root)
        cache = apt.Cache(rootdir=rootdir, memonly=True)
        initial = self._initial_packages()
        unused = sorted((p for p in cache if p.is_installed and p.is_auto_removable), key=lambda p: p.name)
        rc = sorted((p for p in cache if p._pkg.current_state == apt_pkg.CURSTATE_CONFIG_FILES),
                    key=lambda p: p.name)
        return (tuple(self._item(p, initial) for p in unused),
                tuple(self._rc_item(p) for p in rc), self._cached_files())

    def _rc_item(self, pkg: apt.Package) -> InstalledItem:
        """A package dpkg removed but did not purge, sized by the configuration files it kept."""
        ver = pkg._pkg.version_list[0]
        conffiles = self._root / f"var/lib/dpkg/info/{pkg.name}.conffiles"
        paths = conffiles.read_text(errors="replace").splitlines() if conffiles.is_file() else []
        sizes = (self._root / p.split()[0].lstrip("/") for p in paths if p.strip())
        return InstalledItem(
            name=pkg.name, version=ver.ver_str, source=Source.APT,
            installed_size=sum(f.stat().st_size for f in sizes if f.is_file()),
            explicitly_installed=False, apt_essential=pkg._pkg.essential,
            apt_priority=ver.priority_str,
        )

    def _cached_files(self) -> tuple[CleanupEntry, ...]:
        archives = self._root / "var/cache/apt/archives"
        return tuple(CleanupEntry(f.name, f.stat().st_size) for f in sorted(archives.glob("*.deb")))

    @staticmethod
    def _dependency_names(cache, name: str) -> set[str]:
        """The installed packages the installed version of `name` depends on or recommends."""
        installed = cache[name].installed
        if installed is None:
            return set()
        return {base.name for dep in (*installed.dependencies, *installed.recommends) for base in dep
                if base.name in cache and cache[base.name].is_installed}

    def installed_dependencies(self, item: InstalledItem) -> frozenset[str]:
        """What a Desktop Metapackage pulled in: the installed packages it depends on or recommends."""
        rootdir = None if str(self._root) == "/" else str(self._root)
        return frozenset(self._dependency_names(apt.Cache(rootdir=rootdir, memonly=True), item.name))

    @staticmethod
    def removal_set(cache, names, purge, unused_before):
        """Mark names for removal; return (dependents dragged along, orphans)."""
        requested = {names} if isinstance(names, str) else set(names)
        try:
            with cache.actiongroup():
                for name in sorted(requested):
                    cache[name].mark_delete(auto_fix=True, purge=purge)
        except apt_pkg.Error:
            # The resolver refuses to remove an Essential package that needs one of them.
            # Walk the breakage ourselves so the Preview can name what is in the way.
            cache.clear()
            with cache.actiongroup():
                for name in sorted(requested):
                    cache[name].mark_delete(auto_fix=False, purge=purge)
                while broken := [p for p in cache if p.is_inst_broken and not p.marked_delete]:
                    for p in broken:
                        p.mark_delete(auto_fix=False, purge=purge)
        dependents = [p for p in cache.get_changes() if p.marked_delete and p.name not in requested]
        orphans = []
        while True:  # mark_delete does not cascade autoremove, so do it until nothing new
            fresh = [
                p for p in cache
                if p.is_installed and p.is_auto_removable and not p.marked_delete
                and p.name not in unused_before
            ]
            if not fresh:
                return dependents, orphans
            with cache.actiongroup():
                for p in fresh:
                    p.mark_delete(auto_fix=False, purge=purge)
            orphans += fresh

    def execute(self, item: InstalledItem):
        raise NotImplementedError("APT removal runs in the privileged helper (karmel/helper)")

    def offer(self, item: str, details=None) -> Offer:
        """What the configured repositories offer for a removed package: the version apt would
        install now, and the packages that come with it (the helper marks those automatic)."""
        rootdir = None if str(self._root) == "/" else str(self._root)
        cache = apt.Cache(rootdir=rootdir, memonly=True)
        if item not in cache:
            return Offer()
        pkg = cache[item]
        if pkg.is_installed:
            return Offer(installed=True)
        candidate = pkg.candidate
        if candidate is None or all(o.archive == "now" for o in candidate.origins):
            return Offer()  # nothing but dpkg's own record of it: no repository offers it
        offer = Offer(offered=True, version=candidate.version, build=candidate.version)
        try:
            installs, others = self.install_set(cache, item)
        except SystemError as error:  # apt_pkg.Error: the resolver cannot satisfy it
            return replace(offer, problem=_("It cannot be installed right now: {why}").format(why=error))
        if others:
            return replace(offer, problem=_(
                "Installing it would also change {names}, so Karmel will not do it.").format(
                names=", ".join(others)))
        return replace(offer, dependencies=tuple(installs))

    @staticmethod
    def install_set(cache, name):
        """Mark name for install as the user's own request, and return (the other packages apt
        would install, the packages it would change or remove otherwise). Marks stay in memory."""
        with cache.actiongroup():
            cache[name].mark_install(auto_fix=True, auto_inst=True, from_user=True)
        if cache.broken_count or not cache[name].marked_install:  # the resolver gave up and kept it out
            raise apt_pkg.Error("the dependencies cannot be satisfied")
        changes = [p for p in cache.get_changes() if p.name != name]
        return (sorted(p.name for p in changes if p.marked_install),
                sorted(p.name for p in changes if not p.marked_install))


def _listed_files(listing: Path | None) -> list[str]:
    return listing.read_text(errors="replace").splitlines() if listing else []


def _desktop_icon(desktop_file: Path) -> str:
    in_entry = False
    for line in desktop_file.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("["):
            in_entry = line == "[Desktop Entry]"
        elif in_entry and line.startswith("Icon="):
            return line[5:].strip()
    return ""


def _mtime(path: Path | None) -> datetime | None:
    if path is None:
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
