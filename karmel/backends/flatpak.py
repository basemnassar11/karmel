"""Flatpak Source backend, reading the system and user installations through libflatpak."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace

from gi.repository import GLib

from karmel.backends.base import CancelledFn, ProgressFn, ScanCancelled, SourceBackend
from karmel.core.model import (
    FlatpakFacts, FlatpakKind, InstalledItem, RemovalMode,
    Simulation, Source,
)
from karmel.backends.flatpak_metadata import (
    _deployment_details, _override_files, _own_appstream, _read_catalog, _read_metadata,
)
from karmel.core.reinstall import Offer
from karmel.i18n import _



class FlatpakFailed(Exception):
    """libflatpak could not finish an uninstall; `removed` are the refs that did go."""

    def __init__(self, message: str, removed: list[str]):
        super().__init__(message)
        self.removed = removed


class PreviewChanged(Exception):
    """libflatpak planned to remove something the Preview did not show; nothing was removed."""


def load_installations(system: bool = True, user: bool = True) -> list:
    """The existing system and/or user installations; [] without libflatpak.

    ponytail: needs gir1.2-flatpak-1.0. Without it (or with no installation
    directory on disk) the Source is simply unavailable. The root helper asks for
    `system` only: it never looks at (or creates) a user installation as root.
    """
    try:
        import gi

        gi.require_version("Flatpak", "1.0")
        from gi.repository import Flatpak
    except (ImportError, ValueError):
        return []
    found = []
    try:
        if system:
            found += Flatpak.get_system_installations()
        if user:
            found.append(Flatpak.Installation.new_user())
    except GLib.Error:
        pass
    return [i for i in found if os.path.isdir(i.get_path().get_path() or "")]


class FlatpakBackend(SourceBackend):
    source = Source.FLATPAK

    def __init__(self, installations: Callable[[], list] = load_installations,
                 transactions: Callable[[object], object] | None = None, read_catalogs: bool = True):
        # Tests pass fakes shaped like Flatpak.Installation and Flatpak.Transaction.
        self._installations = installations
        self._transactions = transactions or _new_transaction
        # The helper needs no Flathub verified flags (they feed Trust only), so it skips the catalogs.
        self._read_catalogs = read_catalogs

    def is_available(self) -> bool:
        return bool(self._installations())

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        work = [(inst, ref) for inst in self._installations()
                for ref in inst.list_installed_refs()]
        catalogs = self._catalogs()
        used: dict[int, set[str]] = {}  # per installation object, read once
        items = []
        for done, (inst, ref) in enumerate(work):
            if cancelled and cancelled():
                raise ScanCancelled
            if id(inst) not in used:
                used[id(inst)] = _used_by_apps(inst)
            items.append(self._item(inst, ref, catalogs, used[id(inst)]))
            if progress:
                progress(done + 1, len(work))
        return items

    def _item(self, inst, ref, catalogs, used: set[str] = frozenset()) -> InstalledItem:
        """`used`: the refs some installed app uses (a scan passes them, so a runtime or extension that
        came as an app's dependency is not reported as Explicitly Installed)."""
        perms, is_extension = _read_metadata(ref, _override_files(inst, ref))
        kind = (FlatpakKind.APP if ref.get_kind().value_nick == "app"
                else FlatpakKind.EXTENSION if is_extension else FlatpakKind.RUNTIME)
        origin = ref.get_origin()
        try:
            remote = inst.get_remote_by_name(origin)
            gpg_verify, url = remote.get_gpg_verify(), remote.get_url()
        except GLib.Error:  # the remote was removed after install
            gpg_verify, url = None, None
        key = (inst.get_path().get_path(), origin, ref.get_arch())
        if catalogs is not None and key not in catalogs:
            catalogs[key] = _read_catalog(*key)
        appstream = _own_appstream(ref, None if catalogs is None else catalogs[key])
        installed_date, icon = _deployment_details(ref)
        show_appstream = kind is FlatpakKind.APP  # runtimes and extensions keep their app IDs
        facts = FlatpakFacts(
            ref=ref.format_ref(),
            kind=kind,
            per_user=inst.get_is_user(),
            origin=origin,
            origin_url=url,
            remote_gpg_verify=gpg_verify,
            permissions=perms,
            end_of_life=ref.get_eol() or ref.get_eol_rebase(),
            flathub_verified=appstream.verified,
            runtime_end_of_life=_runtime_eol(inst, ref),
            from_bundle=gpg_verify is not None and not url,
            commit=ref.get_commit() or "",
        )
        return InstalledItem(
            name=ref.get_name(),
            version=ref.get_appdata_version() or ref.get_branch(),
            source=Source.FLATPAK,
            installed_size=ref.get_installed_size(),
            # libflatpak does not say how a runtime got here: one an app uses came with it.
            explicitly_installed=kind is FlatpakKind.APP or ref.format_ref() not in used,
            description=appstream.summary if show_appstream else "",
            display_name=appstream.name if show_appstream else "",
            installed_date=installed_date,
            icon=icon,
            flatpak=facts,
        )

    def simulate(self, item, mode: RemovalMode, keep=frozenset(), progress=None, cancelled=None):
        """Flatpak removal is a plain uninstall: the mode and `keep` change nothing here."""
        inst, ref = self._find(item)
        catalogs = self._catalogs()
        users = [self._item(inst, r, catalogs) for r in _apps_using(inst, ref)]
        return Simulation(
            space_freed=item.installed_size,
            used_by=tuple(sorted({i.name for i in users})),
            unused_refs=self._unused_refs(inst, ref, catalogs))

    def _unused_refs(self, inst, removed, catalogs) -> tuple[InstalledItem, ...]:
        """Unused refs in the removed ref's own installation, as if it were already gone."""
        options = GLib.Variant("a{sv}", {"exclude-refs": GLib.Variant("as", [removed.format_ref()])})
        return tuple(self._item(inst, r, catalogs)
                     for r in inst.list_unused_refs_with_options(None, None, options))

    def unused_refs_for(self, refs: list[str] | tuple[str, ...], *, per_user: bool) -> tuple[InstalledItem, ...]:
        """Unused refs in the installation of `per_user`, excluding all `refs` together."""
        if not refs:
            return ()
        catalogs = self._catalogs()
        options = GLib.Variant("a{sv}", {"exclude-refs": GLib.Variant("as", list(refs))})
        found: list[InstalledItem] = []
        for inst in self._installations():
            if inst.get_is_user() == per_user:
                for r in inst.list_unused_refs_with_options(None, None, options):
                    found.append(self._item(inst, r, catalogs))
        return tuple(found)

    def unused_items(self) -> tuple[InstalledItem, ...]:
        """Every unused runtime and extension in every installation this backend sees (standalone
        cleanup); each item's flatpak facts say which installation it is in."""
        catalogs = self._catalogs()
        return tuple(self._item(inst, r, catalogs)
                     for inst in self._installations() for r in inst.list_unused_refs())

    def _catalogs(self) -> dict | None:
        return {} if self._read_catalogs else None

    def _find(self, item: InstalledItem):
        """The installation and ref behind a Flatpak item."""
        return self._locate(item.flatpak.ref, item.flatpak.per_user)

    def _locate(self, wanted: str, per_user: bool):
        # ponytail: the first installation of that kind that has the ref (system installations
        # beyond the default one are not told apart).
        for inst in self._installations():
            if inst.get_is_user() == per_user:
                for ref in inst.list_installed_refs():
                    if ref.format_ref() == wanted:
                        return inst, ref
        raise LookupError(f"{wanted} is not installed")

    def item_for(self, ref: str, per_user: bool) -> InstalledItem:
        """The Installed Item for a ref string, as a fresh read of the installation; LookupError if gone."""
        inst, found = self._locate(ref, per_user)
        return self._item(inst, found, self._catalogs())

    def still_installed(self, refs: list[str], per_user: bool) -> set[str]:
        """Which of these refs a fresh read finds installed in that kind of installation."""
        have = {r.format_ref() for inst in self._installations() if inst.get_is_user() == per_user
                for r in inst.list_installed_refs()}
        return have & set(refs)

    def unused_now(self, per_user: bool) -> set[str]:
        """The refs libflatpak finds unused right now, in that kind of installation."""
        return {r.format_ref() for inst in self._installations() if inst.get_is_user() == per_user
                for r in inst.list_unused_refs()}

    def execute(self, item: InstalledItem) -> list[str]:
        """Uninstall the item's own ref. Its unused runtimes are a separate Cleanup Step (uninstall)."""
        return self.uninstall([item.flatpak.ref], item.flatpak.per_user)

    def offer(self, item: str, details=None) -> Offer:
        """What the remote the ref came from offers for it now: the commit libflatpak would install.
        `details` says which remote and which installation (per-user or system) it was in."""
        details = details or {}
        per_user, origin = bool(details.get("per_user")), str(details.get("origin", ""))
        if self.still_installed([item], per_user):
            return Offer(installed=True)
        offer = Offer(where=origin)
        for inst in self._installations():
            if inst.get_is_user() != per_user:
                continue
            try:
                inst.get_remote_by_name(origin)
            except GLib.Error:
                return replace(offer, problem=_("The remote {origin} is no longer set up.").format(origin=origin))
            try:  # ponytail: lists the remote's whole catalogue; fetch just the one ref if that gets slow
                refs = inst.list_remote_refs_sync(origin)
            except GLib.Error as error:
                return replace(offer, problem=_("Karmel could not read what {origin} offers: {why}").format(
                    origin=origin, why=error.message))
            found = next((r for r in refs if r.format_ref() == item), None)
            if found is not None:
                return replace(offer, offered=True, build=found.get_commit())
        return offer

    def install(self, ref: str, origin: str, per_user: bool) -> list[str]:
        """Install the ref from that remote into the first installation of that kind, in one
        transaction that is asked (`ready`) before it changes anything. It may bring the runtimes the
        app needs; anything else (another app, an uninstall) aborts it with PreviewChanged."""
        inst = next((i for i in self._installations() if i.get_is_user() == per_user), None)
        if inst is None:
            raise LookupError("There is no such Flatpak installation.")
        return self._run(inst, lambda t: t.add_install(origin, ref, None),
                         lambda kind, r: kind in ("install", "update") and (r == ref or r.startswith("runtime/")))

    def uninstall(self, refs: list[str], per_user: bool) -> list[str]:
        """Uninstall exactly these refs, in the installation of that kind that has the first, in
        one libflatpak transaction. Returns the refs libflatpak reports removed.

        The transaction is asked what it is about to remove before it removes anything; if that
        is anything else (it would have to be more: dependencies, say), nothing is removed and
        PreviewChanged is raised. FlatpakFailed when libflatpak stops with an error.
        """
        inst, _first = self._locate(refs[0], per_user)
        return self._run(inst, lambda t: [t.add_uninstall(r) for r in refs],
                         lambda kind, r: kind == "uninstall" and r in refs)

    def _run(self, inst, queue, allowed) -> list[str]:
        """Run one transaction: `queue(transaction)` adds its operations; `allowed(kind, ref)` says
        which operations libflatpak may plan. Returns the refs it finished."""
        transaction = self._transactions(inst)
        transaction.set_no_interaction(True)
        removed: list[str] = []
        errors: list[str] = []
        unexpected: list[str] = []

        def ready(_t) -> bool:
            planned = [(op.get_operation_type().value_nick, op.get_ref()) for op in transaction.get_operations()]
            unexpected.extend(r for kind, r in planned if not allowed(kind, r))
            return not unexpected

        def failed(_t, op, error, _details) -> bool:
            errors.append(error.message)
            return False  # stop at the first failure

        transaction.connect("ready", ready)
        transaction.connect("operation-error", failed)
        transaction.connect("operation-done", lambda _t, op, _commit, _result: removed.append(op.get_ref()))
        queue(transaction)
        try:
            transaction.run()
        except GLib.Error as error:
            if unexpected:
                raise PreviewChanged(", ".join(unexpected)) from None
            raise FlatpakFailed(errors[0] if errors else error.message, removed) from None
        return removed


def _needs(ref) -> set[str]:
    """Refs a ref's metadata names: an app's runtime and sdk, or what an extension extends."""
    keyfile = GLib.KeyFile()
    try:
        keyfile.load_from_bytes(ref.load_metadata(), GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return set()
    found = set()
    for group, key, prefix in (("Application", "runtime", "runtime/"),
                               ("Application", "sdk", "runtime/"), ("ExtensionOf", "ref", "")):
        try:
            found.add(prefix + keyfile.get_string(group, key))
        except GLib.Error:
            pass
    return found


def _related(inst, ref, cache: dict) -> set[str]:
    """Installed refs libflatpak relates to `ref` (its extensions, read from deployed metadata)."""
    key = ref.format_ref()
    if key not in cache:
        try:
            cache[key] = {r.format_ref() for r in
                          inst.list_installed_related_refs_sync(ref.get_origin(), key)}
        except GLib.Error:  # the remote was removed after install
            cache[key] = set()
    return cache[key]


def _uses(inst, app, installed: dict, cache: dict) -> set[str]:
    """Every installed ref an app uses: its runtime and sdk, and every extension libflatpak
    relates to any of them or to the app, followed as far as it goes."""
    used: set[str] = set()
    todo = [app]
    while todo:
        ref = todo.pop()
        if ref.format_ref() in used:
            continue
        used.add(ref.format_ref())
        names = _related(inst, ref, cache) | (_needs(ref) if ref is app else set())
        todo += [installed[n] for n in names if n in installed]
    return used


def _apps_using(inst, ref) -> list:
    """Installed apps in the same installation that run on this runtime or extension.

    Uses libflatpak's own related-ref lookup, so an extension counts even when the runtime
    it says it extends is not installed (GL extensions of a GNOME app). An extension also
    counts as used by whatever uses the ref it extends, in case the lookup could not run.
    """
    if ref.get_kind().value_nick == "app":
        return []
    installed = {r.format_ref(): r for r in inst.list_installed_refs()}
    wanted = {ref.format_ref()} | _needs(ref)
    cache: dict = {}
    return [r for r in installed.values()
            if r.get_kind().value_nick == "app" and wanted & _uses(inst, r, installed, cache)]


def _new_transaction(inst):
    import gi

    gi.require_version("Flatpak", "1.0")
    from gi.repository import Flatpak

    return Flatpak.Transaction.new_for_installation(inst)


def _used_by_apps(inst) -> set[str]:
    """Every installed runtime and extension some installed app uses, in one installation."""
    installed = {r.format_ref(): r for r in inst.list_installed_refs()}
    cache: dict = {}
    used: set[str] = set()
    for ref in installed.values():
        if ref.get_kind().value_nick == "app":
            used |= _uses(inst, ref, installed, cache) - {ref.format_ref()}
    return used


def _runtime_eol(inst, ref) -> str | None:
    """For an app: the end-of-life note of the installed runtime it runs on, if it has one."""
    if ref.get_kind().value_nick != "app":
        return None
    wanted = _needs(ref)
    for other in inst.list_installed_refs():
        if other.get_kind().value_nick != "app" and other.format_ref() in wanted:
            if reason := other.get_eol() or other.get_eol_rebase():
                return reason
    return None
