"""The Left-behind Entries Cleanup Step in the Removal Preview (any Source)."""

from pathlib import Path

from karmel.backends.base import SourceBackend
from karmel.core.model import CleanupKind, InstalledItem, RemovalMode, Simulation, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


class Backend(SourceBackend):
    def __init__(self, source):
        self.source = source

    def is_available(self):
        return True

    def list_items(self, progress=None, cancelled=None):
        return []

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None):
        return Simulation()

    def execute(self, item): ...


def plan(fs, source=Source.SNAP, **kw):
    item = InstalledItem("thing", "1", source, 0, True)
    return plan_removal(Backend(source), item, RemovalMode.REMOVE, machine=MachineFacts(),
                        system_root=fs.root, home=fs.home, **kw)


def left_behind(preview):
    return next(s for s in preview.cleanup_steps if s.kind is CleanupKind.LEFT_BEHIND)


def test_the_step_lists_each_entry_with_what_is_missing_and_is_ticked(fs):
    fs.symlink("etc/systemd/system/multi-user.target.wants/gone.service", "/usr/lib/systemd/system/gone.service")
    fs.launcher("~/.config/autostart/mine.desktop", exec_="/gone/prog")
    fs.file("~/.config/mimeapps.list", b"[Added Associations]\na/b=gone.desktop;\n")

    step = left_behind(plan(fs))

    assert [(e.name, e.detail) for e in step.entries] == [
        (str(fs.root / "etc/systemd/system/multi-user.target.wants/gone.service"), "Service link"),
        (str(fs.home / ".config/autostart/mine.desktop"), "Autostart entry"),
        (str(fs.home / ".config/mimeapps.list"), "File association: a/b: gone.desktop"),
    ]
    assert step.ticked and not step.skipped


def test_the_step_is_there_for_every_source_even_when_empty(fs):
    for source in Source:
        assert left_behind(plan(fs, source)).entries == ()


def test_masks_and_package_owned_links_are_not_in_the_step(fs):
    fs.symlink("etc/systemd/system/sudo.service", "/dev/null")
    fs.symlink("etc/systemd/system/a.target.wants/owned.service", "/usr/lib/x")
    fs.dpkg_owns("/etc/systemd/system/a.target.wants/owned.service")

    assert left_behind(plan(fs)).entries == ()


def test_without_a_system_root_there_is_no_step(fs):
    item = InstalledItem("thing", "1", Source.SNAP, 0, True)

    p = plan_removal(Backend(Source.SNAP), item, RemovalMode.REMOVE, machine=MachineFacts())

    assert p.cleanup_steps == ()


def test_the_preview_lists_entries_this_removal_will_leave_dangling_beside_the_ones_dangling_now(apt_root, tmp_path):
    from karmel.backends.apt import AptBackend

    apt_root.add_installed("app")
    apt_root.add_files("app", {"/usr/bin/app": ("x", 0o755)})
    apt_root.add_installed("other")
    apt_root.add_files("other", {"/usr/bin/other": ("x", 0o755)})
    root, home = apt_root.build(), tmp_path / "home"
    autostart = home / ".config/autostart"
    autostart.mkdir(parents=True)
    for name, program in (("mine", "/usr/bin/app"), ("fine", "/usr/bin/other"), ("old", "/opt/gone/prog")):
        (autostart / f"{name}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName=X\nExec={program}\n")
    backend = AptBackend(root)
    item = next(i for i in backend.list_items() if i.name == "app")

    preview = plan_removal(backend, item, RemovalMode.REMOVE, machine=MachineFacts(), system_root=root, home=home)

    step = left_behind(preview)
    assert [(Path(e.name).name, e.detail) for e in step.entries] == [
        ("mine.desktop", "Autostart entry (will be left dangling by this Removal)"),
        ("old.desktop", "Autostart entry")]
