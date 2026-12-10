"""What snapd and the Snap Store offer for a snap that was removed (Reinstall's read-only half)."""

from karmel.backends.snap import SnapBackend

REMOVED = {"channel": "latest/stable", "confinement": "strict", "version": "1.0"}


def offer(snapd, name="hello", details=REMOVED):
    return SnapBackend(snapd.start().socket).offer(name, details)


def test_the_store_offers_the_version_in_the_channel_the_snap_tracked(snapd):
    snapd.add_store_snap("hello", "2.5", "latest/stable")
    snapd.add_store_snap("hello", "3.0-beta", "latest/beta")

    result = offer(snapd)

    assert (result.offered, result.version, result.where) == (True, "2.5", "latest/stable")
    assert not result.installed and not result.problem


def test_a_short_channel_name_means_the_latest_track(snapd):
    snapd.add_store_snap("hello", "2.5", "latest/stable")

    assert offer(snapd, details={**REMOVED, "channel": "stable"}).where == "latest/stable"


def test_a_snap_the_store_does_not_have_in_that_channel_is_not_offered(snapd):
    snapd.add_store_snap("hello", "3.0-beta", "latest/beta")

    assert not offer(snapd).offered


def test_a_snap_the_store_does_not_know_is_not_offered(snapd):
    assert not offer(snapd).offered


def test_an_installed_snap_is_reported_installed(snapd):
    snapd.add_snap("hello")

    assert offer(snapd).installed


def test_snapd_still_holding_the_backup_snapshot_is_reported(snapd):
    snapd.add_store_snap("hello")
    snapd.add_snapshot("other")
    wanted = snapd.add_snapshot("hello")

    assert offer(snapd).snapshot == wanted


def test_no_snapshot_means_none_is_offered(snapd):
    snapd.add_store_snap("hello")

    assert offer(snapd).snapshot == 0


def test_a_store_that_cannot_be_reached_is_a_problem_not_a_missing_snap(snapd):
    snapd.add_store_snap("hello")
    snapd.store_down = True

    result = offer(snapd)

    assert "did not answer" in result.problem


def test_a_changed_confinement_is_refused_with_the_reason(snapd):
    snapd.add_store_snap("hello", confinement="classic")

    result = offer(snapd)

    assert result.offered and "classic" in result.problem
