"""A specialist's own procedure names only tools the specialist is granted.

A specialist follows the ops skill its agent file preloads. A tool that the
skill names and the agent file does not grant is a step the specialist cannot
take, and it learns that only by trying. Each pair of agent and procedure is
read from the agent file, so a procedure moved to another agent is checked
against that agent's tools.

The knowledge skills an agent also preloads are not read. They serve several
hosts and may name a tool that one of them lacks.
"""

from __future__ import annotations

import re

import pytest

from tests import _reply  # noqa: F401  (puts hooks/scripts on sys.path)
from tests._agent_files import SKILLS, specialists, split_frontmatter

from lib.hook_utils import TOOL_PARAMS  # noqa: E402

pytestmark = pytest.mark.unit

SPECIALISTS = specialists()

#: The names a procedure mentions without telling its specialist to make the
#: call, each with the reason. An entry no procedure needs fails the test below.
MENTIONED_NOT_CALLED: dict[tuple[str, str], str] = {
    ("experiment-ops", "ivy_verify"): "says that verification is out of its scope",
    ("review-ops", "ivy_diagnostics"): "a list of the tools a hook retries",
    ("review-ops", "ivy_model_info"): "the same list of the tools a hook retries",
    ("review-ops", "ivy_iut_test"): "says which run makes the trace gate owed",
}


def _named_tools(skill: str) -> set[str]:
    """The ivy-tools names in a skill's body, bare or with the server's prefix."""
    _, body = split_frontmatter(SKILLS / skill / "SKILL.md")
    return {
        tool
        for tool in TOOL_PARAMS
        if re.search(rf"(?:(?<=__)|(?<!\w)){tool}(?!\w)", body)
    }


def _named_without_a_grant() -> set[tuple[str, str]]:
    """Each (procedure, tool) pair whose specialist does not hold the tool."""
    return {
        (specialist.procedure, tool)
        for specialist in SPECIALISTS.values()
        for tool in _named_tools(specialist.procedure) - specialist.tools
    }


def test_every_specialist_has_a_procedure_that_names_tools():
    """Nothing below can fail for a specialist this test does not read."""
    procedures = {s.name: s.procedure for s in SPECIALISTS.values()}
    assert len(procedures) == 6, sorted(procedures)
    assert len(set(procedures.values())) == 6, procedures
    silent = [skill for skill in procedures.values() if not _named_tools(skill)]
    assert not silent, f"no ivy-tools name is read in: {silent}"


def test_a_procedure_names_only_tools_its_specialist_holds():
    missing = sorted(_named_without_a_grant() - set(MENTIONED_NOT_CALLED))
    assert not missing, (
        "a procedure names a tool its specialist is not granted. Grant the tool "
        "in the agent file, or take the step out of the skill; a mention that "
        "asks for no call goes into MENTIONED_NOT_CALLED with its reason:\n  "
        + "\n  ".join(f"{skill}: {tool}" for skill, tool in missing)
    )


def test_every_listed_mention_is_still_needed():
    unneeded = sorted(set(MENTIONED_NOT_CALLED) - _named_without_a_grant())
    assert not unneeded, (
        "these entries of MENTIONED_NOT_CALLED excuse nothing. The skill no "
        f"longer names the tool, or its specialist now holds it: {unneeded}"
    )
