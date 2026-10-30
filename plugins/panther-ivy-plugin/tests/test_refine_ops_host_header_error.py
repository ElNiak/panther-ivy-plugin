"""The refine skill reads a missing host header at compile as generation passed.

On a host whose C++ build cannot include a header the generated code names (every
test on the standard library's ``udp_impl`` meets ``linux/if_packet.h`` on a host
without it), ``ivy_compile`` reads ERROR ``environment_missing``: every error
diagnostic is a ``cpp_compiler`` error saying an included file was not found,
although Ivy's front-end check and C++ generation passed. The refiner reads that
one result as passed and verifies; a compile FAIL, and every other result, keeps
the diagnose branch. The same reason on a refusal with no such diagnostic (Ivy not
importable by the server) is not that result. The refiner holds no
``AskUserQuestion``, so its test selection cannot wait for an answer either. The
toolkit's quick reference orders compile before verify, as the refine skill does.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"
CATALOG = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"

PREDICATE = (
    "an ERROR `environment_missing` whose every error diagnostic is a "
    "`cpp_compiler` error saying an included file was not found"
)
BRANCH = "#### On a missing host header"
COMPILE_FAIL = "#### On compile FAIL"
CANNOT_ASK = "#### When you cannot ask"


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"missing: {start}"
    head = text.index(start)
    assert end in text[head:], f"missing after {start!r}: {end}"
    return text[head : text.index(end, head)]


def _skill() -> str:
    return SKILL.read_text(encoding="utf-8")


def _branch() -> str:
    return _between(_skill(), BRANCH, COMPILE_FAIL)


def test_phase_3_reads_a_missing_header_before_the_compile_fail_branch() -> None:
    phase_3 = _between(_skill(), "### Phase 3 — Compile", "### Phase 4 — Execute")
    assert BRANCH in phase_3
    assert phase_3.index(BRANCH) < phase_3.index(COMPILE_FAIL)
    assert "#### On compile ERROR" not in phase_3


def test_the_branch_names_the_one_result_it_reads() -> None:
    assert PREDICATE in " ".join(_branch().split())


def test_the_branch_says_generation_passed_and_moves_to_verify() -> None:
    branch = _branch()
    assert "Ivy's front-end check and C++ generation passed" in branch
    assert "this host cannot build the test binary" in branch
    assert 'phase="3"' in branch
    assert "move to Phase 4" in branch


def test_any_other_compile_result_keeps_the_diagnose_branch() -> None:
    branch = _branch()
    assert "Any other result takes the diagnose branch below" in branch
    assert "`source: ivy_check`" in branch


def test_the_branch_never_calls_a_step_of_ivy_a_stage() -> None:
    assert "stage" not in _branch().lower()


def test_the_phase_4_gate_excepts_that_one_result() -> None:
    phase_4 = _between(_skill(), "### Phase 4 — Execute", "#### Verify result is journalled")
    gate = " ".join(_between(phase_4, "<HARD-GATE>", "</HARD-GATE>").split())
    assert "did not return success" in gate
    assert gate.count(PREDICATE) == 1
    assert "linux/if_packet.h" not in gate


def test_a_refiner_that_cannot_ask_runs_every_test_and_briefs_in_its_reply() -> None:
    phase_2 = _between(_skill(), "### Phase 2 — Test selection", "### Phase 3 — Compile")
    section = _between(phase_2, CANNOT_ASK, "#### Step 3: Update state")
    assert "holds no `AskUserQuestion`" in section
    assert "every test of the protocol" in section
    assert "name each selected test in your reply" in section
    assert "write the Situation Briefing into the reply" in section


def test_the_toolkit_orders_compile_before_verify() -> None:
    rows = [
        line
        for line in CATALOG.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `ivy_compile` |")
    ]
    assert len(rows) == 1
    assert "After verification passes" not in rows[0]
    assert "Before `ivy_verify` in a refine run" in rows[0]
