"""The experimenter and triage record the phases they finish, and say so (Workflow Navigation Landing 44).

40's R2 rule is that a cleared specialist's state row reads the last phase it finished and its
terminal line names that same phase; WNL 07 P2 adds that each write takes the number of the phase
section it closes. 42 landed it for the builder. The experimenter wrote ``"1"`` to ``"3"`` and
nothing in Phases 4 to 7, and triage wrote ``"1"`` and ``"2"``, nothing in Phase 3, and no ``"1"``
on its healthy direct path, ending on ``[ivy-triage] Repair complete.``, which names no phase. A
documented call is a call, so these tests read the shipped text:

* the experimenter closes Phases 4, 5 and 6 with their ``set``, and every branch of Phase 7 ends
  through one step that records ``"7"``, clears, and prints ``[ivy-experiment] Phase 7 PASS (G5
  SOUND, 2-of-3).`` (44's P3: the classification stays in the reply's ``claim``);
* triage's healthy direct run records ``"1"`` before its clear and prints ``Phase 1 PASS (stack
  healthy)``; preflight writes nothing; Phase 2 asks nothing before its diagnosis; Phase 3 records ``"3"`` at the end of its recovery check, before the G8 gate (44's
  P2, the position Wiring Gaps 123's phase table assumes); a verified repair prints ``Phase 3 PASS
  (G8 SOUND, 2-of-3)`` and one that did not take ``Phase 3 FAIL`` (44's P1);
* the journaling contract's §8 examples name those phases, and no shipped prose keeps the old line.

The orchestrator's next-step table is held equal to these writes by
``tests/test_turn_block.py::test_the_next_step_table_covers_the_phases_the_ops_skills_write``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
EXPERIMENT = PLUGIN_ROOT / "skills" / "experiment-ops" / "SKILL.md"
TRIAGE = PLUGIN_ROOT / "skills" / "triage-ops" / "SKILL.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"

CLEAR = 'ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")'
EXPERIMENT_LINE = "[ivy-experiment] Phase 7 PASS (G5 owed)."
TRIAGE_HEALTHY = "[ivy-triage] Phase 1 PASS (stack healthy)."
TRIAGE_REPAIRED = "[ivy-triage] Phase 3 PASS (G8 owed)."
TRIAGE_DIAGNOSED = "[ivy-triage] Phase 2 PASS (G7 owed)."
TRIAGE_NOT_REPAIRED = "[ivy-triage] Phase 3 FAIL ("
OLD_TRIAGE_LINE = "[ivy-triage] Repair complete"


def _set(workflow: str, phase: str) -> str:
    return (
        f'ivy_workflow_state(action="set", workflow="{workflow}", phase="{phase}", '
        'protocol="<protocol>")'
    )


def _section(path: Path, heading_start: str, level: int = 3) -> str:
    """The body from a heading of ``level`` that starts with ``heading_start`` to the next one.

    The next one is any heading from ``##`` to ``level``: a ``#`` line inside a code block is a
    shell comment, never a heading, and both skills hold such blocks.
    """
    hashes = "#" * level
    match = re.search(
        rf"^{hashes} {re.escape(heading_start)}.*?$(.*?)(?=^#{{2,{level}}} |\Z)",
        path.read_text(encoding="utf-8"),
        re.M | re.S,
    )
    assert match, f"{path.name}: no {hashes} heading starting {heading_start!r}"
    return match.group(1)


def _line(section: str, start: str) -> str:
    """The one line of ``section`` that starts, once stripped, with ``start``."""
    lines = [line for line in section.splitlines() if line.strip().startswith(start)]
    assert len(lines) == 1, (start, lines)
    return lines[0]


def _contract_section(number: int) -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    match = re.search(rf"^## {number}\. .*?$(.*?)(?=^## \d+\. |\Z)", text, re.M | re.S)
    assert match, f"no contract section {number}"
    return match.group(1)


@pytest.mark.parametrize(
    ("heading", "phase", "after"),
    [
        ("Phase 4", "4", "ivy_iut_test(protocol="),
        ("Phase 5", "5", "network/dump.pcap"),
        ("Phase 6", "6", 'event_type="iut_result"'),
    ],
)
def test_the_experimenter_closes_each_phase_with_its_set(
    heading: str, phase: str, after: str
):
    """A write takes the number of the section it closes, so it follows that section's work."""
    section = _section(EXPERIMENT, heading)
    assert _set("experiment", phase) in section
    assert section.index(after) < section.index(
        _set("experiment", phase)
    ), "the write closes the section, after its work"


