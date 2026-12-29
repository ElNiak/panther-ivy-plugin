"""The builder records the phases it finishes, and says so (Workflow Navigation Landing 42).

40's R1 found the skill itself left the builder's last phases unrecorded: the ``"3"`` sat only in
``references/layer-scaffolding.md``, which no relaunch builder read, Phase 4 cleared with no write
and printed ``[ivy-build] Phase 4 PASS.``, and Phase 6 cleared with none either. A documented call
is a call, so these tests read the shipped text:

* Phase 4 opens with the ``set`` of ``"3"`` that closes Phase 3, then the ``completed`` clear,
  then ``[ivy-build] Phase 3 PASS.`` (R2, R4), and says every dispatch that edited a layer ends
  through it (R6; "and compiled" went with Workflow Navigation Landing 50, 47's R1);
* Phase 6 writes ``set "6"`` immediately before its clear (R11);
* the reference holds no phase write, so the body's is the only one (R4);
* the journaling contract's example and the methodology walkthrough name Phase 3 (R2), its §1 row
  says the ops-skill sets each phase it finishes (R1's contract line), and its §5 names the deny
  that may refuse a clear (R5);
* ``hooks.json`` registers that deny on the ``ivy_workflow_state`` PreToolUse matcher (P1).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "scaffold-ops" / "SKILL.md"
LAYERS = PLUGIN_ROOT / "skills" / "scaffold-ops" / "references" / "layer-scaffolding.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
WALKTHROUGH = (
    PLUGIN_ROOT
    / "skills"
    / "methodology"
    / "references"
    / "walkthrough-nct-quic-server.md"
)
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"

SET_3 = 'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="<protocol>")'
SET_6 = 'ivy_workflow_state(action="set", workflow="build", phase="6", protocol="<protocol>")'
CLEAR = 'ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")'
MATCHER = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state$"
DENY_SCRIPT = "hooks/scripts/pretooluse/builder-clear-phase.py"


def _section(text: str, heading_start: str) -> str:
    """The body from a ``### `` heading that starts with ``heading_start`` to the next one."""
    match = re.search(
        rf"^### {re.escape(heading_start)}.*?$(.*?)(?=^### |\Z)", text, re.M | re.S
    )
    assert match, f"no section heading starting {heading_start!r}"
    return match.group(1)


def _contract_section(number: int) -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    match = re.search(rf"^## {number}\. .*?$(.*?)(?=^## \d+\. |\Z)", text, re.M | re.S)
    assert match, f"no contract section {number}"
    return match.group(1)


def test_phase_4_records_3_then_clears_then_names_phase_3():
    section = _section(SKILL.read_text(encoding="utf-8"), "Phase 4")
    assert SET_3 in section
    assert CLEAR in section
    assert "[ivy-build] Phase 3 PASS." in section
    assert (
        section.index(SET_3)
        < section.index(CLEAR)
        < section.index("[ivy-build] Phase 3 PASS.")
    )
    assert "Phase 4 PASS" not in section


def test_phase_4_is_the_end_of_every_dispatch_that_edited_a_layer():
    # 42's text said "edited and compiled"; 47's R1 widened it to "edited", since a dispatch an
    # owed G3 stops edited a layer it may not compile (Workflow Navigation Landing 50).
    section = _section(SKILL.read_text(encoding="utf-8"), "Phase 4")
    assert "edited a layer" in section
    assert "a gap pass" in section
    assert "ask the user:" in section


def test_phase_6_records_6_immediately_before_its_clear():
    section = _section(SKILL.read_text(encoding="utf-8"), "Phase 6")
    assert SET_6 in section
    after_set = section[section.index(SET_6) + len(SET_6) :]
    assert after_set.index(CLEAR) < 200, "the clear follows the set of 6 at once"


def test_the_reference_writes_no_phase():
    text = LAYERS.read_text(encoding="utf-8")
    assert 'action="set"' not in text
    assert 'phase="3"' not in text


def test_the_contract_example_names_phase_3():
    section = _contract_section(8)
    assert "`[ivy-build] Phase 3 PASS.`" in section
    assert "[ivy-build] Phase 4 PASS" not in section


def test_the_contract_says_the_ops_skill_sets_each_phase_it_finishes():
    section = _contract_section(1)
    row = next(line for line in section.splitlines() if "-mod}-ops/SKILL.md`" in line)
    assert "sets each phase it finishes" in row


def test_the_contract_names_the_deny_that_may_refuse_a_clear():
    assert DENY_SCRIPT.removeprefix("hooks/scripts/") in _contract_section(5)


def test_the_walkthrough_names_phase_3():
    text = WALKTHROUGH.read_text(encoding="utf-8")
    assert "`[ivy-build] Phase 3 PASS.`" in text
    assert "Phase 4 PASS" not in text


def test_no_shipped_prose_names_a_builders_phase_4_line():
    # The CHANGELOG is a record, kept as written.
    offenders = [
        str(path.relative_to(PLUGIN_ROOT))
        for path in PLUGIN_ROOT.rglob("*.md")
        if "[ivy-build] Phase 4 PASS"
        in path.read_text(encoding="utf-8", errors="replace")
        and path.name != "CHANGELOG.md"
    ]
    assert not offenders, offenders


def test_hooks_json_registers_the_deny_on_the_workflow_state_matcher():
    config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    commands = [
        hook["command"]
        for group in config["hooks"]["PreToolUse"]
        if group.get("matcher") == MATCHER
        for hook in group["hooks"]
    ]
    assert any(command.endswith(DENY_SCRIPT + '"') for command in commands), commands
