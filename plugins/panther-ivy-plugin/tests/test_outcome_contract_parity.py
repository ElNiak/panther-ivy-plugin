"""The vendored contract must stay byte-identical to ivy-lsp's canonical module.

The two repos are versioned independently with no import path between them --
the plugin's hooks must run on a machine where ``ivy_lsp`` is not importable --
so copying is the only mechanism available, and this hash is the only thing
that notices when the copy drifts. Re-copy the file; never hand-edit it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
VENDORED = HOOK_SCRIPTS / "lib" / "outcome_contract.py"

CANONICAL = "ivy_lsp/mcp/outcome.py"


@pytest.fixture
def contract(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib import outcome_contract

    return outcome_contract


def test_vendored_copy_matches_its_recorded_hash(contract):
    assert contract.self_hash() == contract.OUTCOME_CONTRACT_SHA256, (
        "outcome_contract.py drifted from ivy-lsp/ivy_lsp/mcp/outcome.py. "
        "Re-copy it; do not hand-edit it, and do not adjust the constant."
    )


def test_the_vendored_copy_is_byte_identical_to_the_canonical_module():
    """``self_hash`` elides the recorded-hash statement, so it cannot see a
    change confined to that line. This can.
    """
    assert VENDORED.read_bytes() == _parity.require_engine(CANONICAL).read_bytes()


def test_the_vendored_copy_imports_nothing_outside_the_stdlib():
    """Stdlib only, by design: these hooks run where ivy-lsp is not installed.
    Checked over the parsed imports rather than the text, because the module's
    own docstring names ``ivy_lsp`` in prose.
    """
    tree = ast.parse(VENDORED.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    # `collections` since Engine Landing 22: `compute_verify_outcome`'s
    # `known_actions` is typed `collections.abc.Sequence`. Still stdlib; the set
    # stays explicit so a new import is a decision, not a drift.
    assert imported <= {
        "__future__",
        "collections",
        "hashlib",
        "pathlib",
        "re",
        "typing",
    }
