"""Flatpak trust rules, table-driven: FlatpakFacts in, rating and Evidence out."""

import pytest

from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import (
    FlatpakFacts, FlatpakKind, FlatpakPermissions, InstalledItem, Source,
)
from karmel.core.trust import TrustLevel, rate
from tests.support.fake_flatpak import FakeInstallation, FakeRef, FakeRemote

T, L, U = TrustLevel.TRUSTED, TrustLevel.LIKELY_SAFE, TrustLevel.UNVERIFIED
FLATHUB = "https://dl.flathub.org/repo/"
OTHER = "https://repo.example.org/repo/"


def flatpak(*, kind=FlatpakKind.APP, url=FLATHUB, gpg=True, verified=True, bundle=False,
            eol=None, runtime_eol=None, **perms) -> InstalledItem:
    facts = FlatpakFacts("app/org.example.Notes/x86_64/stable", kind, False, "flathub", url, gpg,
                         FlatpakPermissions(**perms), eol, verified, bundle, runtime_end_of_life=runtime_eol)
    return InstalledItem("org.example.Notes", "1.0", Source.FLATPAK, 1024, True, flatpak=facts)


# (case, kwargs for flatpak(), expected rating, one phrase per Evidence line)
CASES = [
    ("verified on Flathub", {}, T, ["Verified on Flathub"]),
    ("Flathub beta remote", dict(url="https://flathub.org/beta-repo/"), T, ["Verified on Flathub"]),
    ("unverified on Flathub", dict(verified=False), L, ["not verified"]),
    ("verified flag missing locally", dict(verified=None), L, ["verification status unknown offline"]),
    ("runtime on Flathub", dict(kind=FlatpakKind.RUNTIME, verified=None), L, ["no publisher verification"]),
    ("other remote with GPG", dict(url=OTHER, verified=None), L, ["another remote"]),
    ("remote without GPG", dict(url=OTHER, gpg=False, verified=None), U, ["without GPG"]),
    ("remote removed", dict(url=None, gpg=None, verified=None), U, ["no longer configured"]),
    ("Flathub remote without GPG", dict(gpg=False), U, ["Verified on Flathub", "without GPG"]),
    ("installed from a bundle", dict(url="", gpg=True, verified=None, bundle=True), U, ["bundle"]),
    # Sandbox escapes and end of life
    ("host filesystem", dict(filesystems=("host",)), L, ["Verified on Flathub", "host"]),
    ("host-os filesystem", dict(filesystems=("host-os:ro",)), L, ["Verified on Flathub", "host-os"]),
    ("home filesystem", dict(filesystems=("xdg-download", "home")), L, ["Verified on Flathub", "home"]),
    ("home subfolder is not home", dict(filesystems=("~/Notes", "xdg-download:ro")), T,
     ["Verified on Flathub"]),
    ("home access denied", dict(filesystems=("!home",)), T, ["Verified on Flathub"]),
    ("all devices", dict(devices=("all",)), L, ["Verified on Flathub", "all devices"]),
    ("dri only", dict(devices=("dri",)), T, ["Verified on Flathub"]),
    ("Flatpak portal", dict(session_bus=(("org.freedesktop.Flatpak", "talk"),)), L,
     ["Verified on Flathub", "Flatpak portal"]),
    ("portal only seen", dict(session_bus=(("org.freedesktop.Flatpak", "see"),)), T,
     ["Verified on Flathub"]),
    ("full session bus", dict(sockets=("session-bus",)), L, ["Verified on Flathub", "session bus"]),
    ("full system bus", dict(sockets=("system-bus",)), L, ["Verified on Flathub", "system bus"]),
    ("ordinary permissions", dict(sockets=("wayland", "x11"), shared=("network", "ipc"),
                                  system_bus=(("org.freedesktop.login1", "talk"),)), T,
     ["Verified on Flathub"]),
    ("runtime end of life", dict(runtime_eol="Support has ended"), L,
     ["Verified on Flathub", "runtime it runs on has reached end of life"]),
    ("end of life", dict(eol="Replaced by org.example.Notes2"), L,
     ["Verified on Flathub", "end of life"]),
    # Combinations: the lowest level wins and every rule that applied shows.
    ("host and all devices", dict(filesystems=("host",), devices=("all",)), L,
     ["Verified on Flathub", "host", "all devices"]),
    ("escape on unverified app", dict(verified=False, filesystems=("home",)), L,
     ["not verified", "home"]),
    ("escape and no GPG", dict(url=OTHER, gpg=False, verified=None, sockets=("system-bus",)), U,
     ["without GPG", "system bus"]),
    ("bundle with escape and eol", dict(url="", bundle=True, verified=None,
                                         filesystems=("host",), eol="old"), U,
     ["bundle", "host", "end of life"]),
]


@pytest.mark.parametrize("kwargs, level, phrases", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_flatpak_trust_rules(kwargs, level, phrases):
    rating = rate(flatpak(**kwargs))

    assert rating.level is level
    assert len(rating.evidence) == len(phrases)
    for line, phrase in zip(rating.evidence, phrases):
        assert phrase in line.text


def test_a_remote_with_no_url_marks_a_bundle_install():
    inst = FakeInstallation(
        [FakeRef(name="a.Plain"), FakeRef(name="a.Sideload", origin="a.Sideload-origin")],
        {"flathub": FakeRemote(), "a.Sideload-origin": FakeRemote(True, url="")})

    items = {i.name: i for i in FlatpakBackend(lambda: [inst]).list_items()}

    assert items["a.Sideload"].flatpak.from_bundle is True
    assert items["a.Plain"].flatpak.from_bundle is False
    assert rate(items["a.Sideload"]).level is U
