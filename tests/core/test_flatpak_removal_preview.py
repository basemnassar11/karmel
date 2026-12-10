"""Flatpak Removal Preview through the core API, on the real backend over fake libflatpak."""

from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from tests.support.fake_flatpak import (
    EXTENSION_METADATA, RUNTIME_METADATA, FakeInstallation, FakeRef, FakeRemote,
)

PLATFORM = "org.freedesktop.Platform"


def app(name, runtime=PLATFORM, size=1000):
    meta = f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n"
    return FakeRef(name=name, metadata=meta, size=size)


def runtime(name=PLATFORM, branch="24.08", size=5000):
    return FakeRef(kind="runtime", name=name, branch=branch, size=size, metadata=RUNTIME_METADATA)


def extension(name=f"{PLATFORM}.GL.default", branch="24.08", size=300):
    return FakeRef(kind="runtime", name=name, branch=branch, size=size, metadata=EXTENSION_METADATA)


def install(*refs, per_user=False, path=None):
    return FakeInstallation(refs, {"flathub": FakeRemote()}, per_user=per_user, path=path)


def preview(installations, name, mode=RemovalMode.REMOVE, **kw):
    backend = FlatpakBackend(lambda: installations)
    item = next(i for i in backend.list_items() if i.name == name)
    return plan_removal(backend, item, mode, machine=MachineFacts(), **kw)


def names(items):
    return sorted(i.name for i in items)


def test_a_runtime_still_used_by_apps_is_refused_naming_them():
    system = install(app("a.One"), app("a.Two"), app("a.Other", runtime="org.gnome.Platform"),
                     runtime(), runtime("org.gnome.Platform"))

    p = preview([system], PLATFORM)

    assert p.refused
    assert names(p.in_use_by) == ["a.One", "a.Two"]


def test_a_runtime_no_app_uses_can_be_removed():
    p = preview([install(app("a.Other", runtime="org.gnome.Platform"), runtime(),
                         runtime("org.gnome.Platform"))], PLATFORM)

    assert not p.refused
    assert p.in_use_by == ()


def test_only_apps_in_the_same_installation_count_as_users():
    system = install(runtime())
    user = install(app("a.UserApp"), runtime(), per_user=True)

    assert not preview([system, user], PLATFORM).refused


def test_an_app_is_never_in_use():
    assert not preview([install(app("a.One"), runtime())], "a.One").refused


def test_an_extension_of_a_runtime_an_app_uses_is_refused_naming_the_app():
    system = install(app("a.One"), runtime(), extension())

    p = preview([system], f"{PLATFORM}.GL.default")

    assert names(p.in_use_by) == ["a.One"]


def test_removing_an_app_offers_the_runtimes_nothing_else_uses_as_a_cleanup_step():
    system = install(app("a.One"), app("a.Two", runtime="org.gnome.Platform"),
                     runtime(size=5000), extension(size=300),
                     runtime("org.gnome.Platform", size=7000))

    p = preview([system], "a.One")

    (step,) = p.cleanup_steps
    assert step.kind is CleanupKind.UNUSED_RUNTIMES
    assert sorted(e.name for e in step.entries) == [PLATFORM, f"{PLATFORM}.GL.default"]
    assert step.size == 5300
    assert step.ticked


def test_a_runtime_another_app_still_uses_is_not_in_the_cleanup_step():
    system = install(app("a.One"), app("a.Two"), runtime())

    (step,) = preview([system], "a.One").cleanup_steps
    assert step.entries == ()


def test_the_cleanup_step_stays_in_the_installation_of_the_removed_app():
    system = install(app("a.SysApp"), runtime("org.gnome.Platform"))
    user = install(app("a.UserApp"), runtime(), per_user=True)

    sys_step, = preview([system, user], "a.SysApp").cleanup_steps
    user_step, = preview([system, user], "a.UserApp").cleanup_steps

    assert [e.name for e in sys_step.entries] == ["org.gnome.Platform"]
    assert [e.name for e in user_step.entries] == [PLATFORM]


def test_runtimes_that_were_already_unused_are_listed_too():
    system = install(app("a.One"), runtime(), runtime("org.gnome.Platform"))

    step, = preview([system], "a.One").cleanup_steps

    assert sorted(e.name for e in step.entries) == ["org.freedesktop.Platform", "org.gnome.Platform"]


def test_app_data_appears_only_as_leftover_user_data(fs):
    fs.file("~/.var/app/a.One/config/x", b"12345")
    system = install(app("a.One"), runtime())

    p = preview([system], "a.One", RemovalMode.REMOVE_COMPLETELY, home=fs.home)

    assert [(e.path, e.size, e.ticked) for e in p.leftover_user_data] == [
        (fs.home / ".var/app/a.One", 5, True)]
    everything = [p.orphaned_dependencies, p.dependent_items, p.in_use_by,
                  []]
    assert not any("a.One" in names(group) for group in everything)


GNOME = "org.gnome.Platform"
GL = f"{PLATFORM}.GL"


def gnome_runtime():
    """A runtime that names the GL extension point itself, so its apps use GL.default."""
    return FakeRef(kind="runtime", name=GNOME, branch="47", size=7000,
                   metadata=f"[Runtime]\nname={GNOME}\n\n[Extension {GL}]\nsubdirectories=true\n")


def gl_default(parent_branch="24.08"):
    return FakeRef(kind="runtime", name=f"{GL}.default", branch=parent_branch, size=300,
                   metadata=EXTENSION_METADATA)


def gnome_app(name="a.Gnome"):
    return FakeRef(name=name, metadata=f"[Application]\nname={name}\nruntime={GNOME}/x86_64/47\n")


def test_an_extension_is_in_use_even_when_the_runtime_it_extends_is_not_installed():
    # GL.default says it extends org.freedesktop.Platform, which a GNOME app never installs.
    system = install(gnome_app(), gnome_runtime(), gl_default())

    p = preview([system], f"{GL}.default")

    assert p.refused
    assert names(p.in_use_by) == ["a.Gnome"]


def test_that_extension_is_not_offered_as_unused_while_the_app_stays():
    system = install(gnome_app("a.Gnome"), gnome_app("a.Other"), gnome_runtime(), gl_default())

    (step,) = preview([system], "a.Other").cleanup_steps

    assert step.entries == ()


def test_an_extension_of_an_extension_is_followed():
    inner = FakeRef(kind="runtime", name=f"{GL}.default.Inner", branch="24.08",
                    metadata="[Runtime]\nname=inner\n\n[ExtensionOf]\nref=runtime/none/x86_64/1\n")
    outer = FakeRef(kind="runtime", name=f"{GL}.default", branch="24.08",
                    metadata=f"[Runtime]\nname=outer\n\n[Extension {GL}.default.Inner]\n")
    system = install(gnome_app(), gnome_runtime(), outer, inner)

    assert names(preview([system], f"{GL}.default.Inner").in_use_by) == ["a.Gnome"]


def test_an_extension_no_app_reaches_can_be_removed():
    plain = FakeRef(kind="runtime", name=GNOME, branch="47", metadata=f"[Runtime]\nname={GNOME}\n")
    system = install(gnome_app(), plain, gl_default())  # the runtime names no GL extension point

    assert not preview([system], f"{GL}.default").refused
