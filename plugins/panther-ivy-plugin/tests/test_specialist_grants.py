"""What each specialist may call, and what it is denied.

A specialist starts with the tools its agent file lists and no others. A tool
missing from the list is a step of its procedure it cannot take; a tool listed
and never needed is one more thing it can do by mistake. Nothing else in the
plugin reads these lists, so a wrong one shows only in a session.
"""

from __future__ import annotations

import pytest

from tests import _reply  # noqa: F401  (puts hooks/scripts on sys.path)
from tests._agent_files import IVY_TOOLS_PREFIX, SKILLS, specialists

from lib.hook_utils import TOOL_PARAMS  # noqa: E402

pytestmark = pytest.mark.unit

SPECIALISTS = specialists()
#: Tools that Claude Code itself provides.
CLAUDE_CODE_TOOLS = {
    "Bash", "Edit", "Glob", "Grep", "LSP", "Read", "Skill", "ToolSearch", "WebFetch", "Write",
}
READS = {"Read", "Grep", "Glob", "Skill", "ToolSearch"}
EVERY_SPECIALIST = READS | {"ivy_status", "ivy_workspace", "ivy_workflow_state"}

#: Each specialist's own tools, beyond the ones every specialist holds.
OWN_TOOLS = {
    "ivy-builder-agent": {
        "Edit", "Write", "Bash", "ivy_compile", "ivy_diagnostics", "ivy_propagation",
        "ivy_patterns", "ivy_assumptions", "ivy_extract_requirements", "ivy_rfc",
    },
    "ivy-refiner-agent": {"ivy_verify", "ivy_compile", "ivy_diagnostics"},
    "ivy-reviewer-agent": {
        "WebFetch", "ivy_coverage", "ivy_quality", "ivy_extract_requirements", "ivy_rfc",
        "ivy_analysis",
    },
    "ivy-experimenter-agent": {"Bash", "ivy_iut_test", "ivy_diagnostics", "ivy_compile"},
    "ivy-triage-agent": {"Bash", "LSP", "ivy_diagnostics", "ivy_coverage"},
    "ivy-meta-agent": {"Edit", "Write", "Bash"},
}
DENIED = {
    "ivy-builder-agent": set(),
    "ivy-refiner-agent": {"Edit", "Write"},
    "ivy-reviewer-agent": {"Bash", "Edit", "Write"},
    "ivy-experimenter-agent": {"Edit", "Write"},
    "ivy-triage-agent": set(),
    "ivy-meta-agent": set(),
}


def test_the_tables_cover_every_specialist():
    assert set(SPECIALISTS) == set(OWN_TOOLS) == set(DENIED)


@pytest.mark.parametrize("name", sorted(OWN_TOOLS))
def test_a_specialist_holds_the_tools_its_work_needs_and_no_other(name):
    held, expected = SPECIALISTS[name].tools, EVERY_SPECIALIST | OWN_TOOLS[name]
    assert held == expected, (
        f"{name}: missing {sorted(expected - held)}, not expected {sorted(held - expected)}"
    )


@pytest.mark.parametrize("name", sorted(DENIED))
def test_a_specialist_is_denied_what_its_work_must_not_do(name):
    specialist = SPECIALISTS[name]
    assert specialist.denied == DENIED[name]
    assert not specialist.denied & specialist.tools, "a tool is both granted and denied"


def test_no_specialist_can_dispatch_an_agent_or_ask_the_user():
    """The loop makes every dispatch and asks every question."""
    holders = {
        name: sorted(specialist.tools & {"Agent", "Task", "AskUserQuestion"})
        for name, specialist in SPECIALISTS.items()
    }
    assert not any(holders.values()), holders


def test_every_granted_tool_exists():
    """A name nothing provides is dropped without a word when the agent starts."""
    known = CLAUDE_CODE_TOOLS | set(TOOL_PARAMS)
    unknown = {name: sorted(s.tools - known) for name, s in SPECIALISTS.items()}
    assert not any(unknown.values()), unknown
    for path in sorted((SKILLS.parent / "agents").glob("ivy-*-agent.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("  - ") and "ivy_" in line:
                assert line.startswith(f"  - {IVY_TOOLS_PREFIX}"), f"{path.name}: {line}"


def test_each_agent_that_handles_attack_specs_preloads_the_attack_patterns():
    """A builder writes the attack specs a reviewer and an experimenter read."""
    loaded = {n for n, s in SPECIALISTS.items() if "apt-attack-patterns" in s.skills}
    assert loaded == {"ivy-builder-agent", "ivy-reviewer-agent", "ivy-experimenter-agent"}


def test_every_preloaded_skill_exists():
    missing = {
        name: [skill for skill in s.skills if not (SKILLS / skill / "SKILL.md").is_file()]
        for name, s in SPECIALISTS.items()
    }
    assert not any(missing.values()), missing


def test_no_specialist_keeps_a_memory_of_its_own():
    """Such a memory gives its agent Edit and Write, whatever else its file says."""
    keeping = {name: s.memory for name, s in SPECIALISTS.items() if s.memory}
    assert not keeping, keeping


def test_the_builder_quotes_an_rfc_through_the_tool_it_holds():
    """It once went through an agent it cannot dispatch and a skill that holds no RFC text."""
    rows = [
        line
        for line in (SKILLS / "scaffold-ops" / "SKILL.md").read_text(encoding="utf-8").splitlines()
        if line.startswith('| "The RFC quote feels right from memory"')
    ]
    assert rows
    for row in rows:
        assert '`ivy_rfc(mode="section", ' in row
        assert "ivy-refiner-agent" not in row and "`methodology` skill" not in row


@pytest.mark.parametrize("name", sorted(OWN_TOOLS))
def test_no_procedure_keeps_a_second_list_of_its_tools(name):
    """The agent file's list is the one that binds, and a copy beside it goes stale unseen."""
    text = (SKILLS / SPECIALISTS[name].procedure / "SKILL.md").read_text(encoding="utf-8")
    assert "\n- **State files:**" in text or "\n- **Called by:**" in text
    assert [line for line in text.splitlines() if line.startswith("- **MCP tools")] == []


@pytest.mark.parametrize(
    ("skill", "phase", "call"),
    [
        ("scaffold-ops", "### Phase 3 ", 'ivy_assumptions(relative_path="<file>", mode="list")'),
        ("scaffold-ops", "### Phase 5 ", 'ivy_patterns(protocol="<protocol>", mode="check")'),
        ("review-ops", "### Phase 2 ", 'ivy_analysis(mode="scope", relative_path="<the test file>")'),
    ],
)
def test_a_query_granted_for_a_step_is_called_in_that_step(skill, phase, call):
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    body = text.split(f"\n{phase}", 1)[1].split("\n### ", 1)[0]
    assert call in body
