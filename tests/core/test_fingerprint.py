from dataclasses import replace
from datetime import datetime, timezone

from karmel.core.fingerprint import fingerprint
from karmel.core.model import FlatpakFacts, FlatpakKind, InstalledItem, RemovalMode, Simulation, Source


def apt(name, version="1.0"):
    return InstalledItem(name, version, Source.APT, 0, True)


def sim(**kw):
    return Simulation(**kw)


def test_the_same_removal_has_the_same_fingerprint():
    a = sim(orphaned_dependencies=(apt("x"), apt("y")), space_freed=5)
    b = sim(orphaned_dependencies=(apt("y"), apt("x")), space_freed=5)

    assert fingerprint(apt("app"), RemovalMode.REMOVE, a) == fingerprint(apt("app"), RemovalMode.REMOVE, b)


def test_it_is_a_sha256_hex_digest():
    digest = fingerprint(apt("app"), RemovalMode.REMOVE, sim())

    assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")


def test_each_part_of_the_package_set_changes_it():
    base = fingerprint(apt("app"), RemovalMode.REMOVE, sim())
    changed = [
        fingerprint(apt("app", "2.0"), RemovalMode.REMOVE, sim()),  # version
        fingerprint(apt("app"), RemovalMode.REMOVE_COMPLETELY, sim()),  # mode
        fingerprint(apt("app"), RemovalMode.REMOVE, sim(orphaned_dependencies=(apt("x"),))),
        fingerprint(apt("app"), RemovalMode.REMOVE, sim(dependent_items=(apt("x"),))),
        fingerprint(apt("app"), RemovalMode.REMOVE, sim(kept_dependencies=(apt("x"),))),
        fingerprint(apt("app"), RemovalMode.REMOVE, sim(orphaned_dependencies=(apt("x", "2"),))),
        fingerprint(apt("app"), RemovalMode.REMOVE, sim(space_freed=50 * 1024 * 1024)),  # size class
    ]

    assert len({base, *changed}) == len(changed) + 1


def test_a_small_size_difference_inside_one_size_class_does_not_matter():
    a = fingerprint(apt("app"), RemovalMode.REMOVE, sim(space_freed=1024 * 1024 * 10))
    b = fingerprint(apt("app"), RemovalMode.REMOVE, sim(space_freed=1024 * 1024 * 11))

    assert a == b


def test_one_item_and_a_one_item_batch_have_the_same_shape():
    assert fingerprint(apt("app"), RemovalMode.REMOVE, sim()) == fingerprint(
        [apt("app")], RemovalMode.REMOVE, sim())


def test_appstream_display_name_and_summary_do_not_change_a_flatpaks_fingerprint():
    facts = FlatpakFacts("app/org.example.App/x86_64/stable", FlatpakKind.APP, False, "flathub")
    bare = InstalledItem("org.example.App", "1.0", Source.FLATPAK, 0, True, flatpak=facts)
    named = replace(
        bare, display_name="Friendly Name", description="A summary",
        installed_date=datetime(2025, 4, 5, tzinfo=timezone.utc), icon="/local/icon.png")

    assert fingerprint(bare, RemovalMode.REMOVE, sim()) == fingerprint(
        named, RemovalMode.REMOVE, sim())


def test_a_system_and_user_flatpak_of_one_ref_have_different_fingerprints():
    facts = FlatpakFacts(
        "app/org.example.App/x86_64/stable", FlatpakKind.APP, False, "flathub")
    system = InstalledItem("org.example.App", "1.0", Source.FLATPAK, 0, True, flatpak=facts)
    user = replace(system, flatpak=replace(facts, per_user=True))

    assert fingerprint(system, RemovalMode.REMOVE, sim()) != fingerprint(
        user, RemovalMode.REMOVE, sim())
