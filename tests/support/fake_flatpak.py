"""Fakes shaped like the libflatpak GObject objects the Flatpak backend reads and changes."""

from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
from types import SimpleNamespace

from gi.repository import GLib

APP_METADATA = """[Application]
name=org.example.Notes
runtime=org.freedesktop.Platform/x86_64/24.08

[Context]
shared=network;ipc;
sockets=wayland;fallback-x11;
devices=all;
filesystems=host;xdg-download:ro;

[Session Bus Policy]
org.freedesktop.Flatpak=talk

[System Bus Policy]
org.freedesktop.login1=talk
"""
RUNTIME_METADATA = "[Runtime]\nname=org.freedesktop.Platform\n"
EXTENSION_METADATA = (
    "[Runtime]\nname=org.freedesktop.Platform.GL.default\n\n"
    "[ExtensionOf]\nref=runtime/org.freedesktop.Platform/x86_64/24.08\n"
)


class FakeRef:
    def __init__(self, kind="app", name="org.example.Notes", branch="stable", origin="flathub",
                 size=1000, eol=None, eol_rebase=None, version="1.2", metadata=None, commit="commit-1",
                 appdata=None, deploy_dir=None):
        self._kind, self._name, self._branch, self._origin, self._commit = kind, name, branch, origin, commit
        self._size, self._eol, self._rebase, self._version = size, eol, eol_rebase, version
        self._metadata = APP_METADATA if metadata is None else metadata
        self._appdata = appdata  # the app's own AppStream XML, as libflatpak's load_appdata gives it (gzipped)
        self._deploy_dir = deploy_dir

    def get_kind(self): return SimpleNamespace(value_nick=self._kind)
    def get_name(self): return self._name
    def get_arch(self): return "x86_64"
    def get_branch(self): return self._branch
    def get_origin(self): return self._origin
    def get_remote_name(self): return self._origin  # a ref listed by a remote
    def get_commit(self): return self._commit
    def get_installed_size(self): return self._size
    def get_eol(self): return self._eol
    def get_eol_rebase(self): return self._rebase
    def get_appdata_version(self): return self._version
    def load_metadata(self): return GLib.Bytes.new(self._metadata.encode())

    def load_appdata(self):
        if self._appdata is None:
            raise GLib.Error("No appdata for this ref")
        import gzip
        return GLib.Bytes.new(gzip.compress(self._appdata.encode()))

    def get_deploy_dir(self):
        return None if self._deploy_dir is None else str(self._deploy_dir)

    def format_ref(self): return f"{self._kind}/{self._name}/x86_64/{self._branch}"

    def spec(self) -> dict:
        """What FakeRef(**spec) needs to rebuild this ref (the helper tests' state file)."""
        return {"kind": self._kind, "name": self._name, "branch": self._branch,
                "origin": self._origin, "size": self._size, "metadata": self._metadata,
                "commit": self._commit, "appdata": self._appdata}


class FakeRemote:
    def __init__(self, gpg_verify=True, url="https://dl.flathub.org/repo/"):
        self._gpg, self._url = gpg_verify, url

    def get_gpg_verify(self): return self._gpg
    def get_url(self): return self._url


class FakeInstallation:
    def __init__(self, refs=(), remotes=None, per_user=False, path=None, remote_refs=None):
        self._refs, self._remotes, self._user, self._path = list(refs), remotes or {}, per_user, path
        self.remote_refs = remote_refs or {}  # remote name -> the FakeRefs it offers

    def get_is_user(self): return self._user
    def list_installed_refs(self): return list(self._refs)

    def get_remote_by_name(self, name):
        if name not in self._remotes:
            raise GLib.Error(f"Remote '{name}' not found")
        return self._remotes[name]

    def list_remote_refs_sync(self, remote_name, cancellable=None):
        if remote_name not in self.remote_refs:
            raise GLib.Error(f"Could not reach {remote_name}")
        return list(self.remote_refs[remote_name])

    def list_unused_refs_with_options(self, arch, metadata_injection, options, cancellable=None):
        """Runtimes and extensions no remaining app (or used ref) needs, like libflatpak's check.

        options may carry "exclude-refs": act as if those refs were not installed.
        """
        excluded = set()
        if options is not None and (v := options.lookup_value("exclude-refs", None)):
            excluded = set(v.unpack())
        left = [r for r in self._refs if r.format_ref() not in excluded]
        used = set()
        for r in left:
            if r.get_kind().value_nick == "app":
                used |= _needs(r) | {r.format_ref()}
        while grown := _related(left, used) - used:  # extensions of used refs are used
            used |= grown
        return [r for r in left if r.get_kind().value_nick != "app" and r.format_ref() not in used]

    def list_unused_refs(self, arch=None, cancellable=None):
        return self.list_unused_refs_with_options(arch, None, None, cancellable)

    def list_installed_related_refs_sync(self, remote_name, ref, cancellable=None):
        """Installed refs related to `ref`, as libflatpak finds them from the deployed metadata."""
        found = _related(self._refs, {ref})
        return [r for r in self._refs if r.format_ref() in found]

    def get_path(self):
        return SimpleNamespace(get_path=lambda: str(self._path) if self._path else None)


