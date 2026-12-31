"""The asker's framing reference, held to the reader that takes the framing.

The orchestrator learns how to frame a determination question from
``skills/ivy/references/framing.md`` and from the short skeleton in its own body.
What it is taught must be what ``lib/workflow_state/framing.py`` reads: the key
table names exactly the reader's keys, at their level, and every example the
reference or the body shows reads with no fault, its subjects and citations
passing the record writer's own shape checks. An example that taught a
malformed framing would make every question asked from it an ordinary one.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state.framing import (  # noqa: E402
    FRAMING_ENTRY_KEYS,
    FRAMING_TOP_KEYS,
    FRAMING_VERSION,
    read_framing,
)
from lib.workflow_state.record_schema import RECORD_VALUE_ENUMS  # noqa: E402
from lib.workflow_state.record_writer import check_citations  # noqa: E402

REFERENCE = PLUGIN_ROOT / "skills" / "ivy" / "references" / "framing.md"
SKILL = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
SECTION_HEADING = "## Asking the user a determination question"

# A key-table row: the key in backticks, then its level.
KEY_ROW = re.compile(r"^\|\s*`([a-z_]+)`\s*\|\s*(top|entry)\s*\|", re.MULTILINE)
JSON_BLOCK = re.compile(r"^```json\n(.*?)^```", re.MULTILINE | re.DOTALL)


def _reference() -> str:
    assert REFERENCE.is_file(), "skills/ivy/references/framing.md is missing"
    return REFERENCE.read_text()


def _examples() -> list[dict]:
    blocks = [json.loads(block) for block in JSON_BLOCK.findall(_reference())]
    assert blocks, "the reference shows no example"
    return blocks


def _section() -> str:
    text = SKILL.read_text()
    assert SECTION_HEADING in text, f"the orchestrator body has no '{SECTION_HEADING}' section"
    return text.split(SECTION_HEADING, 1)[1].split("\n## ", 1)[0]


def _faults(source: str, questions: list[dict]) -> list[str]:
    read = read_framing(source, questions)
    faults = []
    if not read.present:
        faults.append(f"no framing read: {read.problem}")
    faults += read.malformed + read.unknown_keys + read.dropped
    for entry in read.entries:
        kind = entry.subject["kind"]
        if kind not in RECORD_VALUE_ENUMS["subject.kind"]:
            faults.append(f"question {entry.index + 1}: subject kind {kind!r}")
        _, dropped = check_citations(entry.citations, attached_at="2026-01-01T00:00:00Z", attached_by=None)
        faults += [f"question {entry.index + 1}: {reason}" for reason in dropped]
    return faults


class TestTheKeyTable:
    def test_it_names_exactly_the_keys_the_reader_takes_at_their_level(self):
        rows = KEY_ROW.findall(_reference())
        top = {key for key, level in rows if level == "top"}
        entry = {key for key, level in rows if level == "entry"}
        assert top == set(FRAMING_TOP_KEYS)
        assert entry == set(FRAMING_ENTRY_KEYS)

    def test_no_key_is_listed_twice(self):
        keys = [key for key, _ in KEY_ROW.findall(_reference())]
        assert len(keys) == len(set(keys))


class TestTheExamples:
    def test_each_is_a_question_call_and_its_framing(self):
        for example in _examples():
            assert set(example) == {"questions", "framing"}
            for question in example["questions"]:
                assert {"question", "header", "options", "multiSelect"} <= set(question)
                assert all(isinstance(option.get("label"), str) for option in question["options"])

    def test_each_reads_with_no_fault(self):
        for example in _examples():
            framing = example["framing"]
            assert framing.get("framing_version") == FRAMING_VERSION
            assert _faults(json.dumps(framing), example["questions"]) == [], framing

    def test_together_they_show_every_entry_key(self):
        shown = set()
        for example in _examples():
            for entry in example["framing"]["questions"]:
                shown |= set(entry)
        assert shown == set(FRAMING_ENTRY_KEYS)

    def test_a_subject_file_is_relative_to_the_workspace_root(self):
        for example in _examples():
            for entry in example["framing"]["questions"]:
                file = entry["subject"].get("file")
                if file is not None:
                    assert file.startswith("protocol-testing/"), file

    def test_a_tag_or_a_symbol_names_its_file(self):
        # The recorder stamps the source version from the file named beside the subject.
        for example in _examples():
            for entry in example["framing"]["questions"]:
                if entry["subject"]["kind"] in ("requirement_tag", "file_symbol"):
                    assert entry["subject"].get("file"), entry["subject"]

    def test_the_subject_row_says_to_name_the_file(self):
        row = next(line for line in _reference().splitlines() if line.startswith("| `subject` |"))
        assert "Name `file` beside a requirement tag or a symbol" in row
        assert "the source version is not stamped" in row
        assert "Grep the tag under `protocol-testing/<protocol>/` first" in row


class TestTheBodysSkeleton:
    def test_it_reads_with_no_fault_beside_a_two_option_question(self):
        blocks = JSON_BLOCK.findall(_section())
        assert len(blocks) == 1, "the section shows one skeleton"
        skeleton = json.loads(blocks[0])
        question = {
            "question": "Which reading?",
            "header": "Reading",
            "multiSelect": False,
            "options": [{"label": "First"}, {"label": "Second"}],
        }
        assert _faults(json.dumps(skeleton), [question]) == []

    def test_it_names_its_home(self):
        skeleton = json.loads(JSON_BLOCK.findall(_section())[0])
        assert all(entry.get("home") for entry in skeleton["questions"])

    def test_it_names_its_subjects_file(self):
        skeleton = json.loads(JSON_BLOCK.findall(_section())[0])
        assert all(entry["subject"].get("file") for entry in skeleton["questions"])
