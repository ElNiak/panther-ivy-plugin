"""The texts around the trace gate say what its critic prompt says.

The prompt asks whether the run's reported verdict is right. The rule row that
explains a vote, and the catalog entry a critic cites, are read by a person who
never sees the prompt.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _read(relative: str) -> str:
    return (PLUGIN_ROOT / relative).read_text(encoding="utf-8")


def _g5_meaning(verdict: str) -> str:
    section = _read(".claude/rules/gate-verdicts.md").split("\n### G5 ", 1)[1].split("\n### ", 1)[0]
    (row,) = [line for line in section.splitlines() if line.startswith(f"| {verdict}")]
    return row.split("|")[2].strip()


def test_the_trace_gate_judges_whichever_verdict_the_run_reported():
    """A run that rightly reports a violation leaves the model's path, and is SOUND all the same."""
    assert _g5_meaning("SOUND") == "The streams bear out the run's reported verdict, whichever it is."
    unsound = _g5_meaning("UNSOUND")
    assert unsound.startswith("The streams do not bear out the run's reported verdict. ")
    assert "The cite must reference the *spec* file:line" in unsound


def test_the_entry_the_prompt_cites_covers_every_case_it_is_cited_for():
    prompt = _read("skills/ivy/references/critic_prompts/g5_trace.md")
    assert "the trace never exercises the behaviour under test" in prompt
    assert "a violation or a crash that the verdict misses" in prompt
    catalog = _read("skills/verification-failures/references/verifier_patterns.md")
    entry = catalog.split("\n### #500: ", 1)[1].split("</catalog_entry>", 1)[0]
    trigger = entry.split("- **Trigger:**", 1)[1].split("\n- **", 1)[0]
    assert "without opening `logs/ivy_tester/ivy_tester.log`" in trigger
    assert "the trace never exercises the behaviour under test" in trigger
    assert "shows a violation or a crash that the verdict misses" in trigger
    check = entry.split("- **What to check:**", 1)[1].split("\n- **", 1)[0]
    assert "a run without them did not test the IUT" in check


def test_no_text_sends_a_reader_to_a_result_file_no_run_writes():
    """PANTHER writes a tester's verdict to `analysis/<tester>_results.json`."""
    wrong = re.compile(r"test[-_]results\.yaml")
    texts = [
        path
        for folder in ("agents", "commands", "skills", "styles", "output-styles", ".claude/rules")
        for path in sorted((PLUGIN_ROOT / folder).rglob("*.md"))
    ]
    assert len(texts) > 50, len(texts)
    found = [
        str(path.relative_to(PLUGIN_ROOT))
        for path in texts
        if wrong.search(path.read_text(encoding="utf-8"))
    ]
    assert not found, f"these texts name a result file that no run writes: {found}"


def test_who_reports_a_run_names_the_file_that_holds_its_verdict():
    """The experimenter cites it, and the loop takes the verdict from it."""
    schema = _read("agents/ivy-experimenter-agent.md").split("\n## Output schema\n", 1)[1]
    (cites,) = [line for line in schema.splitlines() if '"evidence_paths"' in line]
    assert "analysis/ivy_tester_results.json" in cites
    overlay = " ".join(_read("styles/overlays/experiment.md").split())
    assert (
        "from the run's `analysis/ivy_tester_results.json`, or the class the trace analysis gave it "
        "when the two differ" in overlay
    )
