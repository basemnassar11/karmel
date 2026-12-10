from karmel.core.model import Source
from karmel.ui.row_text import unavailable_notice


def test_no_notice_when_every_source_is_available():
    assert unavailable_notice([]) == ""


def test_notice_names_each_unavailable_source():
    assert unavailable_notice([Source.SNAP]) == "Snap is unavailable"
    assert unavailable_notice([Source.SNAP, Source.FLATPAK]) == "Snap, Flatpak are unavailable"
