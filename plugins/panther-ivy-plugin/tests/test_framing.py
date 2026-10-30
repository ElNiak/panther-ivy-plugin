"""The framing reader: which of a question call's questions are determinations, and how.

A framing travels in the question tool's ``metadata.source`` as a JSON string.
``lib/workflow_state/framing.py`` reads it into one entry per framed question.
Only a source that is not JSON, not an object, or not version 1 takes the
whole call's framing away; anything else wrong in an entry leaves that one
question unframed and says why, and a key the schema does not name is named
and dropped.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state import framing  # noqa: E402

def _question(text: str = "Which connection?", labels=("Higher", "Newer", "Leave open")):
    return {
        "question": text,
        "header": "Collision",
        "multiSelect": False,
        "options": [{"label": label, "description": f"why {label}"} for label in labels],
    }


SUBJECT = {
    "kind": "requirement_tag",
    "value": "rfc4271:6.8",
    "file": "protocol-testing/bgp/bgp_stack/bgp_connection.ivy",
}


def _source(*entries, **top) -> str:
    body = {"framing_version": 1, "questions": list(entries)}
    body.update(top)
    return json.dumps(body)


def _entry(**keys):
    entry = {"index": 0, "subject": SUBJECT}
    entry.update(keys)
    return entry


class TestNoFramingAtAll:
    @pytest.mark.parametrize("source", [None, "", "   "])
    def test_an_absent_source_is_no_framing_and_says_nothing(self, source):
        read = framing.read_framing(source, [_question()])
        assert read.present is False
        assert read.problem is None
        assert read.entries == []


class TestTheWholeCallLosesItsFraming:
    """F4 and F16: only these three take the whole call's framing away."""

    def test_a_source_that_is_not_json(self):
        read = framing.read_framing("{not json", [_question()])
        assert read.present is False
        assert read.problem.startswith("the framing is not JSON")

    def test_a_source_that_is_not_an_object(self):
        read = framing.read_framing("[1, 2]", [_question()])
        assert read.present is False
        assert read.problem == "the framing is not a JSON object"

    @pytest.mark.parametrize("version", [None, 2, "1", True])
    def test_a_version_that_is_not_1(self, version):
        body = {"questions": [_entry()]}
        if version is not None:
            body["framing_version"] = version
        read = framing.read_framing(json.dumps(body), [_question()])
        assert read.present is False
        assert read.problem == f"unknown framing version: {version!r}"
        assert read.entries == []


class TestAWellFormedEntry:
    def test_every_key_is_read(self):
        q = _question(labels=("Higher", "Newer", "Leave open"))
        source = _source(
            _entry(
                home="bgp",
                summary="OPEN collision: keep the higher BGP Identifier",
                open_discrepancy="the model keeps the newer one",
                leave_open="Leave open",
                recommended="Higher",
                citations=[{"kind": "file", "pointer": {"path": "x"}, "note": "n"}],
                gaps=["the tie-break is unspecified"],
                reask={"row_id": "49782129053e", "home": "bgp"},
            )
        )
        read = framing.read_framing(source, [q])
        assert read.present is True and read.problem is None
        assert read.malformed == [] and read.unknown_keys == []
        (entry,) = read.entries
        assert entry.index == 0
        assert entry.question is q
        assert entry.subject == SUBJECT
        assert entry.home == "bgp"
        assert entry.summary.startswith("OPEN collision")
        assert entry.open_discrepancy == "the model keeps the newer one"
        assert entry.leave_open == "Leave open"
        assert entry.recommended == "Higher"
        assert entry.citations == [{"kind": "file", "pointer": {"path": "x"}, "note": "n"}]
        assert entry.gaps == ["the tie-break is unspecified"]
        assert entry.reask == {"row_id": "49782129053e", "home": "bgp"}
        assert entry.supersedes == [] and entry.withdraw is None and entry.correct is None

    def test_a_call_question_with_no_entry_is_not_framed(self):
        """F3: an entry's presence makes its question a determination."""
        read = framing.read_framing(
            _source(_entry(index=1)), [_question("A?"), _question("B?")]
        )
        assert [e.index for e in read.entries] == [1]
        assert read.entries[0].question["question"] == "B?"

    def test_the_key_sets_are_exported_for_the_askers_reference(self):
        assert framing.FRAMING_VERSION == 1
        assert framing.FRAMING_TOP_KEYS == {"framing_version", "questions"}
        assert framing.FRAMING_ENTRY_KEYS == {
            "index", "subject", "home", "summary", "open_discrepancy", "leave_open",
            "recommended", "citations", "gaps", "reask", "supersedes", "withdraw",
            "correct",
        }


