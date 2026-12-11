from datetime import datetime, timezone
from pathlib import Path

import pytest

from karmel.core.browse import SortKey
from karmel.core.model import FileFacts, InstalledItem, Source
from karmel.ui.details_text import details, overview_facts, sort_label


def item(**kw):
    base = dict(name="htop", version="3.3.0-4", source=Source.APT, installed_size=400 * 1024,
                explicitly_installed=True, description="Interactive process viewer",
                installed_date=datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc))
    return InstalledItem(**{**base, **kw})


def test_details_lists_every_fact_with_the_date_labelled_installed_date():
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
    rows = dict(details(item(installed_date=None, explicitly_installed=False)))

    assert rows["Installed or updated"] == "Unknown"
    assert rows["Explicitly installed"] == "No, installed as a dependency"


def test_sort_options_use_the_same_date_label():
    assert [sort_label(k) for k in SortKey] == ["Name", "Size", "Installed or updated"]


def test_overview_facts_shows_not_versioned_and_shortened_location():
    home = Path("/home/tester")
    manual = item(
        name="antigravity", version="", source=Source.MANUAL,
        file_facts=FileFacts("/home/tester/.local/share/applications/antigravity.desktop", "tester"),
    )
    facts = dict(overview_facts(manual, home=home))

    assert facts["Version"] == "Not versioned"
    assert facts["Location"] == "~/.local/share/applications/antigravity.desktop"
    assert facts["Source"] == "Manual Install · Explicitly installed"
