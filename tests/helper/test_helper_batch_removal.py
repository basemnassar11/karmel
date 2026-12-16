"""Seam 2: batch and cross-Source Removal through the helper's process boundary."""

from __future__ import annotations

import json

import pytest

from karmel.backends.appimage import AppImageBackend
from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.helper.protocol import Exit, PlanRejected, parse_plan, plan_from_preview
from karmel.history import read_history
from tests.support.fake_flatpak import RUNTIME_METADATA, FakeRef, state_providers
from tests.support.helper_run import plan_json, run_helper


def _fp_app(name, runtime="org.freedesktop.Platform", appdata=None):
    return FakeRef(name=name, metadata=f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n",
                   appdata=appdata)


def _appdata(name):
    return (f'<component type="desktop-application"><id>{name}.desktop</id>'
            f'<name>{name} App</name><summary>A test app</summary></component>')


def _fp_runtime(name="org.freedesktop.Platform"):
    return FakeRef(kind="runtime", name=name, branch="24.08", metadata=RUNTIME_METADATA)


@pytest.fixture
def tools(tmp_path):
    folder = tmp_path / "tools"
    folder.mkdir()
    for name in ("update-desktop-database", "gtk-update-icon-cache"):
        script = folder / name
        script.write_text("#!/bin/sh\nexit 0\n")
        script.chmod(0o755)
    return folder


def _build_world(apt_root, snapd, fs, user_home, tmp_path):
    fs.home = user_home
    apt_root.add_installed("vlc", installed_size_kb=100)
    apt_root.add_installed("libvlc", auto=True, installed_size_kb=40)
    apt_root.add_installed("unused-old", auto=True, installed_size_kb=20)
    apt_root.path.joinpath("var/lib/dpkg").mkdir(parents=True, exist_ok=True)
    root = apt_root.build()

    snapd.add_snap("spotify", **{"installed-size": 2000})
    snapd.add_snap("other-snap", **{"installed-size": 500})
    snapd.add_old_revision("other-snap", "10", size=500)
    snapd.start()

    fp_state = tmp_path / "flatpak-state.json"
    fp_state.write_text(json.dumps({"installations": [
        {"per_user": False, "refs": [_fp_app("org.example.Sys").spec(), _fp_runtime().spec()]},
        {"per_user": True, "refs": [_fp_app("org.example.Usr").spec(), _fp_runtime().spec()]},
    ]}))

    app_file = fs.appimage("~/Applications/MyApp.AppImage")
    launcher = fs.launcher("~/.local/share/applications/myapp.desktop", exec_=str(app_file))
    fs.file("/opt/acme/acme", b"bin", mode=0o755)
    # Also place /opt/acme inside `root` so the helper sees it under KARMEL_HELPER_TEST_ROOT
    root_opt = root / "opt/acme/acme"
    root_opt.parent.mkdir(parents=True, exist_ok=True)
    root_opt.write_bytes(b"bin")
    user_data_dir = fs.file("~/.config/vlc/vlc.conf", b"123").parent

    apt_b = AptBackend(root)
    snap_b = SnapBackend(snapd.socket)
    fp_b = FlatpakBackend(lambda: state_providers(fp_state)[0]())
    ai_b = AppImageBackend(fs.home, root=root)
    man_b = ManualInstallBackend(root, fs.home)
    backends = {
        Source.APT: apt_b, Source.SNAP: snap_b, Source.FLATPAK: fp_b,
        Source.APPIMAGE: ai_b, Source.MANUAL: man_b,
    }
    selected = [
        next(i for i in apt_b.list_items() if i.name == "vlc"),
        next(i for i in snap_b.list_items() if i.name == "spotify"),
        next(i for i in fp_b.list_items() if i.name == "org.example.Sys"),
        next(i for i in fp_b.list_items() if i.name == "org.example.Usr"),
        next(i for i in ai_b.list_items() if i.name == "MyApp"),
        next(i for i in man_b.list_items() if i.name == "acme"),
    ]
    inventory = [
        *apt_b.list_items(), *snap_b.list_items(), *fp_b.list_items(),
        *ai_b.list_items(), *man_b.list_items(),
    ]
    preview = plan_removal(
        backends, selected, RemovalMode.REMOVE_COMPLETELY,
        machine=MachineFacts(), inventory=inventory, home=fs.home, system_root=root,
    )
    plan = plan_from_preview(preview, user_data=[user_data_dir])
    return root, fp_state, app_file, launcher, root_opt, user_data_dir, plan


