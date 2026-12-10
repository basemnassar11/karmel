"""Read .desktop launcher files (the [Desktop Entry] group only)."""

from __future__ import annotations

import shlex
from pathlib import Path


def read_entry(desktop_file: Path) -> dict[str, str] | None:
    """The [Desktop Entry] keys, or None if the file is unreadable."""
    try:
        text = desktop_file.read_text(errors="replace")
    except OSError:
        return None
    entry: dict[str, str] = {}
    in_entry = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_entry = line == "[Desktop Entry]"
        elif in_entry and "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            entry.setdefault(key.strip(), value.strip())
    return entry


def is_visible(entry: dict[str, str]) -> bool:
    """A launcher is visible unless it sets NoDisplay or Hidden."""
    return all(entry.get(k, "").lower() != "true" for k in ("NoDisplay", "Hidden"))


def is_visible_launcher(desktop_file: Path) -> bool:
    entry = read_entry(desktop_file)
    return entry is not None and is_visible(entry)


def exec_program(entry: dict[str, str]) -> str | None:
    """The program an Exec line starts, skipping an `env VAR=x` prefix."""
    try:
        words = shlex.split(entry.get("Exec", ""))
    except ValueError:
        return None
    if words[:1] == ["env"]:
        words = words[1:]
    while words and "=" in words[0] and not words[0].startswith("/"):
        words = words[1:]
    return words[0] if words else None
