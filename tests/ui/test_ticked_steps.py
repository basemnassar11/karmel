from types import SimpleNamespace

from karmel.core.model import CleanupKind, CleanupStep, InstalledItem, Preview, RemovalMode, Source
from karmel.helper.protocol import plan_from_preview


def preview():
    return Preview(
        item=InstalledItem("app", "1", Source.APT, 0, True), mode=RemovalMode.REMOVE,
        orphaned_dependencies=(), kept_dependencies=(), dependent_items=(), space_freed=0,
        cleanup_steps=(CleanupStep(CleanupKind.LEFT_BEHIND, ()),))


def ticked(step_ticks):
    from karmel.ui.preview_dialog import PreviewDialog  # here: importing Gtk at collection changes date locale for other tests

    return PreviewDialog._ticked_steps(SimpleNamespace(_step_ticks=step_ticks), preview())


def test_the_left_behind_step_is_sent_ticked_even_when_the_preview_found_nothing():
    steps = ticked({})

    assert steps == [CleanupKind.LEFT_BEHIND]
    plan = plan_from_preview(preview(), (), steps)
    assert plan.steps == ("left_behind",) and plan.left_behind == ()


def test_an_unticked_left_behind_step_is_not_sent():
    assert ticked({CleanupKind.LEFT_BEHIND: False}) == []
