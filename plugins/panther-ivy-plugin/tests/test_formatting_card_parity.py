"""Parity: the subagent formatting card and the Ivy Guided output style must agree.

An output style reaches the main conversation and a fork, never any other
subagent (Claude Code's output-styles docs; style-composition map, ticket 02).
So the citation and severity rules the Ivy Guided style states would never
reach a specialist or a critic -- the agents that actually return verdicts and
findings -- unless something else carries them. ``journaling/contract-inject.py``
does: it appends ``FORMATTING_CARD`` to the SubagentStart directive of every
plugin specialist and critic (ticket 05's ruling).

That makes two copies of one rule set, and drift between them is a production
defect: the main thread and the agents it dispatches would grade by different
rules. The style carries the card verbatim in a fenced ``text`` block; this test
holds the two byte-identical, keeps the card out of the read-back auditor's
stub (it carries verdict vocabularies, and the auditor must not judge --
journaling contract §6.3), and keeps every injection under the size that
SubagentStart was measured to deliver whole (gepa-context-optimization map,
ticket 19: whole at 3,000 B, truncated to a ~2 KB preview at 16 KB).

The card is read with ``ast`` rather than imported, the way
``test_iron_law_card_parity`` reads its card; the directives are rendered by
loading the hook module, because what matters there is the delivered text.
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import re
import sys

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
INJECT_PY = PLUGIN_ROOT / "hooks" / "scripts" / "journaling" / "contract-inject.py"
STYLE_MD = PLUGIN_ROOT / "output-styles" / "ivy-guided.md"

# Measured whole-delivery bound for a SubagentStart injection.
_WHOLE_DELIVERY_BYTES = 3000

_FENCED_TEXT_RE = re.compile(r"^```text\n(.*?)\n```$", re.MULTILINE | re.DOTALL)


def _card_literal() -> str:
    """Return ``FORMATTING_CARD`` from ``contract-inject.py``, read statically.

    Returns:
        The card's string value.

    Raises:
        AssertionError: When the constant is absent or no longer a plain
            string literal.
    """
    tree = ast.parse(INJECT_PY.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "FORMATTING_CARD" for t in node.targets
        ):
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
            raise AssertionError(
                "FORMATTING_CARD is no longer a plain string literal; this test "
                "reads it statically and must be updated alongside that change."
            )
    raise AssertionError(f"FORMATTING_CARD not found in {INJECT_PY}")


def _style_card() -> str:
    """Return the one fenced ``text`` block in the Ivy Guided style."""
    blocks = _FENCED_TEXT_RE.findall(STYLE_MD.read_text())
    assert len(blocks) == 1, (
        f"expected exactly one ```text block (the subagent card) in {STYLE_MD}, "
        f"found {len(blocks)}"
    )
    return blocks[0]


def _inject_module():
    """Load ``contract-inject.py`` (a hyphenated script) as a module."""
    scripts = str(PLUGIN_ROOT / "hooks" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    spec = importlib.util.spec_from_file_location("formatting_card_inject", INJECT_PY)
    assert spec is not None and spec.loader is not None, f"cannot load {INJECT_PY}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_card_is_byte_identical_to_the_style_block():
    assert _card_literal() == _style_card()


def test_the_card_names_all_three_severity_systems():
    card = _card_literal()
    for vocabulary in (
        "PASS / FAIL / WARN",
        "SOUND / UNSOUND(#NN, reason, file:line) / ABSTAIN",
        "ERROR / WARNING / INFO",
    ):
        assert vocabulary in card


@pytest.mark.parametrize("builder", ["specialist_directive", "critic_stub"])
def test_specialists_and_critics_receive_the_card(builder):
    directive = getattr(_inject_module(), builder)()
    assert _card_literal() in directive


def test_the_auditor_never_receives_the_card():
    stub = _inject_module().auditor_stub()
    assert "[ivy-format]" not in stub
    assert "verdict" not in stub.lower()


@pytest.mark.parametrize("builder", ["specialist_directive", "critic_stub", "auditor_stub"])
def test_every_injection_stays_under_the_whole_delivery_bound(builder):
    text = getattr(_inject_module(), builder)()
    assert len(text.encode("utf-8")) < _WHOLE_DELIVERY_BYTES
