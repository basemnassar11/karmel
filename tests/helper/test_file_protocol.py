"""The plan for an AppImage or Manual Install Removal: what the window sends, what the helper accepts."""

import json

import pytest

from karmel.backends.appimage import AppImageBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.helper.protocol import PlanRejected, parse_plan, plan_from_preview
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


def preview_of(backend, name):
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, RemovalMode.REMOVE, machine=MachineFacts())


@pytest.fixture
def appimage_preview(fs):
    app = fs.appimage("~/Applications/Krita.AppImage")
    fs.launcher("~/.local/share/applications/krita.desktop", exec_=str(app))
    return preview_of(AppImageBackend(fs.home, root=fs.root), "Krita")


def test_an_appimage_plan_names_the_file_and_the_ticked_launchers(appimage_preview, fs):
    plan = plan_from_preview(appimage_preview)

    assert (plan.source, plan.items) == ("appimage", (str(fs.home / "Applications/Krita.AppImage"),))
    assert plan.cleanup_files == (str(fs.home / ".local/share/applications/krita.desktop"),)


def test_unticking_the_launcher_step_leaves_its_files_out_of_the_plan(appimage_preview):
    plan = plan_from_preview(appimage_preview, ticked_steps=())

    assert plan.cleanup_files == ()


def test_a_manual_install_plan_names_the_opt_directory(fs):
    fs.file("/opt/acme/bin/acme")

    plan = plan_from_preview(preview_of(ManualInstallBackend(fs.root, fs.home), "acme"))

    assert (plan.source, plan.items) == ("manual", (str(fs.root / "opt/acme"),))


def test_a_file_plan_round_trips_through_the_helpers_parser(appimage_preview):
    plan = plan_from_preview(appimage_preview, user_data=[])

    parsed = parse_plan(json.dumps(plan.to_dict()).encode(), "remove")

    assert parsed == plan


def plan_dict(appimage_preview, **changes):
    return {**plan_from_preview(appimage_preview).to_dict(), **changes}


def parse(data):
    return parse_plan(json.dumps(data).encode(), "remove")


@pytest.mark.parametrize("changes", [
    {"items": []},
    {"items": ["/a", "/b"]},
    {"items": ["relative/path"]},
    {"items": ["/home/u/../../etc/passwd"]},  # not normalised
    {"items": ["/home/u/Applications/"]},
    {"items": ["/a\0b"]},
    {"items": [5]},
    {"mark_explicit": ["lib"]},
    {"cleanup_files": "x"},
    {"cleanup_files": [1]},
    {"cleanup_files": ["relative"]},
    {"cleanup_files": ["/a/b", "/a/b"]},
    {"cleanup_files": ["/a"] * 101},
    {"source": "snap"},
])
def test_a_malformed_file_plan_is_rejected(appimage_preview, changes):
    with pytest.raises(PlanRejected):
        parse(plan_dict(appimage_preview, **changes))


def test_an_apt_plan_cannot_carry_files(appimage_preview):
    data = {**plan_dict(appimage_preview), "source": "apt", "items": ["app"]}

    with pytest.raises(PlanRejected):
        parse(data)  # cleanup_files present


def test_a_repair_plan_cannot_carry_files():
    data = {"version": 1, "action": "repair", "source": "apt", "mode": "remove", "items": [],
            "mark_explicit": [], "fingerprint": "0" * 64, "cleanup_files": ["/etc/passwd"]}

    with pytest.raises(PlanRejected):
        parse(data)


