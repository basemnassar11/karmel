from pathlib import Path

from karmel.core.model import AptRepo, FileFacts, InstalledItem, Source
from karmel.core.trust import TrustLevel
from karmel.ui.row_text import (
    TRUST_NOTE, count_summary, describe, details, item_fallback_icon, location_cue, trust_icon,
)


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


def test_row_and_details_titles_use_the_appstream_name_with_app_id_fallback():
    named = item(name="org.gnome.Calculator", source=Source.FLATPAK, display_name="Calculator")
    fallback = item(name="org.example.Notes", source=Source.FLATPAK)

    assert describe(named).title == "Calculator"
    assert details(named).title == "Calculator"
    assert describe(fallback).title == "org.example.Notes"
    assert details(fallback).title == "org.example.Notes"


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


def test_manual_install_omits_empty_version_and_distinguishes_folder_from_launcher():
    home = Path("/home/tester")
    opt_item = item(
        name="antigravity", version="", source=Source.MANUAL,
        file_facts=FileFacts("/opt/antigravity", "root"),
    )
    launcher_item = item(
        name="antigravity", version="", source=Source.MANUAL,
        file_facts=FileFacts("/home/tester/.local/share/applications/antigravity.desktop", "tester"),
    )

    opt_row = describe(opt_item, home=home)
    launcher_row = describe(launcher_item, home=home)

    assert not opt_row.subtitle.startswith(" ·")
    assert "/opt/antigravity" in opt_row.subtitle
    assert "Desktop launcher" in launcher_row.subtitle
    assert "~/.local/share/applications/antigravity.desktop" in launcher_row.subtitle
    assert item_fallback_icon(opt_item) == "folder"
    assert item_fallback_icon(launcher_item) == "application-x-desktop"
    assert location_cue(item()) == ""


def test_trust_icons_avoid_red_low_shield_and_count_summary_formats_cleanly():
    assert trust_icon(TrustLevel.TRUSTED) == "security-high-symbolic"
    assert trust_icon(TrustLevel.UNVERIFIED) == "dialog-question-symbolic"
    assert count_summary(5, 5, show_system=False) == "5 applications"
    assert count_summary(3, 10, show_system=False) == "3 of 10 applications"
    assert count_summary(12, 12, show_system=True) == "12 items"
    assert count_summary(0, 0, show_system=False) == "No installed items"
