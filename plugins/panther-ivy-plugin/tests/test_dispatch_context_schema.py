"""Parity: the canonical dispatch-context schema and the specialists' blocks.

``.claude/rules/agent-dispatch.md`` states the canonical ``<dispatch-context>``
schema twice: the ``<field>`` block, and the "Field semantics" table under it.
Each specialist agent's body carries a ``<dispatch-context>`` block of its own,
its capability contract (``skill-conventions.md`` §3), which the orchestrator
populates when it dispatches. Until 2026-11-04 nothing held the three
together, and they had drifted: the table had no row for the experimenter's
``iut_target`` and ``experiment_config``, both in the block.

Model Information 16 adds the builder's optional ``rfc_section`` field, which
the orchestrator fills from an RFC section's model information before a
builder dispatch. The field must reach all three surfaces, or the orchestrator
would populate a field the builder's contract does not name.

The files are read as text: they are prose, and the check is between prose
surfaces.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DISPATCH_RULE = PLUGIN_ROOT / ".claude" / "rules" / "agent-dispatch.md"
AGENTS_DIR = PLUGIN_ROOT / "agents"

SPECIALISTS = (
    "ivy-builder-agent",
    "ivy-experimenter-agent",
    "ivy-meta-agent",
    "ivy-refiner-agent",
    "ivy-reviewer-agent",
    "ivy-triage-agent",
)

_BLOCK = re.compile(r"<dispatch-context>(.*?)</dispatch-context>", re.S)
_FIELD = re.compile(r'<field name="([a-z_]+)"')
_ROW = re.compile(r"^\| `([a-z_]+)` \| ([^|]+)\|", re.M)


def _block_fields(text: str) -> list[str]:
    """The field names of the first ``<dispatch-context>`` block in *text*.

    Args:
        text: A rule or agent body.

    Returns:
        The names in the order the block declares them; empty when *text*
        holds no block.
    """
    match = _BLOCK.search(text)
    return _FIELD.findall(match.group(1)) if match else []


def _table_rows(text: str) -> dict[str, str]:
    """The "Field semantics" table of the dispatch rule, field to "Required by".

    Args:
        text: The dispatch rule's text.

    Returns:
        Each row's field name mapped to its "Required by" cell, stripped.
    """
    table = text.split("Field semantics:", 1)[1].split("\n\n", 2)[1]
    return {name: who.strip() for name, who in _ROW.findall(table)}


def _rule() -> str:
    return DISPATCH_RULE.read_text(encoding="utf-8")


def _agent(name: str) -> str:
    return (AGENTS_DIR / f"{name}.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("agent", SPECIALISTS)
def test_every_specialist_field_is_in_the_canonical_block(agent):
    """A field an agent's contract names that the schema lacks is unspecified."""
    declared = _block_fields(_agent(agent))
    assert declared, f"{agent} carries no <dispatch-context> block"
    missing = sorted(set(declared) - set(_block_fields(_rule())))
    assert not missing, f"{agent} declares fields the canonical block lacks: {missing}"


def test_every_canonical_field_has_a_table_row():
    """The block and its semantics table list the same fields, no more, no less."""
    block = set(_block_fields(_rule()))
    rows = set(_table_rows(_rule()))
    assert block - rows == set(), f"fields with no table row: {sorted(block - rows)}"
    assert rows - block == set(), f"table rows with no field: {sorted(rows - block)}"


def test_the_builder_takes_the_rfc_section_field():
    """``rfc_section`` reaches the schema's block, its table and the builder's block."""
    assert "rfc_section" in _block_fields(_rule())
    assert "rfc_section" in _block_fields(_agent("ivy-builder-agent"))
    assert "`ivy-builder-agent`" in _table_rows(_rule()).get("rfc_section", "")
