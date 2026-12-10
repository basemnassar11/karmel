"""Trust rules, table-driven: item facts in, rating and Evidence out."""

import pytest

from karmel.backends.apt import AptBackend
from karmel.core.model import AptRepo, InstalledItem, Source
from karmel.core.trust import TrustLevel, rate
from tests.support.apt_root import UBUNTU_MAIN, Repo

T, L, U = TrustLevel.TRUSTED, TrustLevel.LIKELY_SAFE, TrustLevel.UNVERIFIED


def repo(origin="Ubuntu", archive="noble", component="main",
         site="archive.ubuntu.com", signed=True):
    return AptRepo(origin, archive, component, site, signed)


UBUNTU = repo()
ESM = repo("UbuntuESMApps", "noble-apps-security", "main", "esm.ubuntu.com")
PPA = repo("LP-PPA-someone-tools", "noble", "main", "ppa.launchpadcontent.net")
VENDOR = repo("Vendor", "stable", "main", "repo.vendor.example")


def deb(*repos: AptRepo) -> InstalledItem:
    return InstalledItem("pkg", "1.0", Source.APT, 1024, True, apt_repos=repos)


# (case, repositories offering the deb, expected rating, one phrase per Evidence line)
CASES = [
    ("main", [UBUNTU], T, ["Ubuntu archive"]),
    ("restricted", [repo(component="restricted")], T, ["Ubuntu archive"]),
    ("main -security", [repo(archive="noble-security", site="security.ubuntu.com")],
     T, ["Ubuntu archive"]),
    ("main -updates", [repo(archive="noble-updates")], T, ["Ubuntu archive"]),
    ("universe without ESM", [repo(component="universe")], L, ["no Ubuntu Pro"]),
    ("multiverse without ESM", [repo(component="multiverse")], L, ["no Ubuntu Pro"]),
    ("universe covered by ESM", [repo(component="universe"), ESM], T, ["Ubuntu Pro"]),
    ("signed third-party repository", [VENDOR], L, ["third-party"]),
    ("PPA", [PPA], U, ["PPA"]),
    ("not in any repository", [], U, ["no configured repository"]),
    ("unsigned repository", [repo("Vendor", signed=False)], U, ["signature"]),
    ("unsigned repository posing as Ubuntu", [repo(signed=False)], U, ["signature"]),
    # Combinations: the lowest level any rule allows wins, and every rule shows.
    ("main and a PPA", [UBUNTU, PPA], U, ["Ubuntu archive", "PPA"]),
    ("main and a signed third party", [UBUNTU, VENDOR], L, ["Ubuntu archive", "third-party"]),
    ("main and an unsigned repository", [UBUNTU, repo("Vendor", signed=False)],
     U, ["Ubuntu archive", "signature"]),
    ("third party and PPA", [VENDOR, PPA], U, ["third-party", "PPA"]),
]


@pytest.mark.parametrize("repos, level, phrases", [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_apt_trust_rules(repos, level, phrases):
    rating = rate(deb(*repos))

    assert rating.level is level
    assert len(rating.evidence) == len(phrases)
    for line, phrase in zip(rating.evidence, phrases):
        assert phrase in line.text


def test_each_evidence_line_names_the_highest_level_its_rule_allows():
    rating = rate(deb(UBUNTU, VENDOR, PPA))

    assert sorted(e.level for e in rating.evidence) == [U, L, T]
    assert rating.level == min(e.level for e in rating.evidence)


def test_an_item_no_rule_speaks_for_is_unverified():
    snap = InstalledItem("hello", "1", Source.SNAP, 1, True)

    rating = rate(snap)

    assert rating.level is U
    assert [e.level for e in rating.evidence] == [U]


def test_levels_order_from_risky_up_to_trusted():
    assert TrustLevel.RISKY < U < L < T


def test_rates_a_deb_read_from_a_fixture_apt_root(apt_root):
    apt_root.add_installed("from-ubuntu", repos=(UBUNTU_MAIN,))
    apt_root.add_installed("from-ppa", repos=(Repo(site="ppa.launchpadcontent.net",
                                                   origin="LP-PPA-someone-tools"),))
    apt_root.add_installed("from-nowhere")

    items = {i.name: i for i in AptBackend(apt_root.build()).list_items()}

    assert rate(items["from-ubuntu"]).level is T
    assert rate(items["from-ppa"]).level is U
    assert rate(items["from-nowhere"]).level is U
