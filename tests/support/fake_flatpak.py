"""Fakes shaped like the libflatpak GObject objects the Flatpak backend reads."""

from __future__ import annotations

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
                 size=1000, eol=None, eol_rebase=None, version="1.2", metadata=None):
        self._kind, self._name, self._branch, self._origin = kind, name, branch, origin
        self._size, self._eol, self._rebase, self._version = size, eol, eol_rebase, version
        self._metadata = APP_METADATA if metadata is None else metadata

    def get_kind(self): return SimpleNamespace(value_nick=self._kind)
    def get_name(self): return self._name
    def get_arch(self): return "x86_64"
    def get_branch(self): return self._branch
    def get_origin(self): return self._origin
    def get_installed_size(self): return self._size
    def get_eol(self): return self._eol
    def get_eol_rebase(self): return self._rebase
    def get_appdata_version(self): return self._version
    def load_metadata(self): return GLib.Bytes.new(self._metadata.encode())
    def format_ref(self): return f"{self._kind}/{self._name}/x86_64/{self._branch}"


class FakeRemote:
    def __init__(self, gpg_verify=True, url="https://dl.flathub.org/repo/"):
        self._gpg, self._url = gpg_verify, url

    def get_gpg_verify(self): return self._gpg
    def get_url(self): return self._url


class FakeInstallation:
    def __init__(self, refs=(), remotes=None, per_user=False, path=None):
        self._refs, self._remotes, self._user, self._path = list(refs), remotes or {}, per_user, path

    def get_is_user(self): return self._user
    def list_installed_refs(self): return list(self._refs)

    def get_remote_by_name(self, name):
        if name not in self._remotes:
            raise GLib.Error(f"Remote '{name}' not found")
        return self._remotes[name]

    def get_path(self):
        return SimpleNamespace(get_path=lambda: str(self._path) if self._path else None)