def test_cross_source_batch_removal_succeeds_and_writes_one_history_record(
    apt_root, snapd, fs, user_home, tmp_path, tools,
):
    root, fp_state, app_file, launcher, root_opt, user_data_dir, plan = _build_world(
        apt_root, snapd, fs, user_home, tmp_path,
    )
    env = {
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket),
        "KARMEL_HELPER_TEST_FLATPAK": str(fp_state),
        "KARMEL_HELPER_TEST_HOME": str(user_home),
        "KARMEL_HELPER_TEST_TOOLS": str(tools),
        "XDG_DATA_HOME": str(user_home / ".local/share"),
        "HOME": str(user_home),
    }

    res = run_helper(root, "remove", stdin=plan_json(plan), env=env)

    assert res.code == Exit.OK, res.stderr
    assert res.result["status"] == "done"
    assert not any(i.name == "vlc" for i in AptBackend(root).list_items())
    assert not any(i.name == "unused-old" for i in AptBackend(root).list_items())
    assert not any(s["name"] == "spotify" for s in snapd.snaps)
    assert all(r["name"] != "org.freedesktop.Platform" for inst in json.loads(fp_state.read_text())["installations"] for r in inst["refs"])
    assert not app_file.exists()
    assert not launcher.exists()
    assert not root_opt.exists()
    assert not user_data_dir.exists()

    entries = read_history(root / "var/lib/karmel/history.jsonl")
    assert len(entries) == 1
    assert entries[0].status == "done"
    assert entries[0].source == "multi"
    assert len(entries[0].items) == 6


def test_batch_history_records_each_flatpaks_appstream_name_from_the_helpers_read(tmp_path, apt_root):
    root = apt_root.build()
    fp_state = tmp_path / "flatpak.json"
    one, two = _fp_app("a.One", appdata=_appdata("a.One")), _fp_app("a.Two", appdata=_appdata("a.Two"))
    fp_state.write_text(json.dumps({"installations": [{"per_user": False, "refs": [one.spec(), two.spec()]}]}))
    backend = FlatpakBackend(lambda: state_providers(fp_state)[0]())
    preview = plan_removal(backend, backend.list_items(), RemovalMode.REMOVE, machine=MachineFacts())
    plan = plan_from_preview(preview)

    result = run_helper(root, "remove", stdin=plan_json(plan), env={"KARMEL_HELPER_TEST_FLATPAK": str(fp_state)})

    assert result.code == Exit.OK, result.stderr
    (entry,) = read_history(root / "var/lib/karmel/history.jsonl")
    assert entry.source == "multi"
    assert [d["details"]["name"] for d in entry.item_details if d["source"] == "flatpak"] == [
        "a.One App", "a.Two App"]


def test_batch_fails_fast_when_an_item_fails_leaving_later_items_and_cleanup_untouched(
    apt_root, snapd, fs, user_home, tmp_path, tools,
):
    root, fp_state, app_file, _launcher, root_opt, user_data_dir, plan = _build_world(
        apt_root, snapd, fs, user_home, tmp_path,
    )
    snapd.fail = lambda _r, _b: "snapd failed"
    env = {
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket),
        "KARMEL_HELPER_TEST_FLATPAK": str(fp_state),
        "KARMEL_HELPER_TEST_HOME": str(user_home),
        "KARMEL_HELPER_TEST_TOOLS": str(tools),
        "XDG_DATA_HOME": str(user_home / ".local/share"),
        "HOME": str(user_home),
    }

    res = run_helper(root, "remove", stdin=plan_json(plan), env=env)

    assert res.code == Exit.FAILED
    assert res.result["status"] == "failed"
    assert res.result["failed_item"] == "spotify"
    assert "vlc" in res.result["state"] and "spotify" in res.result["state"] and "Not started:" in res.result["state"]
    assert res.result["removed"] == ["vlc"]
    # APT ran before Snap, so vlc is gone, but Snap failed so Flatpak/files/Cleanup Steps did NOT run
    assert not any(i.name == "vlc" for i in AptBackend(root).list_items())
    assert any(i.name == "unused-old" for i in AptBackend(root).list_items())
    fp_data = json.loads(fp_state.read_text())
    assert len(fp_data["installations"][0]["refs"]) == 2
    assert app_file.exists()
    assert root_opt.exists()
    assert user_data_dir.exists()


def test_batch_fingerprint_mismatch_aborts_with_nothing_changed(
    apt_root, snapd, fs, user_home, tmp_path, tools,
):
    root, fp_state, app_file, _launcher, root_opt, user_data_dir, plan = _build_world(
        apt_root, snapd, fs, user_home, tmp_path,
    )
    status = root / "var/lib/dpkg/status"
    status.write_text(status.read_text().replace("Version: 1.0", "Version: 1.1", 1))
    env = {
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket),
        "KARMEL_HELPER_TEST_FLATPAK": str(fp_state),
        "KARMEL_HELPER_TEST_HOME": str(user_home),
        "KARMEL_HELPER_TEST_TOOLS": str(tools),
        "XDG_DATA_HOME": str(user_home / ".local/share"),
        "HOME": str(user_home),
    }

    res = run_helper(root, "remove", stdin=plan_json(plan), env=env)

    assert res.code == Exit.NOTHING_CHANGED
    assert res.result["status"] == "changed"
    assert any(i.name == "vlc" for i in AptBackend(root).list_items())
    assert any(s["name"] == "spotify" for s in snapd.snaps)
    assert app_file.exists()
    assert root_opt.exists()
    assert user_data_dir.exists()


