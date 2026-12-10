"""What a Flatpak remote offers for a removed ref, and installing it through a transaction."""

import pytest

from karmel.backends.flatpak import FlatpakBackend, FlatpakFailed, PreviewChanged
from tests.support.fake_flatpak import (
    RUNTIME_METADATA, FakeInstallation, FakeRef, FakeRemote, FakeTransaction,
)

PLATFORM = "org.freedesktop.Platform"
REF = "app/org.example.Notes/x86_64/stable"
REMOVED = {"origin": "flathub", "per_user": False, "commit": "commit-1"}


def runtime():
    return FakeRef(kind="runtime", name=PLATFORM, branch="24.08", metadata=RUNTIME_METADATA)


def notes(commit="commit-2"):
    return FakeRef(commit=commit)  # org.example.Notes, on org.freedesktop.Platform/x86_64/24.08


def machine(installed=(), offered=(), per_user=False, remotes=("flathub",)):
    inst = FakeInstallation(installed, {r: FakeRemote() for r in remotes}, per_user=per_user,
                            remote_refs={"flathub": list(offered)})
    return inst, FlatpakBackend(lambda: [inst], FakeTransaction, read_catalogs=False)


def test_the_remote_offers_the_commit_it_has_now():
    _, backend = machine(offered=[notes("commit-2")])

    offer = backend.offer(REF, REMOVED)

    assert (offer.offered, offer.build, offer.where) == (True, "commit-2", "flathub")
    assert not offer.installed and not offer.problem


def test_a_ref_the_remote_dropped_is_not_offered():
    _, backend = machine(offered=[FakeRef(name="org.example.Other")])

    assert not backend.offer(REF, REMOVED).offered


def test_an_installed_ref_is_reported_installed():
    _, backend = machine(installed=[notes()], offered=[notes()])

    assert backend.offer(REF, REMOVED).installed


def test_the_other_installation_is_not_looked_at():
    _, backend = machine(installed=[notes()], offered=[notes()], per_user=True)

    assert not backend.offer(REF, {**REMOVED, "per_user": False}).installed


def test_a_remote_that_is_gone_says_so():
    _, backend = machine(remotes=())

    assert "no longer set up" in backend.offer(REF, REMOVED).problem


def test_install_adds_the_ref_and_the_runtime_it_needs():
    inst, backend = machine(offered=[notes(), runtime()])

    done = backend.install(REF, "flathub", per_user=False)

    assert sorted(done) == [REF, f"runtime/{PLATFORM}/x86_64/24.08"]
    assert {r.format_ref() for r in inst.list_installed_refs()} == set(done)


class _PlansAnApp(FakeTransaction):
    """A transaction that wants to install a different app than the one asked for."""

    def add_install(self, remote, ref, subpaths=None):
        super().add_install(remote, "app/org.example.Sneaky/x86_64/stable", subpaths)


def test_install_stops_before_changing_anything_when_a_transaction_plans_another_app():
    inst, _ = machine(offered=[notes(), FakeRef(name="org.example.Sneaky")])
    backend = FlatpakBackend(lambda: [inst], _PlansAnApp, read_catalogs=False)

    with pytest.raises(PreviewChanged, match="Sneaky"):
        backend.install(REF, "flathub", per_user=False)

    assert inst.list_installed_refs() == []


def test_a_failing_install_raises_with_libflatpaks_words():
    inst, _ = machine(offered=[notes(), runtime()])
    backend = FlatpakBackend(lambda: [inst], lambda i: FakeTransaction(i, fail_on=REF), read_catalogs=False)

    with pytest.raises(FlatpakFailed, match="Could not install"):
        backend.install(REF, "flathub", per_user=False)
