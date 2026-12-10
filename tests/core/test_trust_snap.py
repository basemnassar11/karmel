"""Snap trust rules, table-driven: SnapFacts in, rating and Evidence out."""

import pytest

from karmel.backends.snap import SnapBackend
from karmel.core.model import InstalledItem, SnapFacts, Source
from karmel.core.trust import TrustLevel, rate

T, L, U = TrustLevel.TRUSTED, TrustLevel.LIKELY_SAFE, TrustLevel.UNVERIFIED


def snap(*, validation="verified", confinement="strict", channel="latest/stable",
         devmode=False, signed=True, interfaces=()) -> InstalledItem:
    facts = SnapFacts("app", "core22", confinement, devmode, validation, signed, tuple(interfaces))
    return InstalledItem("hello", "1.0", Source.SNAP, 1024, True, channel=channel, snap=facts)


# (case, kwargs for snap(), expected rating, one phrase per Evidence line)
CASES = [
    ("verified, strict, stable", {}, T, ["verified or starred"]),
    ("starred, strict, stable", dict(validation="starred"), T, ["verified or starred"]),
    ("stable on a named track", dict(channel="22/stable"), T, ["verified or starred"]),
    ("unproven publisher", dict(validation="unproven"), L, ["not verified"]),
    ("classic confinement", dict(confinement="classic"), L, ["classic"]),
    ("candidate channel", dict(channel="latest/candidate"), L, ["candidate, beta or edge"]),
    ("beta channel", dict(channel="latest/beta"), L, ["candidate, beta or edge"]),
    ("edge channel", dict(channel="1.2/edge"), L, ["candidate, beta or edge"]),
    ("edge on a branch", dict(channel="latest/edge/fix-1"), L, ["candidate, beta or edge"]),
    ("system-files connected", dict(interfaces=["system-files"]), L, ["verified or starred", "system-files"]),
    ("harmless interface connected", dict(interfaces=["network", "x11"]), T,
     ["verified or starred"]),
    ("devmode installed", dict(devmode=True), U, ["verified or starred", "devmode"]),
    ("devmode confinement", dict(confinement="devmode"), U, ["devmode"]),
    ("installed locally, no store signature",
     dict(signed=False, validation="", channel=""), U, ["without a store signature"]),
    # Combinations: the lowest level wins and every rule that applied shows.
    ("unproven and classic", dict(validation="unproven", confinement="classic"),
     L, ["not verified", "classic"]),
    ("classic and edge", dict(confinement="classic", channel="latest/edge"),
     L, ["classic", "candidate, beta or edge"]),
    ("two powerful interfaces", dict(interfaces=["docker-support", "system-files"]),
     L, ["verified or starred", "docker-support", "system-files"]),
    ("classic and a powerful interface",
     dict(confinement="classic", interfaces=["snapd-control"]), L, ["classic", "snapd-control"]),
    ("devmode and classic", dict(devmode=True, confinement="classic"),
     U, ["classic", "devmode"]),
    ("devmode and unproven", dict(devmode=True, validation="unproven"),
     U, ["not verified", "devmode"]),
    ("local and classic", dict(signed=False, validation="", confinement="classic", channel=""),
     U, ["classic", "without a store signature"]),
]


@pytest.mark.parametrize("kwargs, level, phrases", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_snap_trust_rules(kwargs, level, phrases):
    rating = rate(snap(**kwargs))

    assert rating.level is level
    assert len(rating.evidence) == len(phrases)
    for line, phrase in zip(rating.evidence, phrases):
        assert phrase in line.text


def test_only_the_connected_interface_is_named_in_the_evidence():
    rating = rate(snap(interfaces=["docker-support", "network"]))

    text = " ".join(e.text for e in rating.evidence)
    assert "docker-support" in text
    assert "network" not in text


def test_rates_snaps_read_from_a_fake_snapd(snapd):
    snapd.add_snap("good")
    snapd.add_snap("beta-app", channel="latest/beta")
    snapd.add_snap("sideloaded", signed=False, channel="")
    snapd.add_snap("greedy")
    snapd.connect("greedy", "system-files")
    snapd.start()

    items = {i.name: i for i in SnapBackend(snapd.socket).list_items()}

    assert rate(items["good"]).level is T
    assert rate(items["beta-app"]).level is L
    assert rate(items["sideloaded"]).level is U
    assert rate(items["greedy"]).level is L