class FakeTransaction:
    """Shaped like Flatpak.Transaction for uninstalls. `ready` is asked before anything
    changes; then the refs go, in the order they were added.

    Set `fail_on` to a ref to make removing it fail, as libflatpak would.
    """

    def __init__(self, installation, on_run=None, fail_on=None):
        self._inst, self._handlers, self._on_run = installation, {}, on_run
        self._refs, self.fail_on = [], fail_on
        self._installs = []  # (remote, ref) asked for with add_install
        self.operations = []

    def set_no_interaction(self, value): pass
    def connect(self, signal, handler): self._handlers[signal] = handler
    def get_operations(self): return self.operations
    def add_uninstall(self, ref): self._refs.append(ref)

    def add_install(self, remote, ref, subpaths=None):
        if remote not in self._inst._remotes:
            raise GLib.Error(f"Remote '{remote}' not found")
        self._installs.append((remote, ref))

    def _install_ops(self):
        """(remote, FakeRef) to install: each asked ref, then the runtimes it needs that are not here yet,
        as libflatpak's resolver adds them."""
        offered = {r.format_ref(): r for r in self._inst.remote_refs.get(self._installs[0][0], [])} if self._installs else {}
        have = {r.format_ref() for r in self._inst._refs}
        ops = []
        for remote, ref in self._installs:
            if ref not in offered:
                raise GLib.Error(f"{ref} not found in remote {remote}")
            ops += [(remote, offered[n]) for n in sorted(_needs(offered[ref]) & offered.keys() - have)]
            ops.append((remote, offered[ref]))
        return ops

    def run(self, cancellable=None):
        refs = list(self._refs)
        installs = self._install_ops()
        self.operations = [FakeOperation(r) for r in refs] + [FakeOperation(r.format_ref(), "install") for _, r in installs]
        if not self._handlers["ready"](self):
            raise GLib.Error("Transaction aborted")
        for remote, new in installs:
            ref = new.format_ref()
            if ref == self.fail_on:
                error = GLib.Error(f"Could not install {ref}")
                self._handlers["operation-error"](self, FakeOperation(ref, "install"), error, 0)
                raise error
            self._inst._refs.append(new)
            self._handlers["operation-done"](self, FakeOperation(ref, "install"), "", 0)
            if self._on_run:
                self._on_run(self._inst, ref, "installed")
        for ref in refs:
            if ref == self.fail_on:
                error = GLib.Error(f"Could not remove {ref}")
                self._handlers["operation-error"](self, FakeOperation(ref), error, 0)
                raise error
            self._inst._refs = [r for r in self._inst._refs if r.format_ref() != ref]
            self._handlers["operation-done"](self, FakeOperation(ref), "", 0)
            if self._on_run:
                self._on_run(self._inst, ref, "removed")


class FakeOperation:
    def __init__(self, ref, kind="uninstall"): self._ref, self._kind = ref, kind
    def get_ref(self): return self._ref
    def get_operation_type(self): return SimpleNamespace(value_nick=self._kind)


def _meta(ref) -> configparser.ConfigParser:
    meta = configparser.ConfigParser(interpolation=None)
    meta.read_string(ref._metadata)
    return meta


def _needs(ref) -> set[str]:
    """The refs a fake ref's metadata names: runtime and sdk (an app), or the ref it extends."""
    meta = _meta(ref)
    found = {f"runtime/{meta['Application'][k]}" for k in ("runtime", "sdk")
             if meta.has_option("Application", k)}
    if meta.has_option("ExtensionOf", "ref"):
        found.add(meta["ExtensionOf"]["ref"])
    return found


def _related(refs, wanted: set[str]) -> set[str]:
    """Installed refs related to any ref in `wanted`, as libflatpak finds them: the ones a
    wanted ref's "[Extension NAME]" groups name (NAME itself, or NAME.<anything> with
    subdirectories), and extensions that name a wanted ref as their parent. The first kind
    works with the parent's own parent not installed: that is how GL extensions reach a GNOME app.
    """
    found = set()
    for ref in refs:
        if ref.format_ref() in wanted:
            continue
        for owner in (r for r in refs if r.format_ref() in wanted):
            for group in _meta(owner).sections():
                name = group.removeprefix("Extension ") if group.startswith("Extension ") else None
                if name and (ref.get_name() == name or ref.get_name().startswith(name + ".")):
                    found.add(ref.format_ref())
        if _meta(ref).has_option("ExtensionOf", "ref") and _needs(ref) & wanted:
            found.add(ref.format_ref())
    return found


def state_providers(state_file):
    """(installations, transactions) for the helper subprocess in test mode.

    `state_file` is JSON: {"installations": [{"per_user": bool, "refs": [FakeRef.spec(), ...]}],
    "fail_on": ref?}. Transactions rewrite it, so the test sees what changed, and append to its
    "log" what each removal ran as (folder, FLATPAK_USER_DIR), which tells a root-side removal
    from one made by the child that dropped to the user.
    """
    path = Path(state_file)

    def installations():
        data = json.loads(path.read_text())
        found = []
        for index, spec in enumerate(data["installations"]):
            offered = {remote: [FakeRef(**r) for r in refs] for remote, refs in spec.get("remote_refs", {}).items()}
            inst = FakeInstallation([FakeRef(**r) for r in spec["refs"]],
                                    {name: FakeRemote() for name in spec.get("remotes", ["flathub"])},
                                    per_user=spec["per_user"], remote_refs=offered)
            inst.index = index
            found.append(inst)
        return found

    def transactions(inst):
        def record(inst, ref, change="removed"):
            data = json.loads(path.read_text())
            data["installations"][inst.index]["refs"] = [r.spec() for r in inst._refs]
            data.setdefault("log", []).append({
                "installation": "user" if inst.get_is_user() else "system", change: ref,
                "cwd": os.getcwd(), "flatpak_user_dir": os.environ.get("FLATPAK_USER_DIR")})
            path.write_text(json.dumps(data))

        return FakeTransaction(inst, record, json.loads(path.read_text()).get("fail_on"))

    return installations, transactions
