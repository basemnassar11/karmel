from karmel.core.model import InstalledItem, Source
from karmel.ui.row_text import describe


def item(**kw):
    base = dict(name="htop", version="3.3.0-4", source=Source.APT,
                installed_size=400 * 1024, explicitly_installed=True)
    return InstalledItem(**{**base, **kw})


def test_row_shows_name_version_source_size_and_explicit():
    row = describe(item())

    assert row.title == "htop"
    assert "3.3.0-4" in row.subtitle
    assert "APT" in row.subtitle
    assert "Explicitly installed" in row.subtitle
    assert row.size == "409.6\u00a0kB"  # 400 KiB in SI units, as GNOME Files shows


def test_row_says_when_an_item_is_only_a_dependency():
    row = describe(item(explicitly_installed=False))

    assert "Installed as a dependency" in row.subtitle
    assert "Explicitly installed" not in row.subtitle
