"""The tool catalog says what the record action's ``open_ticket`` takes.

A ticket opened on purpose may name its subject and cite the files it came from,
each at a commit. The catalog is what the model reads before it writes the call,
so its ``open_ticket`` clause names both fields with the shapes the engine
accepts, and the shapes it prints are well formed: a model copies them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CATALOG = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"


def _clause() -> str:
    text = CATALOG.read_text(encoding="utf-8")
    start = text.index("`open_ticket` takes")
    return text[start : text.index("`claim` is refused", start)]


def test_open_ticket_names_its_subject():
    assert "`subject` (`{kind, value[, file]}`" in _clause()


def test_open_ticket_names_its_file_citations_at_a_commit():
    clause = _clause()
    assert "`citations`" in clause
    assert '`[{kind: "file", pointer: {path, commit[, lines]}[, note]}]`' in clause
    assert "`opened_citations`" in clause


@pytest.mark.parametrize("pair", ["()", "[]", "{}"])
def test_the_open_ticket_clause_balances_its_brackets(pair):
    clause = _clause()
    assert clause.count(pair[0]) == clause.count(pair[1])


def test_the_open_ticket_clause_closes_every_code_span():
    assert _clause().count("`") % 2 == 0