def test_a_run_is_classified_and_recorded_before_g5_votes():
    """The critics judge the run blind to its class, so the class does not wait for them."""
    phase_6 = _section(EXPERIMENT, "Phase 6")
    owed = " ".join(_section(EXPERIMENT, "G5 is owed", level=4).split())
    assert "Classify the run and record its `iut_result` without waiting for the vote" in owed
    assert '`gate_status` to `"OWED"`' in owed
    assert "After G5 returns" not in phase_6


def test_the_tool_is_the_one_path_for_a_run():
    """A run started from a shell leaves no owed review, and nothing journals its result."""
    paths = [
        *sorted((PLUGIN_ROOT / "skills" / "experiment-ops").rglob("*.md")),
        PLUGIN_ROOT / "agents" / "ivy-experimenter-agent.md",
        PLUGIN_ROOT / "styles" / "overlays" / "experiment.md",
    ]
    assert [path.name for path in paths if "panther run" in path.read_text(encoding="utf-8")] == []
    phase_4 = _section(EXPERIMENT, "Phase 4")
    assert "`tool_timeouts.ivy_iut_test` in `.ivy-lsp.yaml`" in phase_4


def test_every_phase_7_branch_ends_through_the_step_that_records_7():
    """A branch with its own clear would leave the row at 6 beside a Phase 7 line."""
    phase_7 = _section(EXPERIMENT, "Phase 7")
    for branch in (
        "- **NO_VIOLATION_FOUND",
        "- **TESTER_CRASH",
        "- **INCONCLUSIVE",
    ):
        line = _line(phase_7, branch)
        assert 'action="clear"' not in line, line
        assert "Clear active-workflow" not in line, line
    assert "Close Phase 7" in _line(phase_7, "- **TESTER_CRASH")
    assert "Close Phase 7" in _line(phase_7, "- **INCONCLUSIVE")
    close = _section(EXPERIMENT, "Close Phase 7", level=4)
    assert _set("experiment", "7") in close
    assert CLEAR in close
    assert EXPERIMENT_LINE in close
    assert (
        close.index(_set("experiment", "7"))
        < close.index(CLEAR)
        < close.index(EXPERIMENT_LINE)
    )


def test_a_run_that_did_not_test_the_iut_returns_its_choices_to_the_loop():
    """The user picks what follows, and a specialist cannot ask, so its hint carries the question."""
    hint = (
        "`ask the user: repair the test model, run again with more time, or stop?`"
    )
    branch = _line(_section(EXPERIMENT, "Phase 7"), "- **INCONCLUSIVE")
    assert hint in branch
    assert hint in _section(EXPERIMENT, "Terminal state", level=2)
    assert (
        "after a run that did not test the IUT, the hint is the question to the user"
        in _section(EXPERIMENT, "On Completion", level=2)
    )
    assert "the user's choice after a run that did not test the IUT" in _line(
        _section(EXPERIMENT, "Integration", level=2), "- **Proposes next:**"
    )


def test_the_claim_orders_the_choices_and_says_who_takes_each():
    """The hint is one fixed question, so the order and the routing travel in ``claim``."""
    branch = _line(_section(EXPERIMENT, "Phase 7"), "- **INCONCLUSIVE")
    for words in (
        "the cause and the three choices in `claim`",
        "In `claim`, put the choice that fits the cause first: more time only when "
        "PANTHER says the tester was still running, the repair otherwise.",
        "Say there that this is a routing question",
        "a repair goes to the refiner and more time to the experimenter",
    ):
        assert words in branch, words


def test_the_classes_tell_an_untested_run_from_a_trace_review_that_abstains():
    """The run's class says what the run tested; an abstention says nothing about that."""
    classes = _section(EXPERIMENT, "Classify the outcome", level=4)
    definition = _line(classes, "- **INCONCLUSIVE**")
    assert "The run did not test the IUT, and no violation or crash was seen first" in definition
    assert "A G5 ABSTAIN is not this class" in definition
    label = _line(_section(EXPERIMENT, "Process Flow", level=2), "classify -> report")
    assert "INCONCLUSIVE" in label


def test_the_experimenter_names_the_phase_its_line_finished():
    """The line is concrete and names Phase 7; the run's classification rides in ``claim``."""
    terminal = _section(EXPERIMENT, "Terminal state", level=2)
    assert EXPERIMENT_LINE in terminal
    assert "{phase} {verdict}" not in terminal
    assert "claim" in terminal, "the classification rides in the reply's claim (P3)"
    assert '"7"' in _section(EXPERIMENT, "On Completion", level=2)


