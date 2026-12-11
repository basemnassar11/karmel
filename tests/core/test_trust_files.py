"""Trust rules for AppImage and Manual Install files, table-driven."""

import pytest

from karmel.core.model import FileFacts, InstalledItem, Source
from karmel.core.trust import TrustLevel, rate

U, R = TrustLevel.UNVERIFIED, TrustLevel.RISKY


def found(source=Source.APPIMAGE, **facts) -> InstalledItem:
    facts = {"path": "/home/ann/Apps/x.AppImage", "owner": "ann"} | facts
    return InstalledItem("x", "", source, 1, True, file_facts=FileFacts(**facts))


# (case, item, expected rating, one phrase per Evidence line)
CASES = [
    ("appimage", found(), U, ["at /home/ann/Apps/x.AppImage and owned by ann"]),
    ("manual install", found(Source.MANUAL, path="/opt/acme", owner="root"),
     U, ["at /opt/acme and owned by root"]),
    ("world-writable", found(world_writable=True), R, ["owned by ann", "any user"]),
    ("setuid", found(Source.MANUAL, setuid=True), R, ["owned by ann", "setuid"]),
    ("setgid", found(setgid=True), R, ["owned by ann", "setgid"]),
    ("setuid and world-writable", found(setuid=True, world_writable=True),
     R, ["owned by ann", "any user", "setuid"]),
]


@pytest.mark.parametrize("item, level, phrases", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_file_trust_rules(item, level, phrases):
    rating = rate(item)

    assert rating.level is level
    assert len(rating.evidence) == len(phrases)
    for line, phrase in zip(rating.evidence, phrases):
        assert phrase in line.text
