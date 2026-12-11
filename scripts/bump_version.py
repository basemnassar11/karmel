#!/usr/bin/python3
"""Bump Karmel's version in pyproject.toml and debian/changelog.

    python3 scripts/bump_version.py              # patch bump (0.1.0 -> 0.1.1)
    python3 scripts/bump_version.py minor        # minor bump (0.1.0 -> 0.2.0)
    python3 scripts/bump_version.py major        # major bump (0.1.0 -> 1.0.0)
    python3 scripts/bump_version.py 0.2.0        # set an explicit higher version
    python3 scripts/bump_version.py -m "Fix X"   # changelog entry (repeatable)

Prints the new version to stdout.
"""

import argparse
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
import re

REPO = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
PYPROJECT_VERSION = re.compile(r'^(version\s*=\s*")([^"]+)(")', re.MULTILINE)
DEFAULT_MAINTAINER = "Basem Nassar <basemnassar11@users.noreply.github.com>"


def parse_semver(version: str) -> tuple[int, int, int]:
    match = SEMVER.match(version.strip())
    if not match:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {version!r}")
    return int(match[1]), int(match[2]), int(match[3])


def current_version(root: Path = REPO) -> str:
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    match = PYPROJECT_VERSION.search(text)
    if not match:
        raise ValueError("pyproject.toml has no version = \"...\" line")
    return match[2]


def next_version(current: str, bump: str) -> str:
    major, minor, patch = parse_semver(current)
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "major":
        return f"{major + 1}.0.0"
    target = parse_semver(bump)
    if target <= (major, minor, patch):
        raise ValueError(f"new version {bump} must be greater than {current}")
    return f"{target[0]}.{target[1]}.{target[2]}"


def default_maintainer(root: Path = REPO) -> str:
    control = root / "debian/control"
    if control.is_file():
        match = re.search(r"^Maintainer:\s*(.+)$", control.read_text(encoding="utf-8"), re.MULTILINE)
        if match:
            return match[1].strip()
    return DEFAULT_MAINTAINER


def update_pyproject(root: Path, new_version: str) -> None:
    path = root / "pyproject.toml"
    text = path.read_text(encoding="utf-8")
    updated, count = PYPROJECT_VERSION.subn(rf"\g<1>{new_version}\g<3>", text, count=1)
    if count != 1:
        raise ValueError("pyproject.toml has no version = \"...\" line")
    path.write_text(updated, encoding="utf-8")


def prepend_changelog(
    root: Path,
    new_version: str,
    messages: list[str] | None = None,
    maintainer: str | None = None,
    now: datetime | None = None,
) -> None:
    path = root / "debian/changelog"
    existing = path.read_text(encoding="utf-8")
    bullets = [m.strip() for m in (messages or []) if m.strip()] or [f"Release {new_version}."]
    stamp = format_datetime(now or datetime.now(timezone.utc))
    who = maintainer or default_maintainer(root)
    lines = [f"karmel ({new_version}) noble; urgency=medium", ""]
    lines.extend(f"  * {bullet}" for bullet in bullets)
    lines.extend(["", f" -- {who}  {stamp}", ""])
    entry = "\n".join(lines)
    path.write_text(f"{entry}\n{existing.lstrip()}", encoding="utf-8")


def bump_version(
    root: Path = REPO,
    bump: str = "patch",
    messages: list[str] | None = None,
    maintainer: str | None = None,
    now: datetime | None = None,
) -> str:
    new_ver = next_version(current_version(root), bump)
    update_pyproject(root, new_ver)
    prepend_changelog(root, new_ver, messages=messages, maintainer=maintainer, now=now)
    return new_ver


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bump Karmel's version in pyproject.toml and debian/changelog.")
    parser.add_argument("bump", nargs="?", default="patch", help="patch, minor, major, or explicit X.Y.Z")
    parser.add_argument("-m", "--message", action="append", default=[], help="Changelog bullet (repeatable)")
    parser.add_argument("--maintainer", default=None, help="Maintainer 'Name <email>' for debian/changelog")
    parser.add_argument("--root", type=Path, default=REPO, help="Repository root")
    args = parser.parse_args(argv)
    print(bump_version(args.root, args.bump, messages=args.message, maintainer=args.maintainer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
