from datetime import datetime, timedelta, timezone

from karmel.backends.snap import SnapBackend
from karmel.core.inventory import scan
from karmel.core.model import Source


def items_by_name(snapd):
    backend = SnapBackend(snapd.start().socket)
    assert backend.is_available()
    return {i.name: i for i in backend.list_items()}


def test_lists_a_snap_with_its_metadata(snapd):
    snapd.add_snap("bitwarden", launcher=True, version="2026.11.0", revision="181",
                   channel="latest/stable", **{"installed-size": 181399552})

    item = items_by_name(snapd)["bitwarden"]

    assert item.source is Source.SNAP
    assert (item.version, item.revision, item.channel) == ("2026.11.0", "181", "latest/stable")
    assert item.installed_size == 181399552
    assert item.description == "The bitwarden snap."
    assert item.installed_date == datetime(
        2026, 11, 20, 21, 10, 52, 287867, tzinfo=timezone(timedelta(hours=3)))


def test_channel_falls_back_when_not_tracking(snapd):
    snapd.add_snap("gtk-common-themes", channel="", **{"tracking-channel": "latest/stable/ubuntu-26.04"})
    snapd.add_snap("local-thing", channel="latest/edge", **{"tracking-channel": ""})

    items = items_by_name(snapd)

    assert items["gtk-common-themes"].channel == "latest/stable/ubuntu-26.04"
    assert items["local-thing"].channel == "latest/edge"


def test_snaps_with_a_launcher_are_applications_and_the_rest_system_components(snapd):
    snapd.add_snap("bitwarden", launcher=True)
    snapd.add_snap("core26", type="base")
    snapd.add_snap("snapd", type="snapd")
    snapd.add_snap("core", type="os")
    snapd.add_snap("gnome-3-28-1804")  # content snap: type app, no apps
    snapd.add_snap("a-cli-tool", apps=[{"snap": "a-cli-tool", "name": "x"}])  # no launcher
    snapd.start()

    inventory = scan([SnapBackend(snapd.socket)])

    assert [i.name for i in inventory.applications] == ["bitwarden"]
    assert sorted(i.name for i in inventory.system_components) == [
        "a-cli-tool", "core", "core26", "gnome-3-28-1804", "snapd"]


def test_captures_facts_for_trust_rules(snapd):
    snapd.add_snap("code", launcher=True, validation="starred", confinement="classic",
                   channel="latest/beta", devmode=True)
    snapd.add_snap("dangerous", launcher=True, signed=False)
    snapd.connect("code", "home")
    snapd.connect("code", "system-files")
    snapd.connect("code", "home")  # duplicate
    snapd.connect("dangerous", "network")

    items = items_by_name(snapd)
    code, dangerous = items["code"].snap, items["dangerous"].snap

    assert (code.publisher_validation, code.confinement, code.devmode) == ("starred", "classic", True)
    assert code.store_signed
    assert items["code"].channel == "latest/beta"
    assert code.connected_interfaces == ("home", "system-files")
    assert code.snap_type == "app" and code.base == "core22"
    assert not dangerous.store_signed
    assert dangerous.publisher_validation == ""
    assert dangerous.connected_interfaces == ("network",)


def test_without_a_snapd_socket_the_source_is_unavailable_and_the_rest_carry_on(tmp_path):
    inventory = scan([SnapBackend(tmp_path / "no-such.socket")])

    assert inventory.unavailable == [Source.SNAP]
    assert inventory.items == []


def test_a_snaps_icon_is_its_own_icon_file_not_snapds_api_path(snapd, tmp_path):
    snapd.add_snap("bitwarden", launcher=True)
    snapd.add_snap("plain")
    icon = tmp_path / "bitwarden/current/meta/gui/icon.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"png")

    items = {i.name: i for i in SnapBackend(snapd.start().socket, snap_root=tmp_path).list_items()}

    assert items["bitwarden"].icon == str(icon)
    assert items["plain"].icon == ""  # snapd's "/v2/icons/plain/icon" is not a file the window can show
