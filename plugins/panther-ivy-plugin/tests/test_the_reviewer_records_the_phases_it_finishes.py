"""The reviewer records the phases it finishes, and its line names the last one (Workflow Navigation Landing 49).

48 found the reviewer writing ``"0"`` to ``"2"`` and nothing in Phases 3 and 4, while its own example line and the
journaling contract's §8 read ``[ivy-review] Phase 3 PASS.``, so the first-run case's strict ``state_row`` check
(45's R6, kept strict by 48's R2) failed whenever the line said Phase 3. A documented call is a call, so these
tests read the shipped text:

* every review ends through one Close the review step (44's Close Phase 7 shape) that records the last phase it
  ran, immediately before the clear (48's R1, 40's R4 placement): ``"4"`` when Phase 4 ran, whatever G5's verdict
  (49's P1.3), otherwise ``"3"``; then the clear; then ``[ivy-review] Phase 3 PASS.`` or
  ``[ivy-review] Phase 4 PASS (G5 SOUND, 2-of-3).`` with G5's own verdict and vote (P1.1);
* no end of Phase 3 and no branch of Phase 4 clears on its own (48's D1), and Phase 4 runs between the findings and
  the proposal, as the Process Flow digraph draws it, so its finding joins the list the user picks from;
* a dispatch that stops before Phase 3 names the last phase it recorded, ``INCOMPLETE`` (48's D2);
* the orchestrator's review row reads ``2`` report · ``3`` pick · ``4`` pick with the trace verdict, and the user
  guide's Step 5 shows the reviewer at phase 3;
* §8 keeps its one review example (P1.2), and §8, the marker table and the meta workflow's close put the line
  after the clear, as §5's steps do (49's P2 and its extent, raised by its session from adjacent text).

The orchestrator's next-step table is held equal to these writes by
``tests/test_turn_block.py::test_the_next_step_table_covers_the_phases_the_ops_skills_write``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN_ROOT / "skills" / "review-ops" / "SKILL.md"
ORCHESTRATOR = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
GUIDE = PLUGIN_ROOT / "docs" / "user-guide.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
OUTPUT_STYLE = PLUGIN_ROOT / ".claude" / "rules" / "output-style.md"
META = PLUGIN_ROOT / "skills" / "meta-self-mod-ops" / "SKILL.md"

CLEAR = 'ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")'
PHASE_3_LINE = "[ivy-review] Phase 3 PASS."
PHASE_4_LINE = "[ivy-review] Phase 4 PASS (G5 SOUND, 2-of-3)."
EARLY_STOP_LINE = "[ivy-review] Phase <n> INCOMPLETE (<why>)."
CLOSE = "#### Close the review"


def _set(workflow: str, phase: str) -> str:
    return (
        f'ivy_workflow_state(action="set", workflow="{workflow}", phase="{phase}", '
        'protocol="<protocol>")'
    )


def _section(path: Path, heading_start: str, level: int = 3) -> str:
    """The body from a heading of ``level`` that starts with ``heading_start`` to the next one.

    The next one is any heading from ``##`` to ``level``: a ``#`` line inside a code block is a
    shell comment, never a heading.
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


def _phase_4_branches() -> str:
    """Phase 4's own text, without the Close the review step that follows it."""
    phase_4 = _section(REVIEW, "Phase 4")
    assert CLOSE in phase_4, "Close the review closes Phase 4's section"
    return phase_4.split(CLOSE, 1)[0]


def test_the_close_step_records_the_last_phase_then_clears_then_names_it():
    """A line printed beside an older row is the mismatch 48 found, so the set comes first."""
    close = _section(REVIEW, "Close the review", level=4)
    for phase in ("3", "4"):
        assert _set("review", phase) in close, phase
    assert (
        "whatever G5's verdict" in close
    ), "P1.3: an UNSOUND's feed-back still records 4"
    assert CLEAR in close
    assert PHASE_3_LINE in close
    assert PHASE_4_LINE in close
    last_set = max(close.index(_set("review", "3")), close.index(_set("review", "4")))
    first_line = min(close.index(PHASE_3_LINE), close.index(PHASE_4_LINE))
    assert last_set < close.index(CLEAR) < first_line


def test_the_close_step_is_the_only_place_3_and_4_are_written():
    """40's R4 placement: the write sits immediately before the clear, never at the end of a summary."""
    text = REVIEW.read_text(encoding="utf-8")
    close = _section(REVIEW, "Close the review", level=4)
    for phase in ("3", "4"):
        assert text.count(_set("review", phase)) == 1, phase
        assert _set("review", phase) in close, phase


