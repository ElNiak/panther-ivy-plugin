"""A deferred site carries one ``# DEFERRED t-<id>`` line, and only the user defers.

Ivy reads only ``#`` as a line comment, so a ``//`` line prescribed for a model is
one the parser rejects. A deferral is the user's act, answered to a question and
written by the record action citing that answer, so no shipped text may let the
model promote a finding to deferred by itself. The in-file line names the work
ticket and nothing else; the G4 critic and verifier pattern #403 read it at a
commented-out check.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SHIPPED_DIRS = ("skills", ".claude/rules", "hooks/scripts")
TEXT_SUFFIXES = {".md", ".py", ".json", ".yaml", ".txt"}

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from hooks.scripts.posttooluse.gates import gate_handlers as gh  # noqa: E402

THE_LINE = "# DEFERRED t-"
ONLY_THE_USER = "Only the user defers"

FORBIDDEN = {
    "// DEFERRED": "a `//` deferral line (Ivy comments are `#`)",
    "DEFERRED-promot": "the model promoting a finding to deferred by itself",
    "DEFERRED YYYY": "a dated deferral line",
    "DEFERRED(": "a dated deferral line",
    "// RESOLVED": "a `//` resolution line (Ivy comments are `#`)",
    "// TODO": "a `//` comment prescribed for a model (Ivy comments are `#`)",
}


def _shipped_lines():
    for top in SHIPPED_DIRS:
        for path in sorted((PLUGIN_ROOT / top).rglob("*")):
            if (
                path.is_file()
                and path.suffix in TEXT_SUFFIXES
                and "__pycache__" not in path.parts
            ):
                text = path.read_text(encoding="utf-8", errors="replace")
                for number, line in enumerate(text.splitlines(), start=1):
                    yield f"{path.relative_to(PLUGIN_ROOT)}:{number}", line


@pytest.mark.parametrize("needle", sorted(FORBIDDEN))
def test_no_shipped_text_prescribes_another_form(needle):
    hits = [where for where, line in _shipped_lines() if needle in line]
    assert not hits, f"{FORBIDDEN[needle]}: {hits}"


@pytest.mark.parametrize(
    "relative",
    [
        "skills/ivy/references/critic_prompts/g4_verification.md",
        "skills/verification-failures/references/verifier_patterns.md",
    ],
)
def test_pattern_403_reads_the_one_line(relative):
    text = (PLUGIN_ROOT / relative).read_text(encoding="utf-8")
    if "### #403" in text:  # the catalog entry, heading to its close
        entry = text.split("### #403", 1)[1].split("</catalog_entry>", 1)[0]
    else:  # the rubric's one numbered item
        (entry,) = [line for line in text.splitlines() if "(`#403`)" in line]
    assert THE_LINE in entry


def _iron_law_card() -> str:
    tree = ast.parse((PLUGIN_ROOT / "hooks/scripts/workspace/scope.py").read_text())
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "_IRON_LAW_CARD"
                for t in node.targets
            )
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            return node.value.value
    raise AssertionError("scope.py assigns no _IRON_LAW_CARD")


def test_the_iron_law_card_leaves_the_deferral_to_the_user():
    card = _iron_law_card()
    assert ONLY_THE_USER in card
    assert THE_LINE in card


def test_the_g2_directive_leaves_the_deferral_to_the_user(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    gh.dispatch_g2(
        {
            "file_path": str(tmp_path / "bgp_fsm.ivy"),
            "protocol_dir": "",
            "workflow_ctx": SimpleNamespace(workflow="build", phase="2"),
            "hook_input": {},
        }
    )
    directive = json.loads(capsys.readouterr().out)["hookSpecificOutput"][
        "additionalContext"
    ]
    assert ONLY_THE_USER in directive
    assert 'act="defer"' in directive
    assert THE_LINE in directive
