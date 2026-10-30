"""Only a determination's writer appends `decision`; no shipped instruction tells the model to.

A `decision` row is the pointer to a determination: a one-line gist and the
determination's id. The record action, the question recorder and the gate tally
writer write it, each in the same step as the determination it points at. A
model told to append one by hand would write a pointer with nothing behind it,
so every other note the plugin asks for is a `progress` kind.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

# What the model reads: skills and their references, agents, rules, commands,
# styles, and the hook scripts whose strings reach it as context.
_SHIPPED = [
    *sorted((PLUGIN_ROOT / "skills").rglob("*.md")),
    *sorted((PLUGIN_ROOT / "agents").glob("*.md")),
    *sorted((PLUGIN_ROOT / ".claude" / "rules").glob("*.md")),
    *sorted((PLUGIN_ROOT / "commands").glob("*.md")),
    *sorted((PLUGIN_ROOT / "output-styles").glob("*.md")),
    *sorted((PLUGIN_ROOT / "hooks" / "scripts").rglob("*.py")),
]

_INSTRUCTED_DECISION = (
    re.compile(r'event_type="decision"'),
    re.compile(r"decision\{(?:summary|kind)"),
    re.compile(r"\b[Rr]ecord a (?:`)?decision\b"),
    re.compile(r"\b[Aa]ppend(?:s)? (?:a |the matching )?`?decision`?(?: journal)? (?:entry|row)"),
)

# A line that says what a producer once wrote describes history, not an instruction.
_HISTORY = re.compile(r"used to write `decision\{")

_OPS_SKILLS = ("scaffold", "refine", "review", "triage", "experiment")


def test_no_shipped_text_tells_the_model_to_append_a_decision_row():
    offenders = [
        f"{path.relative_to(PLUGIN_ROOT)}:{number}: {line.strip()[:100]}"
        for path in _SHIPPED
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if any(pattern.search(line) for pattern in _INSTRUCTED_DECISION)
        and not _HISTORY.search(line)
    ]
    assert _SHIPPED, "no shipped text found; the plugin layout moved"
    assert not offenders, "these lines tell the model to append `decision`:\n  " + "\n  ".join(
        offenders
    )


def _decisions_bullet(skill: str) -> str:
    text = (PLUGIN_ROOT / "skills" / f"{skill}-ops" / "SKILL.md").read_text(encoding="utf-8")
    section = text.split("## Journal Requirements", 1)[1].split("\n## ", 1)[0]
    match = re.search(r"^- \*\*Decisions\*\*:.*?(?=^- \*\*|\Z)", section, re.S | re.M)
    assert match, f"{skill}-ops has no Decisions bullet under Journal Requirements"
    return match.group(0).strip()


def test_the_five_decisions_paragraphs_route_by_decider_in_one_text():
    """One rule, in each specialist's own skill: the model records, the user is asked, routing is not recorded."""
    bullets = {skill: _decisions_bullet(skill) for skill in _OPS_SKILLS}
    assert len(set(bullets.values())) == 1, {k: v[:120] for k, v in bullets.items()}
    rule = bullets["refine"]
    assert 'action="record", act="determine"' in rule, rule
    assert '"decider": "model"' in rule, rule
    assert "next_dispatch_hint" in rule and "ask the user" in rule, rule
    assert "routing choice" in rule and "records nothing" in rule, rule
    assert 'event_type="decision"' not in rule, rule
