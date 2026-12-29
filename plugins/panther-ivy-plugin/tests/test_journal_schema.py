"""Round-trip and event_id properties for the shared journal schema."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import drain_warnings  # noqa: E402
from lib.workflow_state.schema import (  # noqa: E402
    ENTRY_KEYS,
    JournalUnreadableError,
    build_entry,
    dump_entries,
    load_entries,
)


def test_build_entry_has_exactly_the_envelope_keys():
    entry = build_entry("phase_transition", {"from": "a", "to": "b"}, "build", "phase-3")
    assert set(entry) == ENTRY_KEYS


def test_event_id_is_twelve_hex_chars_and_unique():
    a = build_entry("progress", {"detail": "x"}, "refine", "1")
    b = build_entry("progress", {"detail": "x"}, "refine", "1")
    assert len(a["event_id"]) == 12
    assert all(c in "0123456789abcdef" for c in a["event_id"])
    assert a["event_id"] != b["event_id"]


def test_round_trip_through_a_bare_list_file(tmp_path):
    path = tmp_path / "workflow-journal.yaml"
    entries = [build_entry("progress", {"detail": "one"}, "refine", "1")]
    dump_entries(path, entries)
    assert isinstance(yaml.safe_load(path.read_text()), list), "root must stay a bare list"
    assert load_entries(path) == entries


def test_load_tolerates_entries_written_before_event_id_existed(tmp_path):
    path = tmp_path / "workflow-journal.yaml"
    path.write_text(
        yaml.safe_dump(
            [{"ts": "2026-05-07T11:49:45+00:00", "type": "progress",
              "workflow": "build", "phase": "phase-3-types", "payload": {}}]
        )
    )
    loaded = load_entries(path)
    assert len(loaded) == 1
    assert loaded[0].get("event_id") is None


def test_load_returns_empty_for_missing_but_raises_for_corrupt(tmp_path):
    drain_warnings()  # clear anything a prior test in this process left buffered

    assert load_entries(tmp_path / "absent.yaml") == []
    assert drain_warnings() == [], "a merely-absent journal is normal, not corrupt"

    bad = tmp_path / "bad.yaml"
    bad.write_text("{not: a: list")
    # Raise, not warn-and-return-[]: a warning still let the next write
    # discard every prior entry. The caller decides what to do with the
    # bytes -- append_journal_event quarantines them.
    with pytest.raises(JournalUnreadableError) as excinfo:
        load_entries(bad)
    assert "bad.yaml" in str(excinfo.value)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (b"- caf\xe9\n", "'utf-8' codec can't decode"),
        (b"- ts: 2026-99-99\n", "month must be in 1..12"),
    ],
    ids=["not-utf-8", "no-such-date"],
)
def test_a_file_that_cannot_be_decoded_or_built_raises_as_a_corrupt_one_does(tmp_path, text, why):
    bad = tmp_path / "bad.yaml"
    bad.write_bytes(text)
    with pytest.raises(JournalUnreadableError) as excinfo:
        load_entries(bad)
    assert "bad.yaml" in str(excinfo.value)
    assert why in str(excinfo.value)


# --- session_id, the sixth envelope key (journal map tickets 02 -> 14) ---


def test_session_id_is_in_the_envelope_and_defaults_to_null():
    """A writer with no payload id writes null, never the string "unknown"."""
    entry = build_entry("progress", {"detail": "x"}, "refine", "compile")
    assert "session_id" in ENTRY_KEYS
    assert "session_id" in entry
    assert entry["session_id"] is None


def test_session_id_is_carried_verbatim_when_given():
    entry = build_entry(
        "progress", {"detail": "x"}, "refine", "compile", session_id="0123abcd-4567"
    )
    assert entry["session_id"] == "0123abcd-4567"
    assert set(entry) == ENTRY_KEYS


def test_load_tolerates_rows_written_before_session_id_existed(tmp_path):
    """The 1,171 rows on disk are a record: they load unchanged and read as null."""
    path = tmp_path / "j.yaml"
    path.write_text(
        "- ts: '2026-09-01T00:00:00+00:00'\n  type: progress\n  workflow: refine\n"
        "  phase: compile\n  payload: {detail: old}\n  event_id: aaaaaaaaaaaa\n"
    )
    (loaded,) = load_entries(path)
    assert "session_id" not in loaded
    assert loaded.get("session_id") is None


# --- the C parser: required by the reader, never the unreadable-journal error ---
#
# The pure-Python parser took a median 456 ms on a 185-row journal where the C
# parser took 22 ms, and a turn end with a workflow active parses that journal
# four times. The reader therefore parses with the C parser and has no fallback:
# where PyYAML was built without it, the read raises an error of its own that
# says how to fix the install. That error must never be the unreadable-journal
# error, which makes the next append rename a healthy journal aside.

# A string the pure-Python writer emits as a quoted scalar folded over several
# lines, the one shape where the two writers' bytes differ.
_FOLDED = "plan: " + " ".join(f"step-{i} 'quoted' \"twice\"" for i in range(40))


def _parser_missing_error():
    """The missing-parser error class, as the reader under test binds it."""
    return load_entries.__globals__["JournalParserMissingError"]


def test_the_reader_parses_with_the_c_parser_and_returns_what_today_returns(
    tmp_path, monkeypatch
):
    path = tmp_path / "workflow-journal.yaml"
    entries = [build_entry("decision", {"summary": _FOLDED, "context": "c"}, "refine", "1")]
    dump_entries(path, entries)
    text = path.read_text()
    assert text.count("\n") > 4, "the fixture must hold a folded scalar"

    class Recording(yaml.CSafeLoader):
        streams = 0

        def __init__(self, stream):
            type(self).streams += 1
            super().__init__(stream)

    monkeypatch.setattr(yaml, "CSafeLoader", Recording)
    assert load_entries(path) == yaml.safe_load(text) == entries
    assert Recording.streams == 1, "the journal must be parsed by PyYAML's C parser"


def test_without_the_c_parser_the_read_raises_its_own_error_naming_the_fix(
    tmp_path, monkeypatch
):
    path = tmp_path / "workflow-journal.yaml"
    dump_entries(path, [build_entry("progress", {"detail": "one"}, "refine", "1")])
    before = path.read_bytes()
    monkeypatch.delattr(yaml, "CSafeLoader")

    missing = _parser_missing_error()
    unreadable = load_entries.__globals__["JournalUnreadableError"]
    assert not issubclass(missing, unreadable), (
        "an append treats the unreadable-journal error as a corrupt file and renames it aside"
    )
    with pytest.raises(missing) as excinfo:
        load_entries(path)
    assert not isinstance(excinfo.value, unreadable)
    message = str(excinfo.value)
    assert str(path) in message
    assert "C parser" in message
    assert f"PyYAML {yaml.__version__} at {yaml.__file__} on {sys.executable}" in message
    assert message.endswith("uv cache clean pyyaml")
    assert path.read_bytes() == before


def test_the_parser_is_checked_at_the_read_and_never_at_import(tmp_path):
    """Hook scripts import this package before their crash guard is installed."""
    import os
    import subprocess

    journal = tmp_path / "workflow-journal.yaml"
    journal.write_text("- {type: progress}\n")
    probe = (
        "import sys, yaml\n"
        "del yaml.CSafeLoader\n"
        f"sys.path.insert(0, {str(PLUGIN_ROOT / 'hooks' / 'scripts')!r})\n"
        "import lib.workflow_state\n"
        "from lib.workflow_state import schema\n"
        "print('imported')\n"
        "try:\n"
        f"    schema.load_entries({str(journal)!r})\n"
        "except schema.JournalParserMissingError:\n"
        "    print('raised-at-the-read')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-c", probe],
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)},
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["imported", "raised-at-the-read"], proc.stdout


def test_a_missing_journal_reads_as_empty_without_the_c_parser(tmp_path, monkeypatch):
    monkeypatch.delattr(yaml, "CSafeLoader")
    assert load_entries(tmp_path / "absent.yaml") == []
