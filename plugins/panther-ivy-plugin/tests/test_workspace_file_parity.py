"""The placing helper's case table is one table, kept in both repositories.

The hooks' ``lib/workflow_state/workspace_file.py`` and the engine's
``ivy_lsp/mcp/tools/workspace_file.py`` are two copies of one rule (hooks never import the engine,
ADR 0002). Each suite reads its own copy of the cases, ``tests/fixtures/workspace_file_cases.json``,
so a drift in either implementation fails in its own repository; this test holds the two copies
byte-equal, under the stated-absence rule of ``tests/_parity.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TABLE = "tests/fixtures/workspace_file_cases.json"


def test_the_engines_copy_of_the_case_table_is_this_one():
    engine_copy = _parity.require_engine(TABLE)
    ours = PLUGIN_ROOT / TABLE
    assert engine_copy.read_bytes() == ours.read_bytes(), (
        f"{TABLE} differs between this plugin and the ivy-lsp checkout at {engine_copy.parents[2]}: "
        "a case changed in one repository only. Copy the changed file over the other, "
        "and change both implementations together."
    )
