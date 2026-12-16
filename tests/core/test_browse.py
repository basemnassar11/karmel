from datetime import datetime, timezone

import pytest

from karmel.core.browse import SortKey, View, browse, ratings_available
from karmel.core.model import InstalledItem, Source, TrustRating


def day(d):
    return datetime(2025, 1, d, tzinfo=timezone.utc)


def item(name, source=Source.APT, size=100, date=None, description="", trust=None, display_name=""):
    return InstalledItem(
        name=name, version="1.0", source=source, installed_size=size,
        explicitly_installed=True, description=description, display_name=display_name,
        installed_date=date, trust_rating=trust,
    )


@pytest.fixture
def fixture_inventory():
    return [
        item("htop", Source.APT, 400, day(3), "Interactive process viewer", TrustRating.TRUSTED),
        item("firefox", Source.SNAP, 900, day(9), "Web browser", TrustRating.LIKELY_SAFE),
        item("vlc", Source.FLATPAK, 300, day(5), "Media player for the web", TrustRating.UNVERIFIED),
        item("Tool.AppImage", Source.APPIMAGE, 50, None, "", TrustRating.RISKY),
        item("Calc", Source.APT, 10, day(1), "A calculator"),
    ]


def names(items):
    return [i.name for i in items]


def test_default_view_sorts_by_name_ignoring_case(fixture_inventory):
    assert names(browse(fixture_inventory, View())) == [
        "Calc", "firefox", "htop", "Tool.AppImage", "vlc"]


def test_search_matches_name_and_description(fixture_inventory):
    assert names(browse(fixture_inventory, View(text="WEB"))) == ["firefox", "vlc"]
    assert names(browse(fixture_inventory, View(text="htop"))) == ["htop"]


def test_search_needs_every_word_somewhere_in_name_or_description(fixture_inventory):
    assert names(browse(fixture_inventory, View(text="vlc player"))) == ["vlc"]
    assert names(browse(fixture_inventory, View(text="vlc browser"))) == []


def test_filter_by_source(fixture_inventory):
    assert names(browse(fixture_inventory, View(source=Source.APT))) == ["Calc", "htop"]


def test_filter_by_trust_rating_leaves_unrated_items_out(fixture_inventory):
    assert names(browse(fixture_inventory, View(trust=TrustRating.RISKY))) == ["Tool.AppImage"]


def test_filters_and_search_combine(fixture_inventory):
    view = View(text="web", source=Source.SNAP, trust=TrustRating.LIKELY_SAFE)
    assert names(browse(fixture_inventory, view)) == ["firefox"]


def test_sort_by_size_and_reverse(fixture_inventory):
    asc = browse(fixture_inventory, View(sort=SortKey.SIZE))
    assert names(asc) == ["Calc", "Tool.AppImage", "vlc", "htop", "firefox"]
    desc = browse(fixture_inventory, View(sort=SortKey.SIZE, descending=True))
    assert names(desc) == ["firefox", "htop", "vlc", "Tool.AppImage", "Calc"]


def test_sort_by_installed_date_puts_unknown_dates_first_ascending(fixture_inventory):
    asc = browse(fixture_inventory, View(sort=SortKey.DATE))
    assert names(asc) == ["Tool.AppImage", "Calc", "htop", "vlc", "firefox"]
    desc = browse(fixture_inventory, View(sort=SortKey.DATE, descending=True))
    assert names(desc) == ["firefox", "vlc", "htop", "Calc", "Tool.AppImage"]


def test_trust_filter_is_inactive_until_ratings_exist(fixture_inventory):
    assert ratings_available(fixture_inventory) is True
    assert ratings_available([item("a"), item("b")]) is False


def test_search_matches_a_flatpaks_appstream_name_and_its_app_id():
    fp = item("org.gnome.Notes", Source.FLATPAK, display_name="Jotter")

    assert names(browse([fp], View(text="jotter"))) == ["org.gnome.Notes"]
    assert names(browse([fp], View(text="org.gnome"))) == ["org.gnome.Notes"]


def test_name_sort_uses_the_appstream_name_with_app_id_fallback():
    items = [
        item("org.zeta.App", Source.FLATPAK, display_name="Aardvark"),
        item("org.example.Notes", Source.FLATPAK),
        item("alsa", Source.APT),
    ]

    assert names(browse(items, View(sort=SortKey.NAME))) == [
        "org.zeta.App", "alsa", "org.example.Notes"]


def test_search_matches_arabic_and_persian_yeh_kaf_without_stripping_zwnj():
    items = [
        item("کتاب\u200cخوان", description="برنامه فارسی"),
        item("دليل", description="أداة عربية"),
    ]
    # Arabic keyboard Yeh (ي) and Kaf (ك) match Persian Keheh (ک) and Farsi Yeh (ی).
    assert names(browse(items, View(text="كتاب"))) == ["کتاب\u200cخوان"]
    assert names(browse(items, View(text="فارس\u064a"))) == ["کتاب\u200cخوان"]
    # ZWNJ is preserved, so searching the exact compound with ZWNJ matches.
    assert names(browse(items, View(text="کتاب\u200cخوان"))) == ["کتاب\u200cخوان"]
    assert names(browse(items, View(text="دلیل"))) == ["دليل"]
