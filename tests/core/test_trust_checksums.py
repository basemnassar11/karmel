"""Checksum results feed the Trust Rating as Evidence."""

from karmel.core.model import CHECKING, AptRepo, ChecksumCheck, InstalledItem, Source
from karmel.core.trust import TrustLevel, rate

UBUNTU = AptRepo("Ubuntu", "noble", "main", "archive.ubuntu.com", True)


def deb(checksums):
    return InstalledItem("pkg", "1.0", Source.APT, 1, True, apt_repos=(UBUNTU,), checksums=checksums)


def texts(rating):
    return [e.text for e in rating.evidence]


def test_while_checking_evidence_says_so_and_the_rating_is_not_capped():
    rating = rate(deb(CHECKING))

    assert "Checking…" in texts(rating)
    assert rating.level is TrustLevel.TRUSTED


def test_failed_checksums_cap_the_rating_at_risky_and_name_the_files():
    rating = rate(deb(ChecksumCheck(checked=3, failed=("/usr/bin/a", "/usr/lib/b"))))

    assert rating.level is TrustLevel.RISKY
    failure = next(t for t in texts(rating) if "/usr/bin/a" in t)
    assert "/usr/lib/b" in failure


def test_passing_checksums_say_so_and_leave_the_rating_alone():
    rating = rate(deb(ChecksumCheck(checked=3)))

    assert rating.level is TrustLevel.TRUSTED
    assert any("match" in t for t in texts(rating))


def test_unreadable_files_are_noted_but_do_not_lower_the_rating():
    rating = rate(deb(ChecksumCheck(checked=2, unreadable=("/usr/share/x/secret",))))

    assert rating.level is TrustLevel.TRUSTED
    assert any("/usr/share/x/secret" in t and "could not be read" in t for t in texts(rating))


def test_nothing_checked_adds_no_evidence():
    assert len(rate(deb(ChecksumCheck())).evidence) == len(rate(deb(None)).evidence)
