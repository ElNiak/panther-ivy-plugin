"""Tests for hooks/scripts/project_md_state.py."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
G5_PROMPT = PLUGIN_ROOT / "skills/ivy/references/critic_prompts/g5_trace.md"
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.project_md_state import (  # noqa: E402
    IDLE_PHASE,
    PROJECT_MD_KEYS,
    VALID_IUT_VERDICT,
    ProjectMdSchemaError,
    load_project_md,
    write_project_md,
)
from lib.workflow_state.context import _EVENT_VALUE_ENUMS  # noqa: E402


def _idle_state(protocol: str = "bgp") -> dict:
    return {
        "protocol": protocol,
        "version": "rfc4271",
        "mode": "idle",
        "phase": IDLE_PHASE,
        "journal_pointer": ".panther-ivy/workflow-journal.yaml#null",
        "last_verify": {"status": "NOT_RUN", "timestamp": None, "isolate": None},
        "rfc_sections_covered": [],
        "open_counterexamples": [],
        "last_iut_run": None,
    }


def test_schema_keys_locked():
    assert PROJECT_MD_KEYS == frozenset(
        {
            "protocol",
            "version",
            "mode",
            "phase",
            "journal_pointer",
            "last_verify",
            "rfc_sections_covered",
            "open_counterexamples",
            "last_iut_run",
        }
    )


def test_roundtrip_idle_state(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    write_project_md(target, state)
    loaded = load_project_md(target)
    assert loaded == state


def test_load_rejects_unknown_mode(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["mode"] = "refactor"
    target.write_text(
        "---\n"
        + "\n".join(f"{k}: {v!r}" for k, v in state.items())
        + "\n---\n"
    )
    with pytest.raises(ProjectMdSchemaError, match="mode"):
        load_project_md(target)


def test_load_rejects_empty_phase(tmp_path):
    target = tmp_path / "PROJECT.md"
    write_path = target
    write_path.write_text(
        "---\nprotocol: bgp\nversion: rfc4271\nmode: idle\nphase: ''\n"
        "journal_pointer: '.panther-ivy/workflow-journal.yaml#null'\n"
        "last_verify:\n  status: NOT_RUN\n  timestamp: null\n  isolate: null\n"
        "rfc_sections_covered: []\nopen_counterexamples: []\n"
        "last_iut_run: null\n---\n"
    )
    with pytest.raises(ProjectMdSchemaError, match="phase must be a non-empty string"):
        load_project_md(target)


def test_load_rejects_a_deferred_layers_key(tmp_path):
    """A deferred layer is a work ticket marked deferred, so PROJECT.md has no list of them.

    A file rendered before the key went still carries it and is refused until
    the renderer writes it again.
    """
    target = tmp_path / "PROJECT.md"
    write_project_md(target, _idle_state())
    head, fence, tail = target.read_text().rpartition("---\n")
    target.write_text(f"{head}deferred_layers: []\n{fence}{tail}")
    with pytest.raises(ProjectMdSchemaError, match="unknown keys: \\['deferred_layers'\\]"):
        load_project_md(target)


def test_load_rejects_missing_keys(tmp_path):
    target = tmp_path / "PROJECT.md"
    target.write_text(
        "---\nprotocol: bgp\nmode: idle\nphase: 0\n---\n"
    )
    with pytest.raises(ProjectMdSchemaError, match="missing keys"):
        load_project_md(target)


def test_load_rejects_unknown_keys(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["bogus_field"] = "x"
    with pytest.raises(ProjectMdSchemaError, match="unknown keys"):
        write_project_md(target, state)


def test_load_rejects_no_frontmatter(tmp_path):
    target = tmp_path / "PROJECT.md"
    target.write_text("just a body, no frontmatter\n")
    with pytest.raises(ProjectMdSchemaError, match="frontmatter"):
        load_project_md(target)


def test_write_creates_parent_dir(tmp_path):
    target = tmp_path / "deep" / "nested" / "PROJECT.md"
    write_project_md(target, _idle_state())
    assert target.exists()


def test_last_iut_run_can_be_null(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["last_iut_run"] = None
    write_project_md(target, state)
    loaded = load_project_md(target)
    assert loaded["last_iut_run"] is None


def test_last_iut_run_with_valid_verdict(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["last_iut_run"] = {
        "iut": "frr",
        "verdict": "NO_VIOLATION_FOUND",
        "timestamp": "2026-05-02T10:00:00Z",
    }
    write_project_md(target, state)
    loaded = load_project_md(target)
    assert loaded["last_iut_run"]["verdict"] == "NO_VIOLATION_FOUND"


def test_mode_idle_with_nonzero_phase_rejected(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["phase"] = "4"
    with pytest.raises(ProjectMdSchemaError, match="mode=idle requires phase='0'"):
        write_project_md(target, state)


def test_a_workflow_mode_at_the_opening_phase_is_valid(tmp_path):
    """A workflow that has just started sits at phase "0": none is finished yet."""
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["mode"] = "build"
    state["phase"] = IDLE_PHASE
    write_project_md(target, state)
    loaded = load_project_md(target)
    assert (loaded["mode"], loaded["phase"]) == ("build", IDLE_PHASE)


def test_mode_build_with_valid_phase_accepted(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["mode"] = "build"
    state["phase"] = "4"
    write_project_md(target, state)
    loaded = load_project_md(target)
    assert loaded["mode"] == "build"
    assert loaded["phase"] == "4"


def test_last_iut_run_rejects_invalid_verdict(tmp_path):
    target = tmp_path / "PROJECT.md"
    state = _idle_state()
    state["last_iut_run"] = {"iut": "frr", "verdict": "BOGUS", "timestamp": None}
    with pytest.raises(ProjectMdSchemaError, match="last_iut_run.verdict"):
        write_project_md(target, state)


def test_the_iut_verdicts_are_the_journals_verdict_set():
    """PROJECT.md accepts exactly the IUT verdicts the journal accepts.

    The set is the journal's own ``iut_result`` verdict table, read rather than
    typed a second time, so a verdict added there reaches ``last_iut_run``. An
    equal copy is not enough: it would stay behind when the table changes.
    """
    assert VALID_IUT_VERDICT is _EVENT_VALUE_ENUMS["iut_result"]["verdict"]


def test_a_run_that_did_not_test_the_iut_is_an_iut_verdict():
    """PROJECT.md shows such a run, so it never keeps the verdict of an older one."""
    assert "INCONCLUSIVE" in VALID_IUT_VERDICT


def test_each_shipped_line_that_lists_the_iut_verdicts_lists_them_all():
    """A list that misses a verdict sends a run to the wrong word.

    A line that names both crash verdicts and the clean one lists the set; a line
    that names fewer of them speaks of those alone.
    """
    listing = {"NO_VIOLATION_FOUND", "TESTER_CRASH", "IUT_CRASH"}
    seen = []
    for folder in (".claude/rules", "agents", "skills", "styles"):
        for path in sorted((PLUGIN_ROOT / folder).rglob("*.md")):
            for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                if not all(verdict in line for verdict in listing):
                    continue
                name = path.relative_to(PLUGIN_ROOT).as_posix()
                missing = sorted(v for v in VALID_IUT_VERDICT if v not in line)
                assert not missing, f"{name}:{number} leaves out {missing}"
                seen.append(name)
    assert {
        ".claude/rules/journaling-writers.md",
        ".claude/rules/journaling-internals.md",
        "skills/experiment-ops/SKILL.md",
        "skills/ivy/references/critic_prompts/g5_trace.md",
        "styles/overlays/experiment.md",
    } <= set(seen)


def test_the_g5_prompt_lists_exactly_the_iut_verdicts():
    """A trace critic looks for the run's verdict in this list, so it holds no other word."""
    prompt = G5_PROMPT.read_text(encoding="utf-8")
    field = "`detailed_results.ivy_tester.verdict` enum "
    assert prompt.count(field) == 1
    listed = re.match(r"`\w+`(?:\|`\w+`)*", prompt.split(field, 1)[1])
    assert listed, "the G5 prompt lists no verdict after its verdict field"
    assert set(re.findall(r"\w+", listed.group())) == VALID_IUT_VERDICT


