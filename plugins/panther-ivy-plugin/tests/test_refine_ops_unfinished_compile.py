"""The refine skill diagnoses only a FAIL, of a compile or of a verify.

A FAIL ``diagnostic_error`` is the one compile result in which Ivy or the C++ build
rejected the model. A compile that did not finish (every INCOMPLETE) and a tool
failure (every ERROR with no branch of its own) decided nothing about the model, so
the refiner never diagnoses either, never counts either as a Phase 7 fix attempt,
and never verifies after either: the Phase 4 gate keeps its one exception. Each
reason gets its own action: a crash or a full queue recompiles once, a timeout is
not recompiled since the same budget repeats it and the reply names the key that
raises it, refine's own bad path is corrected once, and an interpreter that cannot
run Ivy stops refine and names triage. A stop ends as Phase 7's abandon does. The
toolkit's references give ``ivy_compile``'s budget as the key that sets it.

A verify that did not finish or could not run stops Phase 4 the same way, except that
its budget is an argument of the call. A VACUOUS verify finished and proved nothing: it
is no pass, and G4 is owed on it.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.outcome_contract import ERROR, INCOMPLETE, REASONS_BY_STATUS  # noqa: E402

SKILL = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"
DIAGNOSIS = SKILL.parent / "references" / "failure-diagnosis.md"
REFINER = PLUGIN_ROOT / "agents" / "ivy-refiner-agent.md"
OVERLAY = PLUGIN_ROOT / "styles" / "overlays" / "refine.md"
REFERENCES = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references"
CATALOG = REFERENCES / "tool-catalog.md"
ERRORS = REFERENCES / "error-reference.md"
TIMING = REFERENCES / "timing-and-concurrency.md"

HOST_HEADER = "#### On a missing host header"
UNFINISHED = "#### On a compile that did not finish"
TOOL_FAILURE = "#### On a tool failure"
COMPILE_FAIL = "#### On compile FAIL"
STOP = "**Stopping at Phase 3.**"
NO_VERDICT = "#### On a verify that gives no verdict"
VACUOUS = "#### On VACUOUS"
NOT_THE_MODEL = (
    "never takes the diagnose branch",
    "never counts a Phase 7 attempt",
    "never reaches Phase 4",
)


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"missing: {start}"
    head = text.index(start)
    assert end in text[head:], f"missing after {start!r}: {end}"
    return text[head : text.index(end, head)]


def _flat(text: str) -> str:
    return " ".join(text.split())


def _skill() -> str:
    return SKILL.read_text(encoding="utf-8")


def _phase_3() -> str:
    return _between(_skill(), "### Phase 3 — Compile", "### Phase 4 — Execute")


def _unfinished() -> str:
    return _flat(_between(_phase_3(), UNFINISHED, TOOL_FAILURE))


def _tool_failure() -> str:
    return _flat(_between(_phase_3(), TOOL_FAILURE, STOP))


def _stop() -> str:
    return _flat(_between(_phase_3(), STOP, COMPILE_FAIL))


def test_both_branches_sit_after_the_host_header_and_before_compile_fail() -> None:
    phase_3 = _phase_3()
    assert phase_3.count(UNFINISHED) == 1
    assert phase_3.count(TOOL_FAILURE) == 1
    order = [phase_3.index(h) for h in (HOST_HEADER, UNFINISHED, TOOL_FAILURE, COMPILE_FAIL)]
    assert order == sorted(order)


@pytest.mark.parametrize("branch", ["unfinished", "tool_failure"])
def test_neither_branch_touches_the_model(branch: str) -> None:
    text = _unfinished() if branch == "unfinished" else _tool_failure()
    for phrase in NOT_THE_MODEL:
        assert phrase in text, phrase


def test_a_compile_that_did_not_finish_is_handled_per_reason() -> None:
    branch = _unfinished()
    assert "A result whose `outcome` reads INCOMPLETE" in branch
    assert "`aborted`" in branch
    assert "`queue_timeout`" in branch
    assert "recompile once" in branch
    assert "or the Ivy engine ended while it ran, as the message then says" in branch
    timeout = _between(branch, "- `timeout`", "- `still_computing`")
    assert "do not recompile" in timeout
    for name in ("`compile_timeout`", "`.ivy-lsp.yaml`", "`/mcp`", "a fresh session"):
        assert name in timeout, name
    assert "`cancelled`: stop at Phase 3 at once" in branch
    assert "A second INCOMPLETE on the same test stops refine at Phase 3" in branch


def test_a_compile_whose_reply_is_lost_is_not_started_a_second_time() -> None:
    """The first may still run, and no later call is answered from it."""
    lost = _between(_unfinished(), "- `still_computing`", "- `cancelled`")
    assert "the reply was lost while the engine lives" in lost
    assert "stop at Phase 3 at once" in lost
    assert "`**Recoverable**: false`" in lost
    assert 'ivy_status(mode="progress")' in lost


def test_a_tool_failure_is_handled_per_reason() -> None:
    branch = _tool_failure()
    refused = _between(branch, "- `invalid_argument` or `file_not_found`", "- `ivy_crashed`")
    assert "a parameter or a value the tool does not take" in refused
    assert "refine's own mistake" in refused
    assert "`relative_path` against the workspace root" in refused
    assert "recompile once" in refused
    assert "A second refused call stops refine at Phase 3" in refused
    crashed = _between(branch, "- `ivy_crashed`", "- `internal_error`")
    assert "stop at Phase 3 at once" in crashed
    internal = _between(branch, "- `internal_error`", "- `environment_missing`")
    assert "the server's own fault" in internal
    assert "refine's own mistake" not in internal
    assert "stop at Phase 3 at once" in internal
    interpreter = branch[branch.index("- `environment_missing`") :]
    assert "`environment_missing` with no diagnostics" in interpreter
    assert "`ivy_install_mismatch`" in interpreter
    assert "stop at Phase 3 at once" in interpreter
    assert "`next_dispatch_hint` to `triage: <the reason> on <test_file>`" in interpreter


def test_a_stop_at_phase_3_ends_as_the_phase_7_abandon_does() -> None:
    stop = _stop()
    assert 'progress{kind: "escalation"' in stop
    assert "`[ivy-refine] Phase 3 INCOMPLETE (<reason>).`" in stop
    assert "`[ivy-refine] Phase 3 ERROR (<reason>).`" in stop
    assert "On Completion" in stop
    assert 'outcome="completed"' in stop
    assert "The hint is the one its branch names, or `null`" in stop


def _phase_4_branch(start: str, end: str) -> str:
    phase_4 = _between(_skill(), "### Phase 4 — Execute", "### Phase 6 — Diagnose") + "### end"
    return _flat(_between(phase_4, start, end))


def test_a_verify_without_a_verdict_is_handled_per_reason() -> None:
    branch = _phase_4_branch(NO_VERDICT, VACUOUS)
    assert "A result whose `outcome` reads INCOMPLETE or ERROR is no verdict on the model" in branch
    assert "Read its `reason`, as in Phase 3:" in branch
    for phrase in ("never takes the diagnose branch", "never counts a Phase 7 attempt", "owes no G4"):
        assert phrase in branch, phrase
    again = _between(branch, "- `aborted` or `queue_timeout`", "- `invalid_argument`")
    assert "verify once more" in again
    assert "the Ivy engine ended" in again and "no run is left" in again
    refused = _between(branch, "- `invalid_argument`, `file_not_found` or `unknown_action`", "- `timeout`")
    assert "correct" in refused and "verify once more" in refused
    timeout = _between(branch, "- `timeout`", "- `still_computing`")
    assert "a larger `timeout`" in timeout
    assert "compile_timeout" not in timeout
    assert "The tool refuses one above its own budget" in timeout
    lost = _between(branch, "- `still_computing`", "- `environment_missing`")
    assert "a reply that reads `**Recoverable**: false` stops refine at once" in lost
    assert "Else make the same call again" in lost
    assert "engine ended" not in lost
    interpreter = _between(branch, "- `environment_missing` or `ivy_install_mismatch`", "- `ivy_crashed`")
    assert "stop at once" in interpreter
    assert "the hint `triage: <the reason> on <test_file>`" in interpreter
    others = _between(branch, "- `ivy_crashed`, `internal_error`, `cancelled` or any other reason", "A second result")
    assert "stop at once" in others
    assert "A second result without a verdict on the same test stops refine too" in branch
    assert "Only when both replies were lost is the call looked into first, as above" in branch


def test_a_verify_lost_after_the_engine_ended_is_looked_up_too() -> None:
    """The second call is a whole new run, which may still finish on the living engine."""
    branch = _phase_4_branch(NO_VERDICT, VACUOUS)
    both = _between(branch, "Only when both replies were lost", "A stop ends as")
    assert "the second reads `still_computing` with `**Recoverable**: true`" in both
    assert "the first read so too, or said that the Ivy engine ended" in both


def test_a_verify_lost_twice_is_looked_up_before_one_last_call() -> None:
    branch = _phase_4_branch(NO_VERDICT, VACUOUS)
    lost = _between(branch, "- `still_computing`", "- `environment_missing`")
    second = lost[lost.index("When that reply is lost too") :]
    assert 'ask `ivy_status(mode="progress")`' in second
    assert "`ivy_verify`, the same file and `isolate`" in second
    assert "One of them in flight, or the last one `done`: make the same call once more" in second
    assert "stop if it gives no verdict either" in second
    assert "what the table showed, or that no table came." in second
    assert "  - mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status\n" in REFINER.read_text(encoding="utf-8")


def test_the_error_reference_also_looks_before_a_third_call() -> None:
    section = _between(ERRORS.read_text(encoding="utf-8"), "## 9. Sidecar Delegation Failure", "\n6. ")
    lost = _between(section, "\n2. A call that was sent and then lost", "\n3. ")
    assert 'When that reply is lost too, look at `ivy_status(mode="progress")` first' in lost
    assert "still in flight or `done`" in lost
    assert "A `done` run may have kept no result" in lost
    assert "for `progress_retention` seconds after the run finishes (900 by default)" in lost
    assert "can then start a second run and take as long as the first" in lost
    assert "`aborted` and no `**Recoverable**` line" in lost
    assert "make the same call once more" in lost
    assert "When that second reply is lost with `**Recoverable**: true`, look it up first in the same way" in lost


def test_the_verify_branch_names_reasons_the_outcome_contract_has() -> None:
    known = REASONS_BY_STATUS[INCOMPLETE] | REASONS_BY_STATUS[ERROR]
    named = {
        name
        for line in _between(_skill(), NO_VERDICT, VACUOUS).splitlines()
        if line.startswith("- ")
        for name in re.findall(r"`(\w+)`", line.split(":", 1)[0])
    }
    assert len(named) >= 10
    assert named <= known, named - known


def test_a_stop_at_phase_4_ends_as_one_at_phase_3_does() -> None:
    branch = _phase_4_branch(NO_VERDICT, VACUOUS)
    assert '"Stopping at Phase 3" says' in branch
    assert "`[ivy-refine] Phase 4 INCOMPLETE (<reason>).`" in branch
    assert "`[ivy-refine] Phase 4 ERROR (<reason>).`" in branch
    assert 'The flag keeps phase `"3"`' in branch
    assert "A cut run may already list a failed check: name it in your reply." in branch


def test_a_vacuous_verify_is_no_pass_and_owes_g4() -> None:
    branch = _phase_4_branch(VACUOUS, "### end")
    assert set(re.findall(r"`(\w+)` \(", branch)) == {"empty_scope", "no_obligations"}
    assert "It is no pass" in branch
    assert "takes no diagnose branch" in branch
    assert 'phase="4"' in branch
    assert "`[ivy-refine] Phase 4 VACUOUS (G4 owed).`" in branch
    assert "the hint is `null`" in branch
    owed = _phase_4_branch("#### G4 is owed", "The load-bearing purpose")
    assert "reads PASS, FAIL or VACUOUS makes G4 owed" in owed
    assert "when an `ivy_verify` reads PASS, FAIL or VACUOUS" in DIAGNOSIS.read_text(encoding="utf-8")


def test_the_terminal_gate_allows_the_triage_hint() -> None:
    terminal = _between(_skill(), "## Terminal state", "## Failure recovery")
    gate = _flat(_between(terminal, "<HARD-GATE>", "</HARD-GATE>"))
    assert "- `triage: <the reason> on <test_file>` (Phase 3 or 4 stopped" in gate
    nothing_more = gate[gate.index("- `null`") :]
    assert "Phase 3 or 4 stopped on a branch that names no hint" in nothing_more
    assert "a VACUOUS verify" in nothing_more


def test_the_process_flow_stops_at_compile_and_at_verify() -> None:
    flow = _between(_skill(), "## Process Flow", "## Journal Requirements")
    assert "compile -> done [" in flow
    assert "verdict -> done [" in flow


def test_the_hand_off_table_routes_a_stop_at_compile_or_at_verify() -> None:
    overlay = OVERLAY.read_text(encoding="utf-8")
    table = _between(overlay, "## Hand-off table", "## Specialist sections")
    rows = [line for line in table.splitlines() if line.startswith("| Phase 3 or 4 stopped")]
    triage = [row for row in rows if "`triage:` hint" in row]
    assert len(triage) == 1
    assert "| ivy-triage-agent |" in triage[0]
    no_hint = [row for row in rows if "with no hint" in row]
    assert len(no_hint) == 1
    assert "| nobody |" in no_hint[0]
    for cause in ("a refused call", "a crash of Ivy", "the server's own fault"):
        assert cause in no_hint[0], cause
    assert "a cut verify may already list a failed check" in no_hint[0]
    (vacuous,) = [line for line in table.splitlines() if line.startswith("| VACUOUS")]
    assert "| nobody |" in vacuous


def test_the_journal_note_says_when_a_verify_row_reads_error() -> None:
    """Ivy can refuse the isolate, or die, after the run began, so a row is written."""
    note = _between(_skill(), "#### Verify result is journalled by the tool", "#### G4 is owed")
    assert "ERROR with `reason: invalid_argument` when Ivy refused the isolate" in note
    assert "`reason: ivy_crashed` when Ivy itself crashed" in note


def test_the_catalog_gives_the_compile_budget_as_its_key() -> None:
    catalog = CATALOG.read_text(encoding="utf-8")
    entry = _between(catalog, "### ivy_compile", "### ivy_model_info")
    rows = [line for line in entry.splitlines() if line.startswith("| Timeout |")]
    assert len(rows) == 1
    assert "`compile_timeout` + 60" in rows[0]
    assert "`IVY_LSP_TOOL_TIMEOUT_IVY_COMPILE`" in rows[0]
    assert "| Timeout | 360s |" not in entry
    outcome = _flat(_between(entry, "**Outcome.**", "**Errors:**"))
    assert "`compile_timeout`" in outcome
    assert "0 cuts every compile at once" in outcome


def test_the_error_reference_names_the_compile_folder_and_the_budget_key() -> None:
    errors = ERRORS.read_text(encoding="utf-8")
    compile_section = _flat(_between(errors, "## 5. Compilation Failure", "## 6."))
    cause = _between(compile_section, "**Cause:**", "**Recovery")
    assert "the compile folder" in cause
    assert "Ivy's include folder" not in cause
    step_4 = _between(compile_section, "4. If the compile did not finish", "5. If the compile folder")
    assert "`compile_timeout`" in step_4
    assert "a fresh session" in step_4
    timeout_section = _flat(_between(errors, "## 7. Tool Timeout", "## 8."))
    assert "ivy_compile: `compile_timeout` + 60" in timeout_section


def test_the_timing_table_gives_the_compile_budget_as_its_key() -> None:
    rows = [
        line
        for line in TIMING.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `ivy_compile` |")
    ]
    assert len(rows) == 1
    assert "`compile_timeout` + 60" in rows[0]
