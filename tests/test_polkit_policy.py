"""The polkit policy: one auth_admin action per Operation kind, never a remembered approval."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from karmel.helper.protocol import ACTIONS
from karmel.launcher import HELPER_PATH

POLICY = Path(__file__).resolve().parents[1] / "data/polkit/io.github.basemnassar11.Karmel.policy"
DTD = Path("/usr/share/polkit-1/policyconfig-1.dtd")


def actions() -> dict[str, ET.Element]:
    return {a.get("id"): a for a in ET.parse(POLICY).getroot().iter("action")}


def test_there_is_one_action_per_operation_kind():
    assert set(actions()) == {f"io.github.basemnassar11.Karmel.{kind}" for kind in ACTIONS}


@pytest.mark.parametrize("kind", ACTIONS)
def test_every_action_asks_an_administrator_every_time(kind):
    defaults = actions()[f"io.github.basemnassar11.Karmel.{kind}"].find("defaults")

    assert {c.tag: c.text for c in defaults} == {
        "allow_any": "auth_admin", "allow_inactive": "auth_admin", "allow_active": "auth_admin"}


def test_no_approval_is_ever_remembered():
    assert "_keep" not in POLICY.read_text()


@pytest.mark.parametrize("kind", ACTIONS)
def test_each_action_is_tied_to_the_helper_and_its_own_argument(kind):
    annotations = {a.get("key"): a.text for a in
                   actions()[f"io.github.basemnassar11.Karmel.{kind}"].findall("annotate")}

    assert annotations == {
        "org.freedesktop.policykit.exec.path": HELPER_PATH,
        "org.freedesktop.policykit.exec.argv1": kind,
    }


@pytest.mark.skipif(not DTD.exists(), reason="polkit's DTD is not installed")
def test_the_policy_is_valid_against_polkits_dtd():
    etree = pytest.importorskip("lxml.etree")

    dtd = etree.DTD(str(DTD))
    assert dtd.validate(etree.parse(str(POLICY), etree.XMLParser(load_dtd=False))), dtd.error_log


def test_the_dev_install_script_is_valid_shell():
    import subprocess

    script = POLICY.parents[2] / "scripts/dev-install-helper.sh"

    # Syntax only: running it would install as root.
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
