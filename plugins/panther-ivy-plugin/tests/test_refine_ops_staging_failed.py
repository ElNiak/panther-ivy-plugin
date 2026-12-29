"""The refine skill reads a compile-folder failure at compile as no compile at all.

Every ``ivy_compile`` runs in its own compile folder. When it cannot be prepared --
the test's workspace puts it in a layer the server has no layer folder linking it
for yet, or linking fails -- the compile is refused as ERROR ``staging_failed``:
the compiler never ran and nothing in the model is wrong. The refiner says so and
recompiles once the server is ready; it never sends that result to the diagnose
branch. When the cause repeats it hands the question back, since it cannot ask.
The tool catalog's ``ivy_compile`` entry names the reason.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"
CATALOG = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"

BRANCH = "#### On a staging failure"
HOST_HEADER = "#### On a missing host header"
COMPILE_FAIL = "#### On compile FAIL"


def _between(text: str, start: str, end: str) -> str:
    assert start in text, f"missing: {start}"
    head = text.index(start)
    assert end in text[head:], f"missing after {start!r}: {end}"
    return text[head : text.index(end, head)]


def _phase_3() -> str:
    skill = SKILL.read_text(encoding="utf-8")
    return _between(skill, "### Phase 3 — Compile", "### Phase 4 — Execute")


def _branch() -> str:
    return " ".join(_between(_phase_3(), BRANCH, HOST_HEADER).split())


def test_phase_3_reads_a_staging_failure_before_the_compile_fail_branch() -> None:
    phase_3 = _phase_3()
    assert phase_3.count(BRANCH) == 1
    assert phase_3.index(BRANCH) < phase_3.index(COMPILE_FAIL)


def test_the_branch_names_staging_failed_and_nothing_compiled() -> None:
    branch = _branch()
    assert "A result whose `outcome` reads ERROR `staging_failed`" in branch
    assert "nothing was compiled" in branch


def test_the_branch_never_sends_the_result_to_the_diagnose_branch() -> None:
    branch = _branch()
    assert "Nothing in the model is wrong" in branch
    assert "does not take the diagnose branch" in branch
    assert "does not count against the Phase 7 attempt counter" in branch
    other = " ".join(_between(_phase_3(), HOST_HEADER, COMPILE_FAIL).split())
    assert "An ERROR `staging_failed` never takes it" in other


def test_a_cause_that_repeats_goes_back_as_a_question_the_terminal_state_lists() -> None:
    hint = "`ask the user: rebuild the index for <test_file>?`"
    branch = _branch()
    assert f"If the same cause repeats, stop at Phase 3 (\"Stopping at Phase 3\" below) with the hint {hint}" in branch
    assert "ask the user to" not in branch
    skill = SKILL.read_text(encoding="utf-8")
    assert f"- {hint} (Phase 3" in _between(skill, "## Terminal state", "## Failure recovery")
    overlay = (PLUGIN_ROOT / "styles" / "overlays" / "refine.md").read_text(encoding="utf-8")
    (row,) = [line for line in overlay.splitlines() if line.startswith("| Phase 3 stopped on a compile folder")]
    assert "| nobody until the user answers |" in row


def test_the_catalog_names_error_staging_failed_for_ivy_compile() -> None:
    catalog = CATALOG.read_text(encoding="utf-8")
    entry = _between(catalog, "### ivy_compile", "### ivy_model_info")
    assert "staging_failed?" in entry
    assert "reads ERROR `staging_failed`" in entry
    assert "- ERROR `staging_failed`:" in entry
