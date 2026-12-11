"""The helper's reasons reach the window as a stable code plus parameters, translated there (item 21)."""


from karmel.helper.protocol import Exit, StepResult
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui import reasons
from karmel.ui.operation_text import result_text, step_line
from karmel.ui.reasons import reason_text
from tests.support.helper_run import APT_STEPS, plan_json, preview_plan, run_helper


def test_a_known_code_is_said_from_its_translatable_template_with_its_parameters():
    assert reason_text("protected", {"names": "sudo"}, "english") == \
        "This would remove something the computer needs: sudo."


def test_an_unknown_code_or_missing_parameter_falls_back_to_the_helpers_english():
    assert reason_text("from-a-newer-helper", {}, "english") == "english"
    assert reason_text("protected", {}, "english") == "english"
    assert reason_text("protected", None, "english") == "english"  # type: ignore[arg-type]
    assert reason_text("", {}, "english") == "english"


def test_the_window_translates_through_gettext(monkeypatch):
    monkeypatch.setitem(reasons.REASONS, "lock_busy", "Un autre programme installe des logiciels.")

    outcome = Outcome(OutcomeKind.LOCK_BUSY, "Another program is installing or removing software.", code="lock_busy")

    assert "Un autre programme" in result_text(outcome).description


def test_a_step_reason_is_translated_by_its_code():
    step = StepResult("unused_packages", "skipped", reason="English", code="protected", params={"names": "sudo"})

    assert "needs: sudo" in step_line(step)


def test_the_helper_sends_a_code_with_a_protected_refusal(apt_root):
    apt_root.add_installed("sudo")
    root = apt_root.build()

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "sudo")))

    assert result.code == Exit.REFUSED
    assert (result.result["reason_code"], result.result["reason_params"]) == ("protected", {"names": "sudo"})


def test_the_helper_sends_a_code_with_a_skipped_step(apt_root):
    apt_root.add_installed("app")
    apt_root.add_installed("sudo", auto=True)
    root = apt_root.build()

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app", steps=APT_STEPS)))

    step = next(s for s in result.result["steps"] if s["name"] == "unused_packages")
    assert (step["outcome"], step["code"], step["params"]) == ("skipped", "protected", {"names": "sudo"})


def test_a_busy_lock_is_sent_with_its_code(apt_root):
    apt_root.add_installed("app")
    root = apt_root.build()
    (root / "LOCKED").write_text("")

    result = run_helper(root, "remove", stdin=plan_json(preview_plan(root, "app")))

    assert result.result["status"] == "lock_busy" and result.result["reason_code"] == "lock_busy"
