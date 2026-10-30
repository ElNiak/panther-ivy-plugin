"""The orchestrator's owed-and-held gate step, as the skill states it.

A gate holds back only specialist work on its protocol, and only a turn that
dispatches such work drains it. A deferred gate whose vote is not SOUND is
held until the user answers accept or fix; the answer is a verdict of its own,
marked so the library releases the hold. These tests pin the sentences a model
acts on, and tie the answer row the skill shows to the library that reads it.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils.agent_identity import GATED_SPECIALISTS  # noqa: E402
from lib.workflow_state.owed_gates import USER_ANSWER_VOTE, is_user_answer  # noqa: E402

SKILL = (PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md").read_text()
PHASE_14 = SKILL.split("## Phase 1.4")[1].split("## Phase 1.5")[0]
THE_HOLD = (PHASE_14.split("### The hold") + [""])[1].split("### ")[0]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_only_a_gated_specialist_turn_runs_the_step():
    opening = _flat(PHASE_14.split("### The read")[0])
    assert (
        "Runs on a turn that will dispatch the refiner, builder, reviewer or experimenter on a "
        "protocol, for that protocol, before the `Agent` call — and on no other turn." in opening
    )
    for served in ("a knowledge question", "workspace control", "status", "a stop",
                   "a request on another protocol"):
        assert served in opening


def test_the_skill_names_the_gated_specialists_the_hook_refuses():
    opening = _flat(PHASE_14.split("### The read")[0])
    named = set(re.findall(r"\b(refiner|builder|reviewer|experimenter)\b", opening))
    assert {f"ivy-{n}-agent" for n in named} == GATED_SPECIALISTS


def test_the_prose_turn_says_which_turns_run_it():
    prose = _flat(SKILL.split("### On a prose turn")[1].split("### Scope")[0])
    assert (
        "A turn that will dispatch the refiner, builder, reviewer or experimenter on a protocol "
        "runs Phase 1.4 for that protocol before the dispatch, and no other turn runs it" in prose
    )


def test_the_read_computes_held_gates_through_the_library():
    assert "`held_gates(journal, session_id=<this session>)`" in _flat(PHASE_14)


def test_a_gate_left_owed_keeps_the_specialist_back():
    assert (
        "Any gates still owed stay owed: name them, dispatch no specialist on that protocol "
        "this turn" in _flat(PHASE_14)
    )


def test_a_vote_that_is_not_sound_goes_to_the_hold():
    assert (
        "On SOUND, dispatch the specialist the turn is for. On any other outcome the gate is "
        "held** (§ The hold, below): no second round of critics." in _flat(PHASE_14)
    )


def test_the_hold_asks_the_user_and_dispatches_nothing():
    hold = _flat(THE_HOLD)
    assert "Read the dissenting critics' cited lines" in hold
    assert "Ask accept or fix with `AskUserQuestion`; where it is absent" in hold
    assert "write the question as text and end the turn" in hold
    assert "Dispatch nothing on that protocol until the answer comes." in hold
    assert "**A hold does not expire.**" in hold
    assert (
        "A specialist request on a held protocol that is not the answer gets the hold named"
        in hold
    )


def test_the_read_computes_the_gates_whose_gap_tickets_stand_through_the_library():
    from lib.workflow_state import owed_gates

    assert "`gap_blocked_gates(<the home's directory>)`" in _flat(PHASE_14)
    assert callable(owed_gates.gap_blocked_gates)


def test_the_hold_says_gap_tickets_outlast_the_answer_and_how_each_clears():
    hold = _flat(THE_HOLD)
    assert "**An UNSOUND vote's GAP tickets outlast the answer.**" in hold
    assert "the gate does not run again while any of its tickets is open and not deferred" in hold
    assert '`act="claim"`, then `act="close"` with `"word": "done"`' in hold
    assert 'write `act="defer"` with `"by": "user"`' in hold
    assert "Only the user defers" in hold


def test_the_gate_verdicts_rule_says_the_tickets_refuse_the_next_fan_out():
    rule = _flat((PLUGIN_ROOT / ".claude" / "rules" / "gate-verdicts.md").read_text())
    assert (
        "An UNSOUND vote of G1 to G5 also opens one GAP work ticket per cited finding, and those "
        "outlast the answer" in rule
    )
    assert "the gate's next fan-out is refused" in rule
    assert "only the user defers" in rule


def test_the_answer_row_the_skill_shows_releases_the_hold_in_the_library():
    (block,) = re.findall(r"```\n(ivy_workflow_state\(.*?)\n```", THE_HOLD, re.S)
    state = json.loads(re.search(r"state='(\{.*\})'", block).group(1))
    assert state["vote"] == USER_ANSWER_VOTE
    assert is_user_answer(state)
    assert set(state) == {"gate", "verdict", "vote", "tier", "answer", "answers"}
    assert 'event_type="gate_verdict"' in block


def test_the_status_view_lists_held_gates_beside_owed_ones():
    status = _flat(SKILL.split("### The status view")[1].split("## ")[0])
    assert "`owed: <gate> since <ts> on <artifact>`" in status
    assert (
        "`held: <gate> <VERDICT> by <vote> (<tally>) on <artifact>; answer accept or fix`"
        in status
    )


def test_the_dispatch_decision_clears_the_protocols_gates_first():
    decision = _flat(SKILL.split("## Dispatch decision")[1].split("## Dispatch —")[0])
    assert "**Clear the protocol's gates first.**" in decision
    assert "a gate left owed or held means no specialist on that protocol this turn" in decision


def test_the_two_cycle_cap_stays_for_g0_and_g6_only():
    critics = _flat(SKILL.split("## Dispatch — gate critics")[1].split("## ")[0])
    assert "For G0 and G6: re-dispatch with refined input, **capped at 2 consecutive" in critics
    assert (
        "For G0b and G1 to G5, every vote that is not SOUND holds the gate instead" in critics
    )
    assert "G4 re-runs `ivy_verify` with a longer timeout" not in critics
