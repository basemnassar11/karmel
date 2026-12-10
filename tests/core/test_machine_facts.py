"""Reading the Protected Item facts off a fixture machine."""

from karmel.machine_facts import read_machine_facts


def test_an_empty_machine_has_no_active_roles(tmp_path):
    facts = read_machine_facts(tmp_path, environ={}, kernel_release="6.8.0-31-generic")

    assert facts.kernel_release == "6.8.0-31-generic"
    assert not (facts.display_manager or facts.desktop_session or facts.network_stack)
    assert facts.snaps_installed is False


def test_a_gnome_machine_on_networkmanager_with_snaps(tmp_path):
    (tmp_path / "etc/X11").mkdir(parents=True)
    (tmp_path / "etc/X11/default-display-manager").write_text("/usr/sbin/gdm3\n")
    (tmp_path / "run/NetworkManager").mkdir(parents=True)
    (tmp_path / "var/lib/snapd/snaps").mkdir(parents=True)
    (tmp_path / "var/lib/snapd/snaps/core22_1.snap").write_bytes(b"")

    facts = read_machine_facts(tmp_path, environ={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"})

    assert facts.display_manager == {"gdm3"}
    assert "gnome-shell" in facts.desktop_session
    assert facts.network_stack == {"network-manager"}
    assert facts.snaps_installed is True


def test_the_running_kernel_is_read_from_the_system_by_default(tmp_path):
    assert read_machine_facts(tmp_path, environ={}).kernel_release != ""
