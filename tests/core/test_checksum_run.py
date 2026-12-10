"""Running checksum verification over the inventory: caching, cancelling, I/O priority."""

import threading

import pytest

from karmel.core.checksums import ChecksumCache, io_priority_class, lower_io_priority, verify_items
from karmel.core.model import InstalledItem, Source


def apt_item(name="tool", version="1.0"):
    return InstalledItem(name, version, Source.APT, 1, True)


def run(root, items, cache, **kwargs):
    done = {}
    verify_items(root, items, cache, on_checked=lambda item, check: done.__setitem__(item.name, check),
                 **kwargs)
    return done


def test_only_apt_items_are_checked_and_reported(tool_root):
    snap = InstalledItem("tool-snap", "1", Source.SNAP, 1, True)

    done = run(tool_root, [apt_item(), snap], ChecksumCache())

    assert set(done) == {"tool"}
    assert done["tool"].checked == 2


def test_a_cached_package_version_is_not_checked_again(tool_root):
    cache = ChecksumCache()
    run(tool_root, [apt_item()], cache)
    (tool_root / "usr/bin/tool").write_bytes(b"tampered after the first check")

    assert run(tool_root, [apt_item()], cache)["tool"].failed == ()


def test_a_changed_version_is_checked_again(tool_root):
    cache = ChecksumCache()
    run(tool_root, [apt_item()], cache)
    (tool_root / "usr/bin/tool").write_bytes(b"tampered, then upgraded")

    assert run(tool_root, [apt_item(version="1.1")], cache)["tool"].failed == ("/usr/bin/tool",)


def test_the_cache_survives_a_restart(tool_root, tmp_path):
    path = tmp_path / "cache" / "checksums.json"
    run(tool_root, [apt_item()], ChecksumCache(path))
    (tool_root / "usr/bin/tool").write_bytes(b"tampered")

    assert run(tool_root, [apt_item()], ChecksumCache(path))["tool"].failed == ()


def test_a_package_no_longer_installed_leaves_the_cache(tool_root, tmp_path):
    path = tmp_path / "checksums.json"
    run(tool_root, [apt_item()], ChecksumCache(path))
    run(tool_root, [], ChecksumCache(path))
    (tool_root / "usr/bin/tool").write_bytes(b"tampered")

    assert run(tool_root, [apt_item()], ChecksumCache(path))["tool"].failed == ("/usr/bin/tool",)


def test_a_corrupt_cache_file_is_ignored(tool_root, tmp_path):
    path = tmp_path / "checksums.json"
    path.write_text("{not json")

    assert run(tool_root, [apt_item()], ChecksumCache(path))["tool"].checked == 2


def test_cancelling_stops_the_run_before_any_check(tool_root):
    assert run(tool_root, [apt_item()], ChecksumCache(), cancelled=lambda: True) == {}


def test_the_thread_drops_to_idle_io_priority():
    seen = []

    def work():
        before = io_priority_class()
        seen.append((before, lower_io_priority(), io_priority_class()))

    t = threading.Thread(target=work)
    t.start()
    t.join()

    before, lowered, after = seen[0]
    if not lowered:
        pytest.skip("this kernel or architecture has no ioprio_set")
    assert before != 3 and after == 3  # 3 is IOPRIO_CLASS_IDLE
    assert io_priority_class() != 3  # only that thread changed
