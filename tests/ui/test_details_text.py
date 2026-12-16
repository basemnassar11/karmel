from datetime import datetime, timezone
from pathlib import Path

import pytest

from karmel.core.browse import SortKey
from karmel.core.model import FlatpakFacts, FlatpakKind, FileFacts, InstalledItem, SnapFacts, Source
from karmel.core.protected import MachineFacts
from karmel.ui.details_text import details, overview_facts, protected_reasons, sort_label


def item(**kw):
    base = dict(name="htop", version="3.3.0-4", source=Source.APT, installed_size=400 * 1024,
                explicitly_installed=True, description="Interactive process viewer",
                installed_date=datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc))
    return InstalledItem(**{**base, **kw})


def test_details_lists_every_fact_with_the_date_labelled_installed_date():
    rows = dict(details(item()))

    assert rows["Name"] == "htop"
    assert rows["Version"] == "3.3.0-4"
    assert rows["Source"] == "APT"
    assert rows["Size"] == "409.6 kB"
    assert "Mar 2025" in rows["Installed or updated"]
    assert rows["Description"] == "Interactive process viewer"
    assert rows["Explicitly installed"] == "Yes"


@pytest.mark.parametrize("source", list(Source))
def test_date_label_is_the_same_for_every_source(source):
    assert "Installed or updated" in dict(details(item(source=source)))


def test_unknown_date_and_dependency_are_stated():
    rows = dict(details(item(installed_date=None, explicitly_installed=False)))

    assert rows["Installed or updated"] == "Unknown"
    assert rows["Explicitly installed"] == "No, installed as a dependency"


def test_sort_options_use_the_same_date_label():
    assert [sort_label(k) for k in SortKey] == ["Name", "Size", "Installed or updated"]


def test_details_name_row_uses_the_appstream_name_with_app_id_fallback():
    named = item(name="org.gnome.Calculator", source=Source.FLATPAK, display_name="Calculator")
    fallback = item(name="org.example.Notes", source=Source.FLATPAK)

    assert dict(details(named))["Name"] == "Calculator"
    assert dict(details(fallback))["Name"] == "org.example.Notes"


def test_overview_shows_a_flatpaks_summary_as_its_description():
    fp = item(source=Source.FLATPAK, description="Do maths")

    assert dict(overview_facts(fp))["Description"] == "Do maths"


def test_overview_facts_shows_not_versioned_and_shortened_location():
    home = Path("/home/tester")
    manual = item(
        name="antigravity", version="", source=Source.MANUAL,
        file_facts=FileFacts("/home/tester/.local/share/applications/antigravity.desktop", "tester"),
    )
    facts = dict(overview_facts(manual, home=home))

    assert facts["Version"] == "Not versioned"
    assert facts["Location"] == "~/.local/share/applications/antigravity.desktop"
    assert facts["Source"] == "Manual Install · Explicitly installed"


def test_protected_reasons_explain_an_essential_apt_package():
    bash = item(name="bash", apt_essential=True)

    assert protected_reasons(bash, MachineFacts()) == (
        "Ubuntu marks it as essential: the system cannot run without it.",
    )


def test_protected_reasons_explain_required_and_important_apt_packages():
    expected = ("It is part of the base system that every Ubuntu install needs.",)

    assert protected_reasons(item(name="base-files", apt_priority="required"), MachineFacts()) == expected
    assert protected_reasons(item(name="bash", apt_priority="important"), MachineFacts()) == expected
    assert protected_reasons(item(name="htop", apt_priority="optional"), MachineFacts()) == ()


def test_protected_reasons_identify_only_the_running_kernel():
    machine = MachineFacts(kernel_release="6.8.0-31-generic")

    assert protected_reasons(item(name="linux-image-6.8.0-31-generic"), machine) == (
        "It is the running kernel, which the computer is using right now.",
    )
    assert protected_reasons(item(name="linux-image-6.8.0-30-generic"), machine) == ()


def test_protected_reasons_explain_bootloaders():
    assert protected_reasons(item(name="grub-efi-amd64"), MachineFacts()) == (
        "It is the bootloader, which the computer needs to start.",
    )


def test_protected_reasons_explain_only_the_active_display_manager():
    machine = MachineFacts(display_manager=frozenset({"gdm3"}))

    assert protected_reasons(item(name="gdm3"), machine) == (
        "It is the login screen this computer uses.",
    )
    assert protected_reasons(item(name="lightdm"), machine) == ()


def test_protected_reasons_explain_only_active_desktop_session_items():
    machine = MachineFacts(desktop_session=frozenset({"ubuntu-session"}))

    assert protected_reasons(item(name="ubuntu-session"), machine) == (
        "It is part of the desktop you are using.",
    )
    assert protected_reasons(item(name="plasma-desktop"), machine) == ()


