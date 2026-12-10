#!/usr/bin/python3
"""Render karmel/core/trust.py's RULES table as docs/trust-rating.md.

    python3 scripts/trust_doc.py            # rewrite docs/trust-rating.md
    python3 scripts/trust_doc.py --check    # exit 1 if the page is out of date

tests/test_packaging.py runs the same check, so the page cannot drift from the rules.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "docs/trust-rating.md"
sys.path.insert(0, str(REPO))

from karmel.core.trust import RULES, TrustLevel  # noqa: E402

NAMES = {TrustLevel.TRUSTED: "Trusted", TrustLevel.LIKELY_SAFE: "Likely safe",
         TrustLevel.UNVERIFIED: "Unverified", TrustLevel.RISKY: "Risky"}


class Fact:
    """Stands in for an item when a rule's Evidence names facts of it: every attribute is
    another Fact, and each one prints as its own name, e.g. <file_facts.path>."""

    def __init__(self, name="item"):
        self._name = name

    def __getattr__(self, attr):
        return Fact(attr if self._name == "item" else f"{self._name}.{attr}")

    def __str__(self):
        return f"<{self._name}>"

    __format__ = lambda self, spec: str(self)  # noqa: E731
    __iter__ = lambda self: iter([str(self)])  # noqa: E731
    __len__ = lambda self: 1  # noqa: E731
    __getitem__ = lambda self, key: [str(self)]  # noqa: E731


def evidence_text(rule) -> str:
    text = rule.evidence(Fact()) if callable(rule.evidence) else rule.evidence
    return text.replace("|", "\\|")


def render() -> str:
    rows = "\n".join(f"| {NAMES[r.highest_level]} | {evidence_text(r)} |" for r in RULES)
    return f"""# How the Trust Rating is computed

Generated from the rules table in `karmel/core/trust.py` by `python3 scripts/trust_doc.py`; do not edit by hand.

Every rule below that applies to an item is shown to the user as **Evidence**, and the item's rating is the **lowest** of the levels those rules allow. The column "Highest level" is the highest rating that rule permits, so a rule never raises a rating, it only caps it. An item no rule applies to is Unverified. Text in angle brackets, like `<file_facts.path>`, is a fact filled in for the item at hand. The rules read facts the Source backends already collected; nothing leaves the machine, and the rating is a heuristic about provenance and integrity, not a malware scan.

The shipped-privilege rows (setuid program, root service, autostart entry) appear twice: the Trusted row applies to items the Ubuntu archive ships, the Likely safe row to everything else.

Levels, best first: Trusted, Likely safe, Unverified, Risky.

| Highest level | Evidence shown when the rule applies |
|---|---|
{rows}
"""


if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(0 if PAGE.read_text() == render() else 1)
    PAGE.write_text(render())