class TestUnknownKeys:
    """F11: a key the schema does not name is named and dropped; the entry still reads."""

    def test_top_and_entry_keys_are_named_and_dropped(self):
        source = _source(_entry(determination=True), home="bgp")
        read = framing.read_framing(source, [_question()])
        assert read.unknown_keys == ["home", "question 1: determination"]
        assert len(read.entries) == 1


class TestAMalformedEntryLeavesOnlyItsQuestionUnframed:
    """F4: the other entries still write."""

    @pytest.mark.parametrize(
        ("keys", "reason"),
        [
            ({"index": 5}, "index 5 names no question of the call"),
            ({"index": "0"}, "index '0' names no question of the call"),
            ({"subject": None}, "'subject' is required"),
            ({"subject": {"kind": "requirement_tag", "tag": "x"}}, "'subject' is {kind, value[, file]}"),
            ({"subject": {"kind": "rfc", "value": "x"}}, "'subject' kind must be one of"),
            ({"leave_open": "Nope"}, "'leave_open' 'Nope' matches none of the question's options"),
            ({"gaps": "one"}, "'gaps' must be a list of non-empty strings"),
            ({"supersedes": ["t-0123456789ab"]}, "'supersedes' must be a non-empty list of determination ids"),
            ({"withdraw": "Higher"}, "'withdraw' is allowed only beside 'supersedes'"),
            (
                {"correct": {"determination_id": "d-0123456789ab", "option_label": "Higher"},
                 "supersedes": ["d-0123456789ab"]},
                "'correct' may not stand beside 'supersedes' or 'withdraw'",
            ),
            (
                {"correct": {"determination_id": "d-0123456789ab", "option_label": "Nope"}},
                "'correct' option_label 'Nope' matches none of the question's options",
            ),
        ],
    )
    def test_the_entry_is_named_with_its_reason(self, keys, reason):
        good = {"index": 1, "subject": SUBJECT}
        read = framing.read_framing(
            _source(_entry(**keys), good), [_question("A?"), _question("B?")]
        )
        assert [e.index for e in read.entries] == [1], "the other entry still reads"
        (problem,) = read.malformed
        # An index that is not a number cannot name its question, so its position does.
        assert problem.startswith(("question ", "framing entry ")), problem
        assert reason in problem, problem

    def test_an_index_named_twice_makes_both_entries_malformed(self):
        read = framing.read_framing(_source(_entry(), _entry()), [_question()])
        assert read.entries == []
        assert len(read.malformed) == 2
        assert all("named twice" in m for m in read.malformed)


class TestDroppedItems:
    """F13: a malformed citation is the writer's to drop; a malformed reask is dropped here."""

    def test_a_malformed_reask_is_dropped_and_named(self):
        read = framing.read_framing(
            _source(_entry(reask={"row_id": "x", "home": "bgp", "log": "s"})), [_question()]
        )
        (entry,) = read.entries
        assert entry.reask is None
        assert read.dropped == ["question 1: 'reask' is {row_id, home} or {row_id, log}"]

    def test_a_citations_value_that_is_not_a_list_is_dropped_and_named(self):
        read = framing.read_framing(_source(_entry(citations={"kind": "file"})), [_question()])
        (entry,) = read.entries
        assert entry.citations == []
        assert read.dropped == ["question 1: 'citations' is not a list"]


#: The stand-in framing the carrier probe sent, before version 1's keys were ruled: a per-call
#: home, a ``determination`` flag, a subject spelled ``{kind, tag, file}``. Its 17 citations are
#: one here. It reached the hook byte-equal, so this is what a version-1 reader is handed.
PROBE_STAND_IN = {
    "framing_version": 1,
    "home": "bgp",
    "questions": [
        {
            "index": 0,
            "determination": True,
            "subject": {
                "kind": "requirement_tag",
                "tag": "rfc4271:6.8",
                "file": "bgp/bgp_stack/bgp_connection.ivy",
            },
            "discrepancy": "The model keeps the newer connection.",
            "leave_open": {"option_label": "Leave open"},
            "amendment": None,
            "citations": [{"source": "rfc4271:6.8", "quote": "…", "n": 0}],
        },
        {"index": 1, "determination": False},
    ],
}


class TestTheProbesStandIn:
    """The carrier probe's framing frames nothing under version 1, and the line says why."""

    def test_it_frames_nothing_and_names_why(self):
        read = framing.read_framing(
            json.dumps(PROBE_STAND_IN), [_question(), _question("Filler?", ("A", "B"))]
        )
        assert read.present is True
        assert read.entries == []
        assert read.unknown_keys == [
            "home",
            "question 1: amendment",
            "question 1: determination",
            "question 1: discrepancy",
            "question 2: determination",
        ]
        assert len(read.malformed) == 2
        assert "'subject' is {kind, value[, file]}" in read.malformed[0]
        assert read.malformed[1] == "question 2: 'subject' is required: {kind, value[, file]}"
