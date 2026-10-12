"""The refine-ops skill must not instruct a manual verify_result append.

ivy_verify journals verify_result itself (ivy-lsp spec 2026-09-05); a
second, model-driven writer would double-write every isolate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"

SKILLS = sorted((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))


def test_no_skill_instructs_a_manual_verify_result_append() -> None:
    assert SKILLS, "no skills found"
    offenders = [
        p.parent.name for p in SKILLS if 'event_type="verify_result"' in p.read_text()
    ]
    assert offenders == []


def test_refine_ops_states_that_the_tool_journals_it() -> None:
    assert "`ivy_verify` journals one `verify_result" in SKILL.read_text()
