"""One measuring function for every step: each affected filesystem counts, once."""

import os
from types import SimpleNamespace

from karmel.helper import space
from karmel.helper.space import APT_DIRS, SNAP_DIRS, free_space, under


def machine(monkeypatch, tmp_path, devices: dict[str, int], free: dict[int, int]):
    """A fake machine: path -> device, device -> free bytes."""
    for name in devices:
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    by_path = {str(tmp_path / name): dev for name, dev in devices.items()}
    monkeypatch.setattr(space.os, "stat", lambda p: SimpleNamespace(st_dev=by_path[str(p)]))
    monkeypatch.setattr(space.shutil, "disk_usage", lambda p: SimpleNamespace(free=free[by_path[str(p)]]))


def test_two_filesystems_are_both_measured(monkeypatch, tmp_path):
    machine(monkeypatch, tmp_path, {"usr": 1, "var": 2}, {1: 100, 2: 40})

    assert free_space(under(tmp_path, APT_DIRS), tmp_path) == 140


def test_one_filesystem_holding_everything_counts_once(monkeypatch, tmp_path):
    machine(monkeypatch, tmp_path, {"usr": 1, "var": 1}, {1: 100})

    assert free_space(under(tmp_path, APT_DIRS), tmp_path) == 100


def test_a_snap_step_measures_where_snapd_keeps_snaps_and_where_they_mount(monkeypatch, tmp_path):
    machine(monkeypatch, tmp_path, {"var/lib/snapd": 1, "snap": 2}, {1: 10, 2: 5})

    assert free_space(under(tmp_path, SNAP_DIRS), tmp_path) == 15


def test_with_none_of_the_paths_there_the_fallback_is_measured(tmp_path):
    assert free_space([tmp_path / "nope"], tmp_path) == os.statvfs(tmp_path).f_bavail * os.statvfs(tmp_path).f_frsize