def test_protected_reasons_explain_the_active_network_stack():
    machine = MachineFacts(network_stack=frozenset({"network-manager"}))

    assert protected_reasons(item(name="network-manager"), machine) == (
        "It manages this computer's network connection.",
    )
    assert protected_reasons(item(name="netplan.io"), machine) == ()


@pytest.mark.parametrize("name, expected", [
    ("pkexec", "It is how administrator approval works, which removing software needs."),
    ("polkitd", "It is how administrator approval works, which removing software needs."),
    ("sudo", "It lets administrators run commands, which the system needs to be managed."),
    ("apt", "It is the package manager that installs and removes software."),
    ("dpkg", "It is the package manager that installs and removes software."),
])
def test_protected_reasons_explain_administration_and_package_management_tooling(name, expected):
    assert protected_reasons(item(name=name), MachineFacts()) == (expected,)


def test_protected_reasons_explain_snapd_only_when_snaps_are_installed():
    reason = ("Snap apps are installed here, and they cannot run without it.",)

    assert protected_reasons(item(name="snapd"), MachineFacts(snaps_installed=True)) == reason
    assert protected_reasons(item(name="snapd"), MachineFacts(snaps_installed=False)) == ()


@pytest.mark.parametrize("name, snap_type", [
    ("snapd", "snapd"),
    ("core22", "base"),
    ("ubuntu-core", "os"),
])
def test_protected_reasons_explain_system_and_base_snaps(name, snap_type):
    snap = item(
        name=name, source=Source.SNAP,
        snap=SnapFacts(snap_type, "", "strict", False, "verified", True, ()),
    )

    assert protected_reasons(snap, MachineFacts()) == ("Snap apps cannot run without it.",)


def test_protected_reasons_are_absent_for_an_ordinary_snap_app():
    snap = item(
        name="firefox", source=Source.SNAP,
        snap=SnapFacts("app", "core22", "strict", False, "verified", True, ()),
    )

    assert protected_reasons(snap, MachineFacts()) == ()


def test_protected_reasons_identify_karmel_deb_and_flatpak_identities():
    reason = ("It is this app, which cannot remove itself.",)
    deb = item(name="karmel")
    flatpak = item(
        name="io.github.basemnassar11.Karmel", source=Source.FLATPAK,
        flatpak=FlatpakFacts(
            "app/io.github.basemnassar11.Karmel/x86_64/stable",
            FlatpakKind.APP, False, "flathub",
        ),
    )

    assert protected_reasons(deb, MachineFacts()) == reason
    assert protected_reasons(flatpak, MachineFacts()) == reason


def test_protected_reasons_return_every_matching_rule_in_order():
    apt = item(name="apt", apt_essential=True, apt_priority="required")

    assert protected_reasons(apt, MachineFacts()) == (
        "Ubuntu marks it as essential: the system cannot run without it.",
        "It is part of the base system that every Ubuntu install needs.",
        "It is the package manager that installs and removes software.",
    )


def test_protected_reasons_are_absent_for_ordinary_items():
    manual = item(
        name="antigravity", source=Source.MANUAL,
        file_facts=FileFacts("/home/tester/.local/share/applications/antigravity.desktop", "tester"),
    )

    assert protected_reasons(item(name="htop"), MachineFacts()) == ()
    assert protected_reasons(manual, MachineFacts()) == ()


def test_protected_reasons_use_flatpak_app_id_not_friendly_display_name():
    disguised = item(
        name="org.example.Notes", source=Source.FLATPAK, display_name="Karmel",
        flatpak=FlatpakFacts(
            "app/org.example.Notes/x86_64/stable", FlatpakKind.APP, False, "flathub",
        ),
    )
    karmel = item(
        name="io.github.basemnassar11.Karmel", source=Source.FLATPAK, display_name="Notes",
        flatpak=FlatpakFacts(
            "app/io.github.basemnassar11.Karmel/x86_64/stable",
            FlatpakKind.APP, False, "flathub",
        ),
    )

    assert protected_reasons(disguised, MachineFacts()) == ()
    assert protected_reasons(karmel, MachineFacts()) == (
        "It is this app, which cannot remove itself.",
    )


def test_protected_reasons_use_each_items_own_source_identity():
    apt_sudo = item(name="sudo")
    snap_sudo = item(
        name="sudo", source=Source.SNAP,
        snap=SnapFacts("app", "core22", "strict", False, "verified", True, ()),
    )

    assert protected_reasons(apt_sudo, MachineFacts()) == (
        "It lets administrators run commands, which the system needs to be managed.",
    )
    assert protected_reasons(snap_sudo, MachineFacts()) == ()
