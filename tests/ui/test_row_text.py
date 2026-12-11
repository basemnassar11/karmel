from karmel.core.model import AptRepo, InstalledItem, Source
from karmel.ui.row_text import TRUST_NOTE, describe, details


UBUNTU_MAIN = AptRepo("Ubuntu", "noble", "main", "archive.ubuntu.com", True)
VENDOR = AptRepo("Vendor", "stable", "main", "repo.vendor.example", True)


def item(**kw):
    base = dict(name="htop", version="3.3.0-4", source=Source.APT,
                installed_size=400 * 1024, explicitly_installed=True)
    return InstalledItem(**{**base, **kw})


def test_row_shows_name_version_source_size_and_explicit():
    row = describe(item())

    assert row.title == "htop"
    assert "3.3.0-4" in row.subtitle
    assert "APT" in row.subtitle
    assert "Explicitly installed" in row.subtitle
    assert row.size == "409.6\u00a0kB"  # 400 KiB in SI units, as GNOME Files shows


def test_row_says_when_an_item_is_only_a_dependency():
    row = describe(item(explicitly_installed=False))

    assert "Installed as a dependency" in row.subtitle
    assert "Explicitly installed" not in row.subtitle


def test_row_shows_the_trust_rating():
    assert describe(item()).trust == "Unverified"  # no repository offers it
    assert describe(item(apt_repos=(UBUNTU_MAIN,))).trust == "Trusted"
    assert describe(item(apt_repos=(UBUNTU_MAIN, VENDOR))).trust == "Likely safe"


def test_details_list_every_evidence_line_with_the_rating():
    text = details(item(apt_repos=(UBUNTU_MAIN, VENDOR)))

    assert text.rating == "Likely safe"
    assert len(text.evidence) == 2
    assert "Ubuntu archive" in text.evidence[0]
    assert "third-party" in text.evidence[1]


def test_the_note_says_heuristic_not_malware_scan_and_nothing_is_sent():
    note = TRUST_NOTE

    assert "heuristic" in note
    assert "not a malware scan" in note
    assert "never sent" in note


def test_row_marks_a_flatpak_as_system_or_user_installation():
    from karmel.core.model import FlatpakFacts, FlatpakKind

    def flatpak(per_user):
        return item(source=Source.FLATPAK, flatpak=FlatpakFacts(
            "app/a.B/x86_64/stable", FlatpakKind.APP, per_user, "flathub"))

    assert "User installation" in describe(flatpak(True)).subtitle
    assert "System installation" in describe(flatpak(False)).subtitle
