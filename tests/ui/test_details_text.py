from datetime import datetime, timezone

import pytest

from karmel.core.browse import SortKey
from karmel.core.model import InstalledItem, Source
from karmel.ui.details_text import details, sort_label


def item(**kw):
    base = dict(name="htop", version="3.3.0-4", source=Source.APT, installed_size=400 * 1024,
                explicitly_installed=True, description="Interactive process viewer",
                installed_or_updated=datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc))
    return InstalledItem(**{**base, **kw})


def test_details_lists_every_fact_with_the_date_labelled_installed_or_updated():
    rows = dict(details(item()))

    assert rows["Name"] == "htop"
    assert rows["Version"] == "3.3.0-4"
    assert rows["Source"] == "APT"
    assert rows["Size"] == "409.6 kB"
    assert "Mar 2025" in rows["Installed or updated"]
    assert rows["Description"] == "Interactive process viewer"
    assert rows["Explicitly installed"] == "Yes"


@pytest.mark.parametrize("source", list(Source))
def test_date_label_is_the_same_for_every_source(source):
    assert "Installed or updated" in dict(details(item(source=source)))


def test_unknown_date_and_dependency_are_stated():
    rows = dict(details(item(installed_or_updated=None, explicitly_installed=False)))

    assert rows["Installed or updated"] == "Unknown"
    assert rows["Explicitly installed"] == "No, installed as a dependency"


def test_sort_options_use_the_same_date_label():
    assert [sort_label(k) for k in SortKey] == ["Name", "Size", "Installed or updated"]