def test_no_end_of_phase_3_clears_on_its_own():
    """A branch with its own clear would leave the row at 2 beside a Phase 3 line (48's D1)."""
    step_2 = _section(REVIEW, "Step 2: Propose what follows", level=4)
    assert 'action="clear"' not in step_2
    assert "{phase} {verdict}" not in step_2
    for start in (
        "- **A layer is wrong or missing:**",
        "- **Another finding needs an edit:**",
        "- **A finding needs a verification run to settle it:**",
        "- **Nothing to act on:**",
    ):
        assert "Close the review" in _line(step_2, start), start
    assert (
        "Phase 4" not in step_2
    ), "Phase 4 runs before the proposal, never after Step 2"


def test_phase_4_runs_between_the_findings_and_the_proposal():
    """The digraph's findings -> trace -> propose: the trace finding joins the list the user picks from."""
    branches = _phase_4_branches()
    entry = _line(branches, "Entered when review is dispatched on IUT-test results")
    assert "after Phase 3 Step 1" in entry, entry
    assert "before Step 2" in entry, entry
    assert "Phase 4" in _section(REVIEW, "Step 1: Present findings", level=4)


def test_no_phase_4_branch_clears_on_its_own():
    """A Phase 4 branch with its own clear would end the review before Close records "4"."""
    branches = _phase_4_branches()
    for start in ("- **SOUND**", "- **UNSOUND(#NN)**", "- **ABSTAIN**"):
        line = _line(branches, start)
        assert 'action="clear"' not in line, line
        assert "proceed to completion" not in line, line
    assert "Phase 3 Step 2" in _line(branches, "- **SOUND**")


def test_the_terminal_state_names_both_lines_and_the_early_stop():
    """The lines are concrete; a dispatch that stopped early names the last phase it recorded (48's D2)."""
    terminal = _section(REVIEW, "Terminal state", level=2)
    assert PHASE_3_LINE in terminal
    assert PHASE_4_LINE in terminal
    assert EARLY_STOP_LINE in terminal
    assert "claim" in terminal, "the trace finding rides in the reply's claim (P1.1)"
    assert "{phase} {verdict}" not in REVIEW.read_text(encoding="utf-8")


def test_on_completion_clears_after_the_last_phase():
    """§ On Completion places its clear after the close step's last-phase write."""
    completion = _section(REVIEW, "On Completion", level=2)
    assert '"3"' in completion
    assert '"4"' in completion
    assert "Close the review" in completion


def test_the_next_step_table_reads_the_reviewer_phases():
    """48's R1 and R3: 2 reports, 3 and 4 hand the user the pick."""
    row = next(
        line
        for line in ORCHESTRATOR.read_text(encoding="utf-8").splitlines()
        if line.startswith("| review |")
    )
    assert "`2` report the findings" in row, row
    assert "`3` read the findings and pick what to act on" in row, row
    assert (
        "`4` read the findings and the trace verdict, and pick what to act on" in row
    ), row


def test_the_user_guide_shows_the_reviewer_at_phase_3():
    """The guide's Step 5 row reads what the reviewer now records (48's R1)."""
    step_5 = _section(GUIDE, "Step 5")
    assert "[ivy] minip* · review/reviewer · phase 3" in step_5
    assert "review/reviewer · phase 2" not in step_5


def test_the_contract_keeps_one_review_example():
    """P1.2: the Phase 4 line repeats the experimenter example's shape, so §8 does not gain it."""
    examples = _contract_section(8)
    assert f"`{PHASE_3_LINE}`" in examples
    assert "[ivy-review] Phase 4" not in examples


def test_the_line_follows_the_clear_wherever_the_order_is_stated():
    """P2: §5's steps clear first and print second; §8 and the marker table said the opposite."""
    steps = _contract_section(5)
    assert steps.index('1. `ivy_workflow_state(action="clear"') < steps.index(
        "2. Emit the user-facing terminal-state message"
    )
    examples = _contract_section(8)
    assert "MUST emit a one-liner after its `clear_active_workflow` call" in examples
    assert "one-liner before" not in examples
    # Two rows carry the prefix; the terminal line's is the skill-internal one.
    row = _line(
        OUTPUT_STYLE.read_text(encoding="utf-8"),
        "| `[ivy-journal]` | (skill-internal) |",
    )
    assert "after clearing active-workflow" in row, row
    assert "before clearing active-workflow" not in row, row


def test_the_meta_workflow_clears_before_its_line():
    """P2's third copy, an instruction: the meta workflow printed its line and then cleared."""
    close = _line(META.read_text(encoding="utf-8"), "Update workflow state via")
    assert close.index('action="clear"') < close.index(
        "[ivy-meta] Phase 3 SHIP."
    ), close
    assert "SHIP.` then clear" not in close, close
