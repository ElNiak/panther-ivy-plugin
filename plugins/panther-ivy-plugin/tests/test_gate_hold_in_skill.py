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
from lib.workflow_state.owed_gates import (  # noqa: E402
    DEFERRED_GATES,
    USER_ANSWER_VOTE,
    is_user_answer,
)

SKILL = (PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md").read_text()
PHASE_14 = SKILL.split("## Phase 1.4")[1].split("## Phase 1.5")[0]
THE_HOLD = (PHASE_14.split("### The hold") + [""])[1].split("### ")[0]
PHASE_GATES = (PHASE_14.split("### The gates a phase write records") + [""])[1]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_only_a_specialists_dispatch_or_return_runs_the_step():
    opening = _flat(PHASE_14.split("### The read")[0])
    assert (
        "**Runs at two points, each for one protocol: before the `Agent` call on a turn that will "
        "dispatch the refiner, builder, reviewer or experimenter on it, and when a specialist that "
        "worked on it returns, before you relay the reply.** No other turn runs it." in opening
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
        "runs Phase 1.4 for that protocol before the dispatch, and again when a specialist returns; "
        "no other turn runs it" in prose
    )


def test_the_read_is_one_script_and_names_the_three_lists_it_prints():
    read = PHASE_14.split("### The read")[1].split("### ")[0]
    (command,) = re.findall(r"```bash\n(.*owed-gates\.py.*)\n```", read)
    assert command == (
        '"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" '
        '"${CLAUDE_PLUGIN_ROOT}/scripts/owed-gates.py" "<protocol>"'
    )
    assert (PLUGIN_ROOT / "scripts" / "owed-gates.py").is_file()
    for label in ("owed", "held", "blocked"):
        assert f"- `{label}: " in read
    assert "**Do not re-derive the rule by eye**" in _flat(read)


def test_a_read_with_no_answer_skips_the_drain_and_says_why():
    read = _flat(PHASE_14.split("### The read")[1].split("### ")[0])
    assert "it prints `no answer: <why>`: skip the drain and say why.** A gate may still be owed." in read
    assert "put any other reason after `[ivy-loop] owed-gate drain skipped:`." in read


def test_a_gate_left_owed_keeps_the_specialist_back():
    assert (
        "A gate still owed when the drain ends stays owed: name it. One of G0b and G1 to G5 keeps "
        "the refiner, builder, reviewer and experimenter off that protocol this turn; an owed G5 "
        "that the read also prints as `blocked` keeps none back" in _flat(PHASE_14)
    )


def test_the_drain_runs_every_owed_gate_one_at_a_time():
    phase = _flat(PHASE_14)
    assert "**Dispatch every owed gate, one fan-out at a time, oldest first.**" in phase
    assert "Open the next one only after the `[ivy-gate]` line of the last" in phase
    assert "exactly one owed gate per turn" not in phase


def test_the_owed_rule_names_the_gates_the_library_drains():
    (names,) = re.findall(r"`gate` in\s+`\{([^}]*)\}`", PHASE_14)
    assert {name.strip() for name in names.split(",")} == set(DEFERRED_GATES)


def test_a_verdict_is_said_to_close_its_gate_on_its_own_file():
    phase = _flat(PHASE_14)
    assert "no later `gate_verdict` judged the same gate on the same file" in phase
    assert "one that names none answers the newest dispatch of its gate before it" in phase
    drain = _flat(PHASE_14.split("### The drain is the pairing")[1].split("### ")[0])
    assert "closes its gate on the file its dispatch names, and on no other" in drain


def test_every_drained_gates_rubric_is_named_and_exists():
    step = PHASE_14.split("### The dispatch")[1].split("\n2. ")[0]
    rubrics = re.findall(r"`(g\w+\.md)`", step)
    assert {name.split("_")[0] for name in rubrics} == set(DEFERRED_GATES)
    folder = PLUGIN_ROOT / "skills/ivy/references/critic_prompts"
    assert [name for name in rubrics if not (folder / name).is_file()] == []


def test_triages_gates_route_to_triage_and_never_to_the_hold():
    gates = _flat(PHASE_GATES)
    assert "**G7 and G8 join no hold and keep no specialist back.**" in gates
    assert "do not ask it" in gates
    assert "at most 2 ABSTAIN cycles in a row" in gates
    assert "labelled unverified" in gates
    assert "run its recovery check three times" in gates
    assert "§ Reflection Gate" in gates


def test_a_failed_repair_gets_no_review_and_its_row_says_so():
    """The row is closed with the labelled skip a reader cannot take for a vote."""
    gates = _flat(PHASE_GATES)
    assert "A reply that ends `Phase 3 FAIL` gets no G8 review" in gates
    assert (
        "Close the G8 row its phase write left with the labelled skip, and fan nothing out" in gates
    )
    (block,) = re.findall(r"```\n(ivy_workflow_state\(.*?)\n```", PHASE_GATES, re.S)
    state = json.loads(re.search(r"state='(\{.*\})'", block, re.S).group(1))
    assert state["gate"] == "g8" and state["verdict"] == "abstain"
    assert state["tier"] == "inline" and state["vote"] == "inline-1-of-1"
    assert state["abstain_reason"] and "dispatch_event_id" in state


def test_triages_review_starts_from_its_report_when_no_row_owes_it():
    gates = _flat(PHASE_GATES)
    assert "**Only when the read prints no `owed: g7`**" in gates
    assert "start the three critics from the report" in gates


def test_a_reply_is_relayed_after_its_gates():
    returned = _flat(SKILL.split("## When a specialist returns")[1].split("## Asking")[0])
    assert "`gate_status: OWED`" in returned
    assert returned.index("Phase 1.4") < returned.index("relay the terminal-state line")


def test_a_vote_that_is_not_sound_goes_to_the_hold():
    assert (
        "On any other outcome a gate of G0b and G1 to G5 is held** (§ The hold, below): no second "
        "round of critics." in _flat(PHASE_14)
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


def test_a_blocked_gate_is_not_fanned_out_on_the_file_the_line_names():
    read = _flat(PHASE_14.split("### The read")[1].split("### ")[0])
    assert "- `blocked: <gate> on <file> by <ticket ids>`:" in read
    assert (
        "Such a gate is not fanned out on that file, named from the workspace root, until each of "
        "those tickets is cleared" in read
    )
    assert "A line with no `on <file>` holds for every file." in read


def test_the_hold_says_gap_tickets_outlast_the_answer_and_how_each_clears():
    hold = _flat(THE_HOLD)
    assert "**An UNSOUND vote's GAP tickets outlast the answer.**" in hold
    assert (
        "the gate does not run again on the file it judged while any of those tickets is open and "
        "not deferred" in hold
    )
    assert "On another file it runs, unless the ticket is G5's" in hold
    assert '`act="claim"`, then `act="close"` with `"word": "done"`' in hold
    assert 'write `act="defer"` with `"by": "user"`' in hold
    assert "Only the user defers" in hold


def test_the_gate_verdicts_rule_says_the_tickets_refuse_the_next_fan_out():
    rule = _flat((PLUGIN_ROOT / ".claude" / "rules" / "gate-verdicts.md").read_text())
    assert (
        "An UNSOUND vote of G1 to G5 also opens one GAP work ticket per cited finding, and those "
        "outlast the answer" in rule
    )
    assert "the gate's next fan-out on the file it judged is refused" in rule
    assert "An open G5 ticket refuses every trace review" in rule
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
