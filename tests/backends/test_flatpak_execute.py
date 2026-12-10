"""Flatpak Removal through libflatpak transactions, on the real backend over fake libflatpak."""

import pytest

from karmel.backends.flatpak import FlatpakBackend, FlatpakFailed, PreviewChanged
from tests.support.fake_flatpak import (
    RUNTIME_METADATA, FakeInstallation, FakeRef, FakeRemote, FakeTransaction,
)

PLATFORM = "org.freedesktop.Platform"


def app(name, runtime=PLATFORM):
    return FakeRef(name=name, metadata=f"[Application]\nname={name}\nruntime={runtime}/x86_64/24.08\n")


def runtime(name=PLATFORM):
    return FakeRef(kind="runtime", name=name, branch="24.08", metadata=RUNTIME_METADATA)


def install(*refs, per_user=False):
    return FakeInstallation(refs, {"flathub": FakeRemote()}, per_user=per_user)


def left(inst):
    return sorted(r.format_ref() for r in inst.list_installed_refs())


def remove(inst, name, *others, transactions=FakeTransaction):
    backend = FlatpakBackend(lambda: [*others, inst], transactions, read_catalogs=False)
    item = next(i for i in backend.list_items() if i.name == name and i.flatpak.per_user == inst.get_is_user())
    return backend.execute(item)


def test_execute_uninstalls_the_item_alone_and_leaves_its_unused_runtimes_to_the_cleanup_step():
    inst = install(app("a.One"), app("a.Two", "org.gnome.Platform"), runtime(), runtime("org.gnome.Platform"))

    removed = remove(inst, "a.One")

    assert removed == ["app/a.One/x86_64/stable"]
    assert len(left(inst)) == 3
    assert FlatpakBackend(lambda: [inst]).unused_now(per_user=False) == {f"runtime/{PLATFORM}/x86_64/24.08"}


def test_uninstall_removes_exactly_the_refs_asked_for_in_one_transaction():
    inst = install(runtime(), runtime("org.gnome.Platform"))

    removed = FlatpakBackend(lambda: [inst], FakeTransaction).uninstall(
        [f"runtime/{PLATFORM}/x86_64/24.08"], per_user=False)

    assert removed == [f"runtime/{PLATFORM}/x86_64/24.08"]
    assert left(inst) == ["runtime/org.gnome.Platform/x86_64/24.08"]


def test_only_the_installation_the_item_is_in_changes():
    system = install(app("a.One"), runtime())
    user = install(app("a.One"), runtime(), per_user=True)

    remove(user, "a.One", system)

    assert len(left(system)) == 2 and left(user) == [f"runtime/{PLATFORM}/x86_64/24.08"]


def test_it_stops_before_removing_anything_when_the_transaction_would_remove_more_than_previewed():
    inst = install(app("a.One"), app("a.Two"), runtime())

    def greedy(installation):
        transaction = FakeTransaction(installation)
        transaction.add_uninstall("app/a.Two/x86_64/stable")
        return transaction

    with pytest.raises(PreviewChanged, match="a.Two"):
        remove(inst, "a.One", transactions=greedy)

    assert len(left(inst)) == 3


def test_a_failure_part_way_says_what_did_go():
    inst = install(runtime(), runtime("org.gnome.Platform"))
    refs = [f"runtime/{PLATFORM}/x86_64/24.08", "runtime/org.gnome.Platform/x86_64/24.08"]

    def breaks_on_second(installation):
        return FakeTransaction(installation, fail_on=refs[1])

    with pytest.raises(FlatpakFailed, match="Could not remove") as raised:
        FlatpakBackend(lambda: [inst], breaks_on_second).uninstall(refs, per_user=False)

    assert raised.value.removed == [refs[0]]
    assert left(inst) == [refs[1]]
