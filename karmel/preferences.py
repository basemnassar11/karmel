"""The user's persisted preferences (a small JSON file in the user's config dir)."""

from __future__ import annotations

import json
import os
from pathlib import Path


def default_path() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config) / "karmel" / "preferences.json"


class Preferences:
    """Extra folders to scan for AppImages. Saved on every change."""

    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else default_path()
        self._folders: list[Path] = []
        try:
            data = json.loads(self._path.read_text())
            self._folders = [Path(f) for f in data["appimage_folders"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass  # no file yet, or unreadable: start empty

    @property
    def appimage_folders(self) -> list[Path]:
        return list(self._folders)

    def add_appimage_folder(self, folder: str | Path) -> None:
        folder = Path(folder).expanduser()
        if folder not in self._folders:
            self._folders.append(folder)
            self._save()

    def remove_appimage_folder(self, folder: str | Path) -> None:
        folder = Path(folder).expanduser()
        if folder in self._folders:
            self._folders.remove(folder)
            self._save()

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"appimage_folders": [str(f) for f in self._folders]}))
        tmp.replace(self._path)
