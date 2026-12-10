"""Shipping a setuid binary, a root service or an autostart entry shows as Evidence
for any Source and caps the rating at Likely safe, unless the Ubuntu archive ships it."""

import pytest

from karmel.core.model import (
    AptRepo, FileFacts, InstalledItem, ShippedPrivileges, SnapFacts, Source,
)
from karmel.core.trust import TrustLevel, rate

T, L, U = TrustLevel.TRUSTED, TrustLevel.LIKELY_SAFE, TrustLevel.UNVERIFIED

MAIN = AptRepo("Ubuntu", "noble", "main", "archive.ubuntu.com", True)
UNIVERSE = AptRepo("Ubuntu", "noble", "universe", "archive.ubuntu.com", True)
ESM = AptRepo("UbuntuESMApps", "noble-apps-security", "main", "esm.ubuntu.com", True)
VENDOR = AptRepo("Vendor", "stable", "main", "repo.vendor.example", True)

SETUID = ShippedPrivileges(setuid_files=("/usr/bin/sudo",))
SERVICE = ShippedPrivileges(root_services=("/usr/lib/systemd/system/cron.service",))
AUTOSTART = ShippedPrivileges(autostart_entries=("/etc/xdg/autostart/tray.desktop",))
ALL = ShippedPrivileges(SETUID.setuid_files, SERVICE.root_services, AUTOSTART.autostart_entries)


def deb(name, *repos, privileges=ShippedPrivileges()) -> InstalledItem:
    return InstalledItem(name, "1.0", Source.APT, 1, True, apt_repos=repos, privileges=privileges)


def snap(privileges) -> InstalledItem:
    facts = SnapFacts("app", "core22", "strict", False, "verified", True, ())
    return InstalledItem("hello", "1", Source.SNAP, 1, True, channel="latest/stable",
                         snap=facts, privileges=privileges)


# (case, item, expected rating, phrases in the Evidence lines that mention privileges)
CASES = [
    ("sudo stays Trusted", deb("sudo", MAIN, privileges=SETUID), T, ["setuid"]),
    ("passwd stays Trusted", deb("passwd", MAIN, privileges=SETUID), T, ["/usr/bin/sudo"]),
    ("root service from main", deb("cron", MAIN, privileges=SERVICE), T, ["runs as root"]),
    ("autostart from main", deb("tray", MAIN, privileges=AUTOSTART), T, ["starts when you log in"]),
    ("all three from main", deb("x", MAIN, privileges=ALL), T,
     ["setuid", "runs as root", "starts when you log in"]),
    ("covered by ESM", deb("x", UNIVERSE, ESM, privileges=SETUID), T, ["setuid"]),
    ("universe is already Likely safe", deb("x", UNIVERSE, privileges=SETUID), L, ["setuid"]),
    ("third-party repository", deb("x", VENDOR, privileges=SERVICE), L, ["runs as root"]),
    ("main and a third party", deb("x", MAIN, VENDOR, privileges=AUTOSTART), L,
     ["starts when you log in"]),
    ("a snap shipping a root service", snap(SERVICE), L, ["runs as root"]),
    ("a snap shipping nothing", snap(ShippedPrivileges()), T, []),
    ("a local deb", deb("x", privileges=SETUID), U, ["setuid"]),
]


@pytest.mark.parametrize("item, level, phrases", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_privilege_trust_rules(item, level, phrases):
    rating = rate(item)

    assert rating.level is level
    mentioned = [e.text for e in rating.evidence if "ships" in e.text]
    assert len(mentioned) == len(phrases)
    for line, phrase in zip(mentioned, phrases):
        assert phrase in line


def test_evidence_for_an_archive_package_is_informational_not_a_cap():
    rating = rate(deb("sudo", MAIN, privileges=SETUID))

    assert [e.level for e in rating.evidence if "ships" in e.text] == [T]


def test_evidence_for_anything_else_caps_at_likely_safe():
    rating = rate(deb("x", VENDOR, privileges=SETUID))

    assert [e.level for e in rating.evidence if "ships" in e.text] == [L]


def test_an_appimage_that_ships_a_service_keeps_its_file_evidence_and_gains_another():
    item = InstalledItem("x", "", Source.APPIMAGE, 1, True, privileges=SERVICE,
                         file_facts=FileFacts("/home/ann/x.AppImage", "ann"))

    rating = rate(item)

    assert rating.level is U
    assert len(rating.evidence) == 2


def test_many_files_are_listed_briefly():
    many = ShippedPrivileges(setuid_files=tuple(f"/usr/bin/t{n}" for n in range(5)))

    (line,) = [e.text for e in rate(deb("x", MAIN, privileges=many)).evidence if "ships" in e.text]

    assert "/usr/bin/t0" in line and "and 2 more" in line and "/usr/bin/t4" not in line