def test_the_g5_prompt_judges_each_iut_verdict_and_no_other():
    """Each verdict opens a case, and no case names a word that no run has."""
    prompt = G5_PROMPT.read_text(encoding="utf-8")
    cases = prompt.split("### Edge cases\n", 1)[1].split("</check_procedure>", 1)[0]
    judged = [
        line for line in cases.splitlines() if line.startswith("- If the verdict is ")
    ]
    opening = " ".join(line.split(",", 1)[0] for line in judged)
    assert set(re.findall(r"`([A-Z_]+)`", opening)) == VALID_IUT_VERDICT
    votes = {"SOUND", "UNSOUND", "ABSTAIN"}
    assert set(re.findall(r"`([A-Z_]+)`", "".join(judged))) - votes == VALID_IUT_VERDICT


def test_the_g5_prompt_tells_an_untested_run_from_a_vote_that_abstains():
    """A run that did not test the implementation is a verdict to check, not an abstention."""
    prompt = G5_PROMPT.read_text(encoding="utf-8")
    for words in (
        "exercises the behaviour under test and all five streams agree, return `SOUND`",
        "the run did not test the IUT: return `UNSOUND` (`#500`)",
        "Return `UNSOUND` (`#500`) when they show a violation or a crash",
        "generator guard of the tester is such a cause, not a violation",
        "or from the first two if step 2 stopped you",
        "Unless step 2 stopped you, an analysis made without reading `ivy_tester.log`",
        "Return `SOUND` when the streams confirm that",
        "Never return `ABSTAIN` because the run is `INCONCLUSIVE`",
    ):
        assert words in prompt, words


def test_the_glossary_names_each_iut_verdict():
    """The glossary calls the set closed, so its list is the journal's."""
    glossary = (PLUGIN_ROOT.parent.parent / "CONTEXT.md").read_text(encoding="utf-8")
    entry = glossary.split("\n**IUT verdict**:\n", 1)[1].split("\n\n", 1)[0]
    closed_set = entry.split("One of a closed set:", 1)[1].split(". ", 1)[0]
    missing = sorted(v for v in VALID_IUT_VERDICT if f"**{v}**" not in closed_set)
    assert not missing, f"the glossary's IUT verdict leaves out {missing}"
