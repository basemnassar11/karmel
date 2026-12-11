"""Seam 2: individual Reinstall from a multi-item History record through the helper."""

from __future__ import annotations

import json

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.core.reinstall import plan_reinstall
from karmel.helper.protocol import Exit, plan_from_preview
from karmel.helper.protocol_reinstall import plan_from_reinstall
from karmel.history import read_history
from tests.support.fake_flatpak import RUNTIME_METADATA, FakeRef, state_providers
from tests.support.helper_run import plan_json, run_helper


def _fp_app(name, runtime="org.freedesktop.Platform"):
    return FakeRef(name=name, metadata=f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n")


def _fp_runtime(name="org.freedesktop.Platform"):
    return FakeRef(kind="runtime", name=name, branch="24.08", metadata=RUNTIME_METADATA)


def test_can_reinstall_apt_snap_and_flatpak_individually_from_one_batch_history_record(
    apt_root, snapd, tmp_path,
):
    apt_root.add_installed("vlc", version="1.0")
    apt_root.add_available("vlc", version="1.0")
    root = apt_root.build()

    snapd.add_snap("spotify", version="1.0", channel="latest/stable")
    snapd.add_store_snap("spotify", version="1.0", channel="latest/stable")
    snapd.start()

    fp_state = tmp_path / "flatpak.json"
    fp_ref = _fp_app("org.example.Notes")
    fp_rt = _fp_runtime()
    fp_state.write_text(json.dumps({
        "installations": [{
            "per_user": False,
            "refs": [fp_ref.spec(), fp_rt.spec()],
            "remote_refs": {"flathub": [fp_ref.spec(), fp_rt.spec()]},
        }],
    }))

    apt_b = AptBackend(root)
    snap_b = SnapBackend(snapd.socket)
    fp_b = FlatpakBackend(lambda: state_providers(fp_state)[0]())
    backends = {Source.APT: apt_b, Source.SNAP: snap_b, Source.FLATPAK: fp_b}
    selected = [
        next(i for i in apt_b.list_items() if i.name == "vlc"),
        next(i for i in snap_b.list_items() if i.name == "spotify"),
        next(i for i in fp_b.list_items() if i.name == "org.example.Notes"),
    ]
    preview = plan_removal(backends, selected, RemovalMode.REMOVE, machine=MachineFacts())
    plan = plan_from_preview(preview)
    env = {"KARMEL_HELPER_TEST_SNAPD": str(snapd.socket), "KARMEL_HELPER_TEST_FLATPAK": str(fp_state)}

    rem = run_helper(root, "remove", stdin=plan_json(plan), env=env)
    assert rem.code == Exit.OK, rem.stderr

    entry = read_history(root / "var/lib/karmel/history.jsonl")[0]
    assert entry.source == "multi"

    # Reinstall APT item
    apt_preview = plan_reinstall(entry, apt_b, item="vlc")
    assert not apt_preview.refused
    r_apt = run_helper(root, "reinstall", stdin=plan_json(plan_from_reinstall(apt_preview)), env=env)
    assert r_apt.code == Exit.OK, r_apt.stderr
    assert any(i.name == "vlc" for i in AptBackend(root).list_items())

    # Reinstall Snap item
    snap_preview = plan_reinstall(entry, snap_b, item="spotify")
    assert not snap_preview.refused
    r_snap = run_helper(root, "reinstall", stdin=plan_json(plan_from_reinstall(snap_preview)), env=env)
    assert r_snap.code == Exit.OK, r_snap.stderr
    assert any(s["name"] == "spotify" for s in snapd.snaps)

    # Reinstall Flatpak item
    fp_ref_str = "app/org.example.Notes/x86_64/stable"
    fp_preview = plan_reinstall(entry, fp_b, item=fp_ref_str)
    assert not fp_preview.refused
    r_fp = run_helper(root, "reinstall", stdin=plan_json(plan_from_reinstall(fp_preview)), env=env)
    assert r_fp.code == Exit.OK, r_fp.stderr
    assert any(i.name == "org.example.Notes" for i in fp_b.list_items())


    # Tampered source or unknown item against the same History id is refused
    bad_plan = plan_from_reinstall(apt_preview)
    bad_dict = {**bad_plan.to_dict(), "items": ["unknown-pkg"]}
    bad_res = run_helper(root, "reinstall", stdin=plan_json(bad_dict), env=env)
    assert bad_res.code == Exit.REFUSED