def test_batch_cancel_between_items_stops_cleanly_before_later_items_and_cleanup(
    apt_root, snapd, fs, user_home, tmp_path, tools,
):
    root, fp_state, app_file, _launcher, root_opt, user_data_dir, plan = _build_world(
        apt_root, snapd, fs, user_home, tmp_path,
    )
    env = {
        "KARMEL_HELPER_TEST_SNAPD": str(snapd.socket),
        "KARMEL_HELPER_TEST_FLATPAK": str(fp_state),
        "KARMEL_HELPER_TEST_HOME": str(user_home),
        "KARMEL_HELPER_TEST_TOOLS": str(tools),
        "KARMEL_HELPER_TEST_CANCEL_WAIT": "0.02",
        "XDG_DATA_HOME": str(user_home / ".local/share"),
        "HOME": str(user_home),
    }
    sent = False

    def on_event(send, event):
        nonlocal sent
        if not sent and event.get("event") == "step" and event.get("name") == "remove":
            sent = True
            send(b'{"cancel": true}\n')

    res = run_helper(root, "remove", stdin=plan_json(plan), env=env, on_event=on_event)

    assert res.code == Exit.OK
    assert res.result["status"] == "done"
    assert res.result["stopped_after"] >= 1
    assert not any(i.name == "vlc" for i in AptBackend(root).list_items())
    assert app_file.exists()
    assert root_opt.exists()
    assert user_data_dir.exists()


def test_multi_plan_validation_rejects_malformed_targets():
    base = {
        "version": 1, "action": "remove", "source": "multi", "mode": "remove",
        "items": ["vlc", "spotify"], "mark_explicit": [],
        "fingerprint": "0" * 64, "old_revisions": [], "steps": [],
        "targets": [["apt", "vlc", False], ["snap", "spotify", False]],
    }
    assert parse_plan(json.dumps(base).encode(), "remove").source == "multi"

    for bad in [
        {**base, "targets": [["apt", "vlc", False]]},  # only 1 target
        {**base, "targets": [["apt", "vlc", False], ["apt", "vlc", False]], "items": ["vlc", "vlc"]},
        {**base, "targets": [["apt", "vlc", True], ["snap", "spotify", False]]},
        {**base, "targets": [["snap", "spotify", False], ["apt", "vlc", False]]},  # mismatched order
        {**base, "old_revisions": [["other", "1"]], "steps": ["old_snap_revisions"],
         "targets": [["apt", "vlc", False], ["apt", "htop", False]], "items": ["vlc", "htop"]},
    ]:
        with pytest.raises(PlanRejected):
            parse_plan(json.dumps(bad).encode(), "remove")


def test_batch_removes_co_selected_snap_consumer_before_provider_and_flatpak_app_before_runtime(
    apt_root, snapd, tmp_path,
):
    root = apt_root.build()
    snapd.add_snap("gnome-platform")
    snapd.add_snap("calc")
    snapd.connect("calc", "content", slot_snap="gnome-platform")
    snapd.start()

    fp_state = tmp_path / "flatpak.json"
    fp_state.write_text(json.dumps({"installations": [
        {"per_user": False, "refs": [_fp_runtime().spec(), _fp_app("org.example.One").spec()]},
    ]}))

    snap_b = SnapBackend(snapd.socket)
    fp_b = FlatpakBackend(lambda: state_providers(fp_state)[0]())
    # Deliberately select provider/runtime BEFORE consumer/app
    selected = [
        next(i for i in snap_b.list_items() if i.name == "gnome-platform"),
        next(i for i in snap_b.list_items() if i.name == "calc"),
        next(i for i in fp_b.list_items() if i.name == "org.freedesktop.Platform"),
        next(i for i in fp_b.list_items() if i.name == "org.example.One"),
    ]
    preview = plan_removal({Source.SNAP: snap_b, Source.FLATPAK: fp_b}, selected, RemovalMode.REMOVE, machine=MachineFacts())
    assert not preview.refused
    plan = plan_from_preview(preview)
    env = {"KARMEL_HELPER_TEST_SNAPD": str(snapd.socket), "KARMEL_HELPER_TEST_FLATPAK": str(fp_state)}

    res = run_helper(root, "remove", stdin=plan_json(plan), env=env)
    assert res.code == Exit.OK, res.stderr
    assert snapd.posts[:2] == [
        ("/v2/snaps/calc", {"action": "remove"}),
        ("/v2/snaps/gnome-platform", {"action": "remove"}),
    ]
    assert json.loads(fp_state.read_text())["installations"][0]["refs"] == []
