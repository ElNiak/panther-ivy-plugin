"""A builder's first blueprint stops for G1, and the loop relays it (Workflow Navigation Landing 46).

43 ruled the relaunch's skipped stop out (R1): every first blueprint of a build effort writes
``"2"`` and ends its dispatch, so G1 votes before any layer; G1 votes once per effort (R3); the
blueprint-approval briefing goes, the user's say being their determinations and G1's vote (R4); a
builder re-dispatched after an answered question resumes at the step after it (R2, R7). The user's
plan-time rulings P2 (the loop reads the effort's tickets for the relay), P3 (the hook's name) and
P5 (``gate_status`` stays in the closed set, which now holds ``OWED``) shape the text. A documented call is a call, so these
tests read the shipped text:

* scaffold-ops § Phase 2's Step 5 records ``"2"``, clears ``completed`` and ends on
  ``[ivy-build] Phase 2 PASS (G1 owed).``, in that order, with ``OWED``, the claim's
  effort and the hint; its HARD-GATE says the determinations exempt nothing and that a later
  dispatch in the effort owes no G1; the briefing is gone;
* § Entry modes resumes at the step after an answered question; § Terminal state lists the hint;
* the Process Flow and the Inline-patterns line say the loop fans G1 out (P6 folds in the stale
  MPE clause);
* the orchestrator's G1 section relays the blueprint from ``action="standing"`` and dispatches
  Phase 3 on SOUND with no question; its ``ask the user:`` re-dispatch names the resume step;
* ``output-style.md`` has the ``[ivy-g1]`` row and ``hooks.json`` registers the hook on the
  ``ivy_workflow_state`` PreToolUse matcher beside WNL 42's.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "scaffold-ops" / "SKILL.md"
LOOP = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
OUTPUT_STYLE = PLUGIN_ROOT / ".claude" / "rules" / "output-style.md"
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"

SET_2 = 'ivy_workflow_state(action="set", workflow="build", phase="2", protocol="<protocol>")'
CLEAR = 'ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")'
STOP_LINE = "[ivy-build] Phase 2 PASS (G1 owed)."
HINT = "build: Phase 3 of effort <effort id>, once G1 has voted"
STANDING = 'ivy_workflow_state(action="standing"'
MATCHER = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state$"
HOLD_SCRIPT = "hooks/scripts/pretooluse/builder-claim-g1.py"
CLEAR_SCRIPT = "hooks/scripts/pretooluse/builder-clear-phase.py"


def _section(text: str, level: str, heading_start: str) -> str:
    """The body from a heading of ``level`` that starts with ``heading_start`` to the next one."""
    match = re.search(
        rf"^{level} {re.escape(heading_start)}.*?$(.*?)(?=^#{{1,{len(level)}}} |\Z)",
        text,
        re.M | re.S,
    )
    assert match, f"no {level} heading starting {heading_start!r}"
    return match.group(1)


def _skill() -> str:
    return SKILL.read_text(encoding="utf-8")


def _step_5() -> str:
    return _section(_section(_skill(), "###", "Phase 2"), "####", "Step 5")


def test_step_5_records_2_then_clears_then_names_the_g1_stop():
    """D1: the stop ends as every ops-skill ends, the set first, then the clear, then the line."""
    step = _step_5()
    assert SET_2 in step and CLEAR in step and STOP_LINE in step
    assert step.index(SET_2) < step.index(CLEAR) < step.index(STOP_LINE)


def test_step_5_replies_owed_with_the_effort_and_the_hint():
    """P2: G1 has not voted yet, and the claim names the effort and its ticket count."""
    step = _step_5()
    assert '`gate_status` to `"OWED"`' in step and "NOT_APPLICABLE" not in step
    assert "effort's id" in step and "number of work tickets" in step
    assert HINT in step


def test_step_5s_hard_gate_names_r1_r3_and_the_hold():
    """R1: determinations exempt nothing; R3: one G1 per effort; R5: the hook that holds the claim."""
    step = _step_5()
    gate = step[step.index("<HARD-GATE>") : step.index("</HARD-GATE>")]
    assert "do not exempt a first blueprint" in gate
    assert "owes no G1" in gate
    assert "ask the user:" in gate
    assert HOLD_SCRIPT.removeprefix("hooks/scripts/") in gate


def test_the_blueprint_approval_briefing_is_gone():
    """R4: no question about the blueprint at this site; Phase 5's question on ERROR findings stays."""
    text = _skill()
    assert "Blueprint Approval" not in text
    assert "Approve this blueprint" not in text
    assert "`ask the user: fix the ERROR findings now, or accept them?`" in _section(text, "###", "Phase 5")


def test_entry_modes_resume_at_the_step_after_an_answered_question():
    """R2, R7: the phase's own set is included when the question was the phase's last step."""
    entry = _section(_skill(), "###", "Entry modes")
    assert "resumes instead at the step after the question it answered" in entry
    assert 'Phase 1 Step 3\'s `"1"`' in entry
    assert "Phase 3 once G1 has voted" in entry


def test_terminal_state_lists_the_g1_stops_hint():
    """The Terminal state HARD-GATE enumerates every hint a builder may end on."""
    assert HINT in _section(_skill(), "##", "Terminal state")


def test_the_process_flow_and_the_inline_patterns_say_the_loop_fans_g1_out():
    """The diagram stops at Phase 2 for G1; the Inline-patterns line no longer calls G1 an MPE (P6)."""
    text = _skill()
    flow = _section(text, "##", "Process Flow")
    assert "the loop fans G1 out" in flow
    line = next(line for line in text.splitlines() if "**Inline patterns:**" in line)
    assert "Phase 2 G1 gate" not in line
    assert "blueprint approval" not in line
    assert "the loop fans it out" in line


def test_the_loops_g1_section_relays_the_blueprint_from_standing():
    """R4 and P2: the relay reads the effort's tickets, SOUND dispatches Phase 3 with no question."""
    section = _section(
        LOOP.read_text(encoding="utf-8"), "###", "The gates a phase write records"
    )
    assert STANDING in section and "effort_id=" in section
    assert STOP_LINE in section
    assert "Phase 3 of that effort with no question" in section
    assert "The hold" in section
    assert HOLD_SCRIPT.removeprefix("hooks/scripts/") in section


def test_the_loops_ask_the_user_redispatch_names_the_resume_step():
    """R7: the orchestrator's prompt names the step after the question the specialist returned."""
    section = _section(
        LOOP.read_text(encoding="utf-8"), "##", "When a specialist returns"
    )
    paragraph = next(
        p for p in section.split("\n\n") if "`ask the user: <question>`" in p
    )
    assert "the step after the question it returned" in paragraph


def test_output_style_has_the_ivy_g1_row():
    """P3: the hook's own marker, so a missing line names this hook."""
    rows = [
        line
        for line in OUTPUT_STYLE.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `[ivy-g1]` |")
    ]
    assert len(rows) == 1, rows
    assert "`pretooluse/builder-claim-g1.py`" in rows[0]
    assert "PreToolUse" in rows[0]


def test_hooks_json_registers_the_hold_beside_the_clear_check():
    """The hold runs on the ivy_workflow_state PreToolUse matcher, beside WNL 42's deny."""
    config = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    commands = [
        hook["command"]
        for group in config["hooks"]["PreToolUse"]
        if group.get("matcher") == MATCHER
        for hook in group["hooks"]
    ]
    assert any(command.endswith(HOLD_SCRIPT + '"') for command in commands), commands
    assert any(command.endswith(CLEAR_SCRIPT + '"') for command in commands), commands
