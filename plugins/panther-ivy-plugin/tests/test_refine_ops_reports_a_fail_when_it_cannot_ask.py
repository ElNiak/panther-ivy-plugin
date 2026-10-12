"""A refiner that cannot ask reports its diagnosis and stops.

The refiner agent holds no ``AskUserQuestion``: Claude Code removes it from every
subagent. So the Phase 6 checkpoint and the Phase 7 fix-strategy briefing never
reach the user, and a refiner that waited for an answer, or took the first option
itself, would act on a fix nobody chose. On every route into Phase 6 it writes the
diagnosis and the briefing into its reply, requests no fix and returns a ``null``
hint; the loop relays the briefing and dispatches no builder. A dispatch that
carries the fix the user chose resumes at Phase 7, where the attempt cap counts it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"
THE_LOOP = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
OVERLAY = PLUGIN_ROOT / "styles" / "overlays" / "refine.md"

CANNOT_ASK = "#### When you cannot ask"
GATE_CHECKPOINT = "#### Gate checkpoint"
USERS_FIX = "the fix the user chose"


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"missing: {start}"
    head = text.index(start)
    assert end in text[head:], f"missing after {start!r}: {end}"
    return text[head : text.index(end, head)]


def _flat(text: str) -> str:
    return " ".join(text.split())


def _skill() -> str:
    return SKILL.read_text(encoding="utf-8")


def _phase_6() -> str:
    return _between(_skill(), "### Phase 6 — Diagnose", "### Phase 7 — Fix loop")


def _section() -> str:
    return _flat(_between(_phase_6(), CANNOT_ASK, "#### Post-Edit workspace-scope"))


def test_phase_6_holds_the_section_after_the_gate_checkpoint() -> None:
    phase_6 = _phase_6()
    assert CANNOT_ASK in phase_6
    assert phase_6.index(GATE_CHECKPOINT) < phase_6.index(CANNOT_ASK)


def test_the_section_reports_the_diagnosis_and_stops() -> None:
    section = _section()
    assert "holds no `AskUserQuestion`" in section
    assert "Write your diagnosis and the Situation Briefing — Fix Strategy into your reply" in section
    assert "apply and request no fix" in section
    assert "Do not wait" in section


def test_the_section_writes_phase_6_clears_and_returns_a_null_hint() -> None:
    section = _section()
    assert 'workflow="refine", phase="6"' in section
    assert 'outcome="completed"' in section
    assert "set `next_dispatch_hint` to `null`" in section


def test_the_section_puts_a_structural_fix_in_the_briefing() -> None:
    assert "a structural fix included" in _section()


def test_a_dispatch_carrying_the_users_fix_resumes_at_phase_7() -> None:
    section = _section()
    assert f"Unless your dispatch carries {USERS_FIX}" in section
    assert "resume at Phase 7" in section


def test_the_structural_exit_defers_to_the_section() -> None:
    structural = _flat(_between(_phase_6(), "#### Structural fixes", "#### Counterexample"))
    assert '"When you cannot ask"' in structural
    assert "`next_dispatch_hint` `null`" in structural


def test_the_phase_7_fix_request_needs_the_users_choice() -> None:
    step_2 = _flat(_between(_skill(), "#### Step 2: Apply the fix", "#### Step 3: Re-verify"))
    assert f"only when your dispatch carries {USERS_FIX}" in step_2


def test_the_terminal_gate_ties_the_fix_hint_to_the_users_choice() -> None:
    terminal = _between(_skill(), "## Terminal state", "## Failure recovery")
    gate = _flat(_between(terminal, "<HARD-GATE>", "</HARD-GATE>"))
    assert "normal Phase 7 exit when refine-ops runs inside the read-only refiner agent" not in gate
    assert f"when the dispatch carries {USERS_FIX}" in gate
    assert '`null` (nothing more asked, or the refiner could not ask' in gate


def test_on_completion_and_the_red_flag_name_the_users_choice() -> None:
    skill = _skill()
    on_completion = _flat(_between(skill, "## On Completion", "## Terminal state"))
    assert f"or {USERS_FIX} needs the builder" in on_completion
    rows = [line for line in skill.splitlines() if "inline-Edit the .ivy file" in line]
    assert len(rows) == 1
    assert f"only when the dispatch carries {USERS_FIX}" in rows[0]


def test_the_loop_relays_a_null_hint_and_dispatches_no_builder() -> None:
    text = THE_LOOP.read_text(encoding="utf-8")
    returns = _flat(_between(text, "## When a specialist returns", "## Knowledge questions"))
    assert "A refiner that diagnosed a fix cannot edit, so the builder applies it" not in returns
    assert f"A refiner dispatched with {USERS_FIX}" in returns
    assert "dispatch no builder" in returns
    assert "to resume at Phase 7" in returns


def test_the_hand_off_table_holds_the_null_row() -> None:
    table = _between(OVERLAY.read_text(encoding="utf-8"), "## Hand-off table", "## Specialist sections")
    rows = [line for line in table.splitlines() if line.startswith("| ")]
    null_rows = [row for row in rows if "hint `null`" in row]
    assert len(null_rows) == 1
    assert null_rows[0].split("|")[2].strip() == "nobody"
    assert not any(row.startswith("| FAIL, diagnosed fix at a known site |") for row in rows)
    assert any("ivy-refiner-agent, resuming at Phase 7" in row for row in rows)
