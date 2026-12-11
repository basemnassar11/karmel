"""The shipped code, above all the root helper, has no way into the tests tree (spec #15 > Testing)."""

import ast
from pathlib import Path

KARMEL = Path(__file__).resolve().parents[1] / "karmel"


def modules():
    return [(p, ast.parse(p.read_text())) for p in KARMEL.rglob("*.py")]


def test_nothing_in_karmel_imports_from_the_tests_tree():
    offenders = [f"{p.relative_to(KARMEL)}:{n.lineno}" for p, tree in modules() for n in ast.walk(tree)
                 if (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "tests")
                 or (isinstance(n, ast.Import) and any(a.name.split(".")[0] == "tests" for a in n.names))]

    assert offenders == []


def test_the_helper_does_not_branch_on_being_the_test_system():
    offenders = [f"{p.relative_to(KARMEL)}:{n.lineno}" for p, tree in modules()
                 if p.parent.name == "helper" and p.name != "apt_system.py" for n in ast.walk(tree)
                 if isinstance(n, ast.Name) and n.id == "FixtureSystem"
                 and p.name != "main.py"]  # main.py alone picks which system to build

    assert offenders == []