def test_triage_records_1_before_the_healthy_clear_and_preflight_writes_nothing():
    """A healthy direct run finished Phase 1; preflight is read-only and leaves the caller's flag."""
    phase_1 = _section(TRIAGE, "Phase 1")
    direct = _line(phase_1, "- direct/no-args:")
    assert _set("triage", "1") in direct
    assert CLEAR in direct
    assert TRIAGE_HEALTHY in direct
    assert (
        direct.index(_set("triage", "1"))
        < direct.index(CLEAR)
        < direct.index(TRIAGE_HEALTHY)
    )
    assert 'action="set"' not in _line(phase_1, '- `args="preflight"`:')


def test_a_diagnosis_waits_for_no_answer():
    """Phase 2 only reads, so triage diagnoses first and its one question is the restart."""
    phase_2 = _section(TRIAGE, "Phase 2")
    assert re.findall(r"`ask the user: [^`]*`", phase_2) == ["`ask the user: restart <component>?`"]
    assert phase_2.count('action="clear"') == 1, "one end: the stop with the diagnosis"


def test_triage_records_3_at_the_end_of_its_recovery_check():
    """The write closes the repair on both outcomes, and the hook records G8 from it."""
    phase_3 = _section(TRIAGE, "Phase 3")
    write = _set("triage", "3")
    assert phase_3.count(write) == 1
    assert phase_3.index("#### Step 3: Verify recovery") < phase_3.index(write)
    assert phase_3.index(write) < phase_3.index("**If recovered:**")
    assert phase_3.index(write) < phase_3.index("#### Reflection Gate")
    assert "#### G8" not in phase_3


def test_triage_stops_with_its_diagnosis_and_the_restart_question():
    """The user decides on a diagnosis G7 has judged, so the write comes at the stop."""
    phase_2 = _section(TRIAGE, "Phase 2")
    stop = _section(TRIAGE, "Present diagnosis", level=4)
    write = _set("triage", "2")
    assert phase_2.count(write) == 1
    assert stop.index(write) < stop.index(CLEAR) < stop.index(TRIAGE_DIAGNOSED)
    assert "`ask the user: restart <component>?`" in stop
    assert '`gate_status` to `"OWED"`' in stop
    assert "Make this call even when the server is down" in stop
    assert "#### G7" not in phase_2


def test_a_failed_repair_owes_no_review_and_a_recheck_writes_no_phase():
    step = " ".join(_section(TRIAGE, "Step 3", level=4).split())
    assert (
        '`gate_status` to `"NOT_APPLICABLE"`: no review follows a repair you call failed' in step
    )
    assert "writes no phase" in step


def test_an_escalating_preflight_is_an_ordinary_triage_workflow():
    """Without the flag, the phase writes that owe G7 and G8 would have no workflow to end."""
    export = _section(TRIAGE, "Preflight Export", level=2)
    assert "ordinary triage workflow" in export
    assert "remains intact" not in export


def test_a_repair_that_did_not_take_names_phase_3_fail():
    """Phase 3 is recorded either way, so the verdict, not the phase, tells a failed repair apart."""
    reflection = _section(TRIAGE, "Reflection Gate", level=4)
    assert TRIAGE_NOT_REPAIRED in reflection
    closing = _line(reflection, "The dispatch ends on")
    assert TRIAGE_NOT_REPAIRED in closing, closing
    assert "after its clear" in closing, closing
    assert TRIAGE_NOT_REPAIRED in _section(TRIAGE, "On Completion", level=2)


def test_a_verified_repair_names_phase_3_and_its_gate():
    """The clear comes first (§5), then a line naming Phase 3 and the vote to come, as refine's does."""
    completion = _section(TRIAGE, "On Completion", level=2)
    assert CLEAR in completion
    assert TRIAGE_REPAIRED in completion
    assert completion.index(CLEAR) < completion.index(TRIAGE_REPAIRED)
    assert "{repair_outcome}" not in completion
    assert OLD_TRIAGE_LINE not in completion


def test_the_contract_examples_name_the_phases():
    """§8 is the one other place that quotes these lines; it must quote the new ones."""
    section = _contract_section(8)
    assert f"`{TRIAGE_REPAIRED}`" in section
    assert f"`{EXPERIMENT_LINE}`" in section
    assert OLD_TRIAGE_LINE not in section


def test_no_shipped_prose_keeps_the_old_triage_line():
    """A specialist that read the old line anywhere would print a line that names no phase."""
    # The CHANGELOG is a record, kept as written.
    offenders = [
        str(path.relative_to(PLUGIN_ROOT))
        for path in PLUGIN_ROOT.rglob("*.md")
        if OLD_TRIAGE_LINE in path.read_text(encoding="utf-8", errors="replace")
        and path.name != "CHANGELOG.md"
    ]
    assert not offenders, offenders
