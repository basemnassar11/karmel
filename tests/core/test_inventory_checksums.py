"""The inventory shows APT items as "Checking…" after a scan, then takes in the results."""

from karmel.backends.apt import AptBackend
from karmel.core.inventory import scan
from karmel.core.model import ChecksumCheck, TrustRating
from karmel.core.trust import rate


def test_a_scan_leaves_apt_items_checking_with_the_rating_not_yet_capped(tool_root):
    inventory = scan([AptBackend(tool_root)])

    [tool] = inventory.items
    assert tool.checksums is not None and not tool.checksums.done
    assert "Checking…" in [e.text for e in rate(tool).evidence]


def test_results_replace_the_checking_state_and_rerate_the_item(tool_root):
    inventory = scan([AptBackend(tool_root)])

    inventory.apply_checksums({"tool": ChecksumCheck(checked=2, failed=("/usr/bin/tool",))})

    [tool] = inventory.items
    assert tool.checksums.failed == ("/usr/bin/tool",)
    assert tool.trust_rating is TrustRating.RISKY


def test_results_for_unknown_packages_are_ignored(tool_root):
    inventory = scan([AptBackend(tool_root)])

    inventory.apply_checksums({"gone": ChecksumCheck(failed=("/x",))})

    assert not inventory.items[0].checksums.done
