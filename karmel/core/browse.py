"""Search, filter and sort the inventory (no GUI, no I/O)."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from karmel.core.model import InstalledItem, Source, TrustRating

_UNKNOWN_DATE = datetime.min.replace(tzinfo=timezone.utc)


class SortKey(enum.Enum):
    NAME = "name"
    SIZE = "size"
    DATE = "installed or updated"


@dataclass(frozen=True)
class View:
    text: str = ""
    source: Source | None = None
    trust: TrustRating | None = None
    sort: SortKey = SortKey.NAME
    descending: bool = False


def _utc(when: datetime | None) -> datetime:
    if when is None:
        return _UNKNOWN_DATE
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def ratings_available(items: Iterable[InstalledItem]) -> bool:
    """The Trust Rating filter is inactive until some item has a rating."""
    return any(i.trust_rating is not None for i in items)


_SEARCH_EQUIV = str.maketrans({
    "\u06cc": "\u064a",  # Persian Farsi Yeh -> Arabic Yeh
    "\u06a9": "\u0643",  # Persian Keheh -> Arabic Kaf
})


def _search_fold(text: str) -> str:
    """Fold case and Arabic/Persian Yeh/Kaf variants for search without stripping ZWNJ."""
    return text.casefold().translate(_SEARCH_EQUIV)


def browse(items: Iterable[InstalledItem], view: View) -> list[InstalledItem]:
    words = _search_fold(view.text).split()
    kept = [
        i for i in items
        if (view.source is None or i.source is view.source)
        and (view.trust is None or i.trust_rating is view.trust)
        and all(w in _search_fold(f"{i.name} {i.display_name} {i.description}") for w in words)
    ]
    keys = {
        SortKey.NAME: lambda i: (i.display_name or i.name).casefold(),
        SortKey.SIZE: lambda i: i.installed_size,
        SortKey.DATE: lambda i: _utc(i.installed_date),
    }
    return sorted(kept, key=keys[view.sort], reverse=view.descending)
