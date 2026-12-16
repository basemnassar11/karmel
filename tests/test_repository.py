"""The repository as people see it on GitHub: its licence text, its name and its tracked agent skills. Seam: the files git tracks."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_the_repository_ships_the_gpl_3_licence_text():
    text = (REPO / "LICENSE").read_text()
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Version 3, 29 June 2007" in text


def test_no_tracked_file_still_names_the_repository_by_its_old_name():
    old_name = b"ubuntu-pm-" + b"karmel"  # split, so this file does not match itself
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True,
                             capture_output=True).stdout.decode().split("\0")
    stale = [f for f in tracked if f and (REPO / f).is_file() and old_name in (REPO / f).read_bytes()]
    assert stale == []


def test_each_tracked_skill_is_a_claude_link_to_its_agents_folder():
    tracked = subprocess.run(["git", "ls-files", "-z", "--", ".claude/skills"], cwd=REPO, check=True,
                             capture_output=True).stdout.decode().split("\0")
    links = [REPO / f for f in tracked if f]
    assert links, "expected at least one tracked skill (feature-scout)"
    for link in links:
        name = link.name
        assert link.is_symlink(), f"{link} must be a symlink, not a folder"
        assert str(link.readlink()) == f"../../.agents/skills/{name}"
        skill = (link / "SKILL.md").read_text()
        assert f"\nname: {name}\n" in skill.split("---")[1], f"{name}: frontmatter name must match the folder"
