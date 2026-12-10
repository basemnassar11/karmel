"""A snap's system daemons run as root; the Snap backend reports them."""

from karmel.backends.snap import SnapBackend


def listed(snapd):
    return {i.name: i for i in SnapBackend(snapd.start().socket).list_items()}


def test_a_snap_with_a_daemon_ships_a_root_service(snapd):
    snapd.add_snap("lxd", apps=[{"snap": "lxd", "name": "daemon", "daemon": "simple"},
                                {"snap": "lxd", "name": "lxc"}])
    snapd.add_snap("hello", launcher=True)

    items = listed(snapd)

    assert items["lxd"].privileges.root_services == ("snap.lxd.daemon.service",)
    assert items["hello"].privileges.root_services == ()


def test_a_user_scope_daemon_is_not_a_system_service(snapd):
    snapd.add_snap("tray", apps=[{"snap": "tray", "name": "t", "daemon": "simple",
                                  "daemon-scope": "user"}])

    assert listed(snapd)["tray"].privileges.root_services == ()
