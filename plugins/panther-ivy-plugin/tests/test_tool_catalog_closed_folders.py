"""The tool catalog names each refusal that a folder of the home's state causes.

A reader matches the text of a refusal with the catalog. An entry that names one cause
and leaves out a closed folder sends that reader looking for a broken link.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._parity import assert_quotes_the_engine, engine_messages

pytestmark = pytest.mark.unit

CATALOG = (
    Path(__file__).resolve().parent.parent / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"
)


def _entry(opening: str) -> str:
    """The one line of ``ivy_workflow_state``'s error list that starts with *opening*."""
    text = CATALOG.read_text(encoding="utf-8")
    section = text[text.index("### ivy_workflow_state") :]
    (line,) = [line for line in section.splitlines() if line.startswith(f'- `"{opening}')]
    return line


def test_a_refused_write_names_all_three_causes_and_its_readers() -> None:
    entry = _entry("<folder> <what>, so nothing can be filed in the home of protocol '<p>'.")
    for cause in ("`is a link that leads nowhere`", "`is not a folder`", "`cannot be written to`"):
        assert cause in entry, cause
    assert "every write and `dossier`" in entry
    assert "the nearest folder above it" in entry
    assert "so no dossier can be exported in the home of protocol '<p>'" in entry


def test_a_refused_read_names_a_folder_that_cannot_be_entered() -> None:
    entry = _entry("<folder> <what>, so nothing in the home of protocol '<p>' can be read.")
    for reader in ("`get`", "`get_build`", "`get_journal`", "`standing`"):
        assert reader in entry, reader
    assert "`cannot be entered`" in entry


def test_a_refused_act_names_each_kind_of_record() -> None:
    entry = _entry("<act> refused: <folder> <what>, so no <kind> can be filed in the home of protocol '<p>'.")
    for kind in ("`determination`", "`ticket`", "`effort`"):
        assert kind in entry, kind
    assert "nothing was written" in entry
    assert "is locked against any change, so <kind> <id> cannot be written again." in entry


def test_a_record_that_cannot_be_reached_is_told_with_its_remedy() -> None:
    entry = _entry("<act> refused: <folder> <what>, so <kind> <id> cannot be read.")
    assert "`cannot be read or entered`" in entry
    for cause in ("`is a link that leads nowhere`", "`is not a folder`"):
        assert cause in entry, cause
    assert "the record's own file when only that is closed" in entry
    assert "Change its permissions." in entry


def test_a_withdrawal_that_cannot_list_the_tickets_is_told_with_every_cause() -> None:
    entry = _entry("withdraw refused: <folder> <what>, so whether a ticket's close cites <id> is not known.")
    for part in ("the same causes and remedies", "`cannot be listed (<error>)`", "no remedy"):
        assert part in entry, part


def test_a_manifest_that_may_not_be_read_is_told_with_its_remedy() -> None:
    text = CATALOG.read_text(encoding="utf-8")
    section = text[text.index("### ivy_manifest") : text.index("### ivy_workflow_state")]
    closed = '- `"Failed to load: <path> cannot be read or entered. Change its permissions."`'
    (entry,) = [line for line in section.splitlines() if line.startswith(closed)]
    assert "(validate, staleness, refresh)" in entry


def test_the_text_that_named_the_error_alone_is_gone() -> None:
    assert "tickets folder of <p> not listed" not in CATALOG.read_text(encoding="utf-8")


WORKFLOW_STATE = "ivy_lsp/mcp/tools/workflow_state.py"
RECORD = "ivy_lsp/mcp/tools/record.py"
RECORD_READER = "ivy_lsp/mcp/tools/record_reader.py"
CLOSED_PATH = "ivy_lsp/infra/utils/closed_path.py"


@pytest.mark.parametrize(
    ("quoted", "writer"),
    [
        ("<folder> <what>, so nothing can be filed in the home of protocol '<p>'.", WORKFLOW_STATE),
        ("<folder> <what>, so nothing in the home of protocol '<p>' can be read.", WORKFLOW_STATE),
        ("so no dossier can be exported in the home of protocol '<p>'", "ivy_lsp/mcp/tools/dossier.py"),
        ("<folder> <what>, so no <kind> can be filed in the home of protocol '<p>'.", RECORD),
        (
            "<path> is locked against any change, so <kind> <id> cannot be written again. "
            "Unlock the file. Nothing was written.",
            RECORD,
        ),
        ("<folder> <what>, so <kind> <id> cannot be read.", RECORD),
        ("<folder> <what>, so whether a ticket's close cites <id> is not known.", RECORD),
        ("cannot be listed (<error>)", RECORD),
        ("effort <id> may still hold open tickets that cannot be read: ", RECORD),
        ("cannot be read; ", RECORD_READER),
        ("'effort_id' takes the id of an effort that home holds.", RECORD_READER),
    ],
)
def test_the_catalog_quotes_the_engines_own_text(quoted: str, writer: str) -> None:
    assert_quotes_the_engine(CATALOG, quoted, writer)


@pytest.mark.parametrize(
    ("cause", "writer"),
    [
        ("is a link that leads nowhere", WORKFLOW_STATE),
        ("is not a folder", WORKFLOW_STATE),
        ("cannot be written to", WORKFLOW_STATE),
        ("cannot be entered", WORKFLOW_STATE),
        ("cannot be read or entered", CLOSED_PATH),
    ],
)
def test_the_catalog_names_each_cause_in_the_engines_words(cause: str, writer: str) -> None:
    assert f"`{cause}`" in CATALOG.read_text(encoding="utf-8")
    assert f"{{}} {cause}" in engine_messages(writer)


def test_the_remedy_for_a_closed_record_is_the_engines() -> None:
    entry = _entry("<act> refused: <folder> <what>, so <kind> <id> cannot be read.")
    assert "`Change its permissions.`" in entry
    assert "Change its permissions." in engine_messages(CLOSED_PATH)
