"""Unit tests for hooks/scripts/lib/workflow_state/knowledge_capture.py."""

from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    original = sys.path[:]
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    try:
        yield
    finally:
        sys.path[:] = original
        drop_modules("lib.workflow_state")


@pytest.fixture
def kc():
    """Import knowledge_capture module with hooks/scripts on sys.path."""
    if "lib.workflow_state.knowledge_capture" in sys.modules:
        return importlib.reload(sys.modules["lib.workflow_state.knowledge_capture"])
    return importlib.import_module("lib.workflow_state.knowledge_capture")


# ---------------------------------------------------------------- helpers


def _ts(offset_seconds: int = 0) -> str:
    """Return an ISO timestamp `offset_seconds` after a fixed reference."""
    base = datetime(2026, 5, 5, 12, 0, 0, tzinfo=timezone.utc)
    return (base + timedelta(seconds=offset_seconds)).isoformat()


@pytest.fixture
def journal_with_candidates() -> list[dict]:
    """Journal with fix_attempt, candidate_learning, error, and unsound gate_verdict entries."""
    return [
        {"ts": _ts(0), "type": "session_start", "payload": {}},
        {
            "ts": _ts(10),
            "type": "progress",
            "payload": {
                "kind": "fix_attempt",
                "key": "f.ivy",
                "attempt": 1,
                "text": "Catch deser_err",
            },
        },
        {
            "ts": _ts(20),
            "type": "progress",
            "payload": {
                "kind": "candidate_learning",
                "summary": "Use timestamps for correlation",
                "context": "F-C1",
            },
        },
        {
            "ts": _ts(30),
            "type": "error",
            "payload": {"pattern": "stale_pid", "file": "g.py", "line": 42},
        },
        {
            "ts": _ts(40),
            "type": "gate_verdict",
            "payload": {"gate": "g4", "verdict": "unsound", "patterns": ["#321"]},
        },
        {"ts": _ts(50), "type": "turn_end", "payload": {"reason": "clean_stop"}},
    ]


# ---------------------------------------------------------------- extract_candidates


def test_extract_candidates_returns_four_kinds(kc, journal_with_candidates):
    cands = kc.extract_candidates(
        journal_with_candidates, since_ts=_ts(0), until_ts=_ts(50)
    )
    assert [c["summary"] for c in cands] == [
        "Catch deser_err",
        "Use timestamps for correlation",
        "stale_pid",
        "g4 unsound: #321",
    ]


def test_extract_candidates_skips_sound_gate_verdict(kc, journal_with_candidates):
    journal_with_candidates[4]["payload"]["verdict"] = "sound"
    cands = kc.extract_candidates(
        journal_with_candidates, since_ts=_ts(0), until_ts=_ts(50)
    )
    assert all(c["source_event_type"] != "gate_verdict" for c in cands)


def test_g6s_own_verdict_is_never_a_candidate(kc):
    """A verdict ON the knowledge batch is not itself knowledge (hook-review 33).

    G6's window opens at the newest g6 verdict's ts, inclusively, so an unsound
    g6 verdict ("nothing worth capturing") would otherwise be the next batch's
    one fresh candidate, and re-arm G6 at every turn end after it.
    """
    journal = [
        {
            "ts": _ts(10),
            "type": "gate_verdict",
            "payload": {"gate": "g6", "verdict": "unsound", "patterns": []},
        },
        {
            "ts": _ts(20),
            "type": "gate_verdict",
            "payload": {"gate": "g2", "verdict": "unsound", "patterns": ["#12"]},
        },
    ]
    cands = kc.extract_candidates(journal, since_ts=_ts(10), until_ts=_ts(20))
    assert [c["summary"] for c in cands] == ["g2 unsound: #12"]


def _verdict(offset: int, verdict: str, supersedes: object = None) -> dict:
    """A g4 vote whose ``event_id`` is its offset."""
    payload = {"gate": "g4", "verdict": verdict, "vote": "2-of-3"}
    if supersedes is not None:
        payload["supersedes"] = supersedes
    return {
        "ts": _ts(offset),
        "type": "gate_verdict",
        "event_id": f"{offset:012x}",
        "payload": payload,
    }


@pytest.mark.parametrize("since", [0, 15])
def test_an_unsound_vote_closed_again_is_one_candidate(kc, since):
    """A late critic reply files a second row of the same vote. It is no candidate, in
    the window that holds the first and in a later one."""
    first = _verdict(10, "unsound")
    again = _verdict(20, "unsound", supersedes=first["event_id"])
    cands = kc.extract_candidates([first, again], _ts(since), _ts(30))
    assert [c["source_event_ts"] for c in cands] == ([_ts(10)] if since == 0 else [])


@pytest.mark.parametrize("named", [f"{10:012x}", "0123456789ab", ["x"]])
def test_a_vote_that_only_its_last_close_found_unsound_is_a_candidate(kc, named):
    """The first close gave no finding, or is not in the journal read."""
    journal = [_verdict(10, "abstain"), _verdict(20, "unsound", supersedes=named)]
    cands = kc.extract_candidates(journal, _ts(0), _ts(30))
    assert [c["source_event_ts"] for c in cands] == [_ts(20)]


def test_two_unsound_votes_are_two_candidates(kc):
    """Rows with no ``event_id`` and no ``supersedes`` are not one vote."""
    journal = [_verdict(10, "unsound"), _verdict(20, "unsound")]
    del journal[0]["event_id"]
    assert len(kc.extract_candidates(journal, _ts(0), _ts(30))) == 2


@pytest.mark.parametrize("event_id", [["x"], {"x": 1}])
def test_an_id_that_is_no_string_names_no_vote(kc, event_id):
    """Only a damaged journal holds one, and its row is still offered."""
    journal = [
        {**_verdict(10, "unsound"), "event_id": event_id},
        _verdict(20, "unsound", supersedes=event_id),
    ]
    assert len(kc.extract_candidates(journal, _ts(0), _ts(30))) == 2


def _classification(ts: str) -> dict:
    """The row the loop appends when it shows a prose turn its typed twin."""
    return {
        "ts": ts,
        "type": "progress",
        "payload": {
            "kind": "classification",
            "summary": "prose → /ivy refine bgp",
            "context": "a proof fails",
            "prompt_excerpt": "the proof of the hold timer fails",
            "twin": "/ivy refine bgp",
            "route": "refine",
        },
    }


def test_a_classification_row_is_never_a_candidate(kc):
    """How a prose turn was routed is a record of routing, not a learning.

    The loop writes one on most prose turns, so as a candidate it would refill
    the batch after every verdict and keep the knowledge gate owed.
    """
    journal = [_classification(_ts(10))]
    assert kc.extract_candidates(journal, since_ts=_ts(0), until_ts=_ts(50)) == []


@pytest.mark.parametrize(
    "payload",
    [
        {"summary": "kept the tcp framing", "determination_id": "d-0123456789ab"},
        {"summary": "kept the tcp framing", "context": "a free note"},
    ],
    ids=["pointer", "free-note"],
)
def test_a_decision_row_is_never_a_candidate(kc, payload):
    """A `decision` row points at a determination; its gist is not a learning.

    A row written as a free note before the pointer existed is not read
    either: what a phase taught is a `candidate_learning` progress row.
    """
    journal = [{"ts": _ts(10), "type": "decision", "payload": payload}]
    assert kc.extract_candidates(journal, since_ts=_ts(0), until_ts=_ts(50)) == []


def test_only_the_candidate_learning_kind_of_progress_is_read_as_a_learning(kc):
    """A progress row of another kind (an escalation, a work note) is not a candidate."""
    journal = [
        {
            "ts": _ts(10),
            "type": "progress",
            "payload": {"kind": kind, "summary": kind, "context": "c"},
        }
        for kind in ("candidate_learning", "escalation", "work_note")
    ]
    cands = kc.extract_candidates(journal, since_ts=_ts(0), until_ts=_ts(50))
    assert [c["summary"] for c in cands] == ["candidate_learning"]


def test_extract_candidates_includes_summary_and_evidence(kc, journal_with_candidates):
    cands = kc.extract_candidates(
        journal_with_candidates, since_ts=_ts(0), until_ts=_ts(50)
    )
    err_cand = next(c for c in cands if c["source_event_type"] == "error")
    assert err_cand["summary"] == "stale_pid"
    assert err_cand["evidence_paths"] == ["g.py:42"]


def test_extract_candidates_respects_window(kc, journal_with_candidates):
    cands = kc.extract_candidates(
        journal_with_candidates, since_ts=_ts(15), until_ts=_ts(35)
    )
    assert [c["summary"] for c in cands] == ["Use timestamps for correlation", "stale_pid"]


# ------------------------------------------- the window compares instants, not strings
#
# Hook-review ticket 44 (33's residue): `extract_candidates` compared ISO strings,
# which orders `Z` against `+00:00`, differing fraction widths and other offsets
# wrongly. Latent while every live `ts` shares one shape; each case below is one
# string order gets wrong. It reuses `owed_gates._parse`, which accepts `Z`.


def _learning(ts: str, summary: str = "d") -> dict:
    """A candidate learning at `ts`; the window tests need one row G6 reads."""
    return {
        "ts": ts,
        "type": "progress",
        "payload": {"kind": "candidate_learning", "summary": summary},
    }


def test_the_lower_bound_is_an_instant(kc):
    """`.123400+00:00` is after `.123Z`, though it sorts before it as a string."""
    journal = [_learning("2026-05-05T12:00:00.123400+00:00")]
    cands = kc.extract_candidates(
        journal, since_ts="2026-05-05T12:00:00.123Z", until_ts="2026-05-05T12:01:00Z"
    )
    assert [c["summary"] for c in cands] == ["d"]


def test_the_upper_bound_is_an_instant(kc):
    """`12:00:00.250+00:00` is after `12:00:00Z`, though it sorts before it as a string."""
    journal = [_learning("2026-05-05T12:00:00.250+00:00")]
    cands = kc.extract_candidates(
        journal, since_ts="2026-05-05T11:59:00Z", until_ts="2026-05-05T12:00:00Z"
    )
    assert cands == []


def test_another_offset_is_the_same_instant(kc):
    """`14:00+02:00` is `12:00Z`, inside a window the string `14:...` is not."""
    journal = [_learning("2026-05-05T14:00:00+02:00")]
    cands = kc.extract_candidates(
        journal, since_ts="2026-05-05T11:59:00+00:00", until_ts="2026-05-05T12:01:00+00:00"
    )
    assert [c["summary"] for c in cands] == ["d"]


def test_an_empty_since_is_the_window_start(kc, journal_with_candidates):
    cands = kc.extract_candidates(journal_with_candidates, since_ts="", until_ts=_ts(50))
    assert len(cands) == 4
    assert {c["source_event_type"] for c in cands} == {"progress", "error", "gate_verdict"}


@pytest.mark.parametrize(
    "since_ts,until_ts",
    [("not-a-time", "2026-05-05T12:01:00Z"), ("", "garbage"), ("", "")],
    ids=["since", "until", "empty-until"],
)
def test_a_bound_that_is_not_a_timestamp_places_nothing(kc, since_ts, until_ts):
    """Nothing can be placed in a window whose bound is not an instant."""
    journal = [_learning("2026-05-05T12:00:00+00:00")]
    assert kc.extract_candidates(journal, since_ts=since_ts, until_ts=until_ts) == []


def test_a_row_whose_ts_is_not_a_timestamp_is_skipped(kc):
    journal = [_learning("", "no ts"), _learning("2026-05-05T12:00:00Z", "stamped")]
    cands = kc.extract_candidates(journal, since_ts="", until_ts="2026-05-05T12:01:00Z")
    assert [c["summary"] for c in cands] == ["stamped"]


# ---------------------------------------------------------------- compute_candidate_id


def test_compute_candidate_id_is_deterministic(kc):
    cand = {
        "source_event_type": "error",
        "source_event_ts": _ts(30),
        "summary": "stale_pid",
        "evidence_paths": ["g.py:42"],
    }
    a = kc.compute_candidate_id(cand)
    b = kc.compute_candidate_id(cand)
    assert a == b
    assert len(a) == 12


def test_compute_candidate_id_collapses_whitespace_and_case(kc):
    cand_a = {
        "source_event_type": "progress",
        "source_event_ts": _ts(0),
        "summary": "Use Timestamps",
        "evidence_paths": [],
    }
    cand_b = {
        "source_event_type": "progress",
        "source_event_ts": _ts(99),
        "summary": "use   timestamps",
        "evidence_paths": [],
    }
    assert kc.compute_candidate_id(cand_a) == kc.compute_candidate_id(cand_b)


def test_compute_candidate_id_sorts_evidence_paths(kc):
    cand_a = {
        "source_event_type": "error",
        "source_event_ts": _ts(0),
        "summary": "x",
        "evidence_paths": ["b.py:2", "a.py:1"],
    }
    cand_b = {
        "source_event_type": "error",
        "source_event_ts": _ts(0),
        "summary": "x",
        "evidence_paths": ["a.py:1", "b.py:2"],
    }
    assert kc.compute_candidate_id(cand_a) == kc.compute_candidate_id(cand_b)


# ---------------------------------------------------------------- apply_dedup


def test_apply_dedup_drops_already_captured_candidates(kc):
    cand1 = {
        "source_event_type": "error",
        "source_event_ts": _ts(0),
        "summary": "x",
        "evidence_paths": ["a.py:1"],
    }
    cand2 = {
        "source_event_type": "error",
        "source_event_ts": _ts(0),
        "summary": "y",
        "evidence_paths": ["b.py:2"],
    }
    cand1_id = kc.compute_candidate_id(cand1)

    journal = [
        {
            "ts": _ts(0),
            "type": "knowledge_captured",
            "payload": {"candidate_id": cand1_id, "summary": "x"},
        },
    ]
    survivors = kc.apply_dedup([cand1, cand2], journal)
    survivor_ids = {kc.compute_candidate_id(c) for c in survivors}
    assert cand1_id not in survivor_ids
    assert kc.compute_candidate_id(cand2) in survivor_ids


def test_apply_dedup_returns_input_unchanged_when_no_prior_captures(kc):
    cands = [
        {
            "source_event_type": "progress",
            "source_event_ts": _ts(0),
            "summary": "z",
            "evidence_paths": [],
        }
    ]
    survivors = kc.apply_dedup(cands, journal=[])
    assert survivors == cands


# ---------------------------------------------------------------- aggregate votes


def test_aggregate_majority_keep(kc):
    votes = {"abc123def456": ["KEEP", "KEEP", "DROP"]}
    out = kc.aggregate_per_candidate_votes(votes)
    assert out["abc123def456"] == "KEEP"


def test_aggregate_majority_drop(kc):
    votes = {"abc": ["DROP", "DROP", "KEEP"]}
    assert kc.aggregate_per_candidate_votes(votes)["abc"] == "DROP"


def test_aggregate_one_one_one_resolves_to_defer(kc):
    votes = {"abc": ["KEEP", "DROP", "DEFER"]}
    assert kc.aggregate_per_candidate_votes(votes)["abc"] == "DEFER"


def test_aggregate_two_defer_resolves_to_defer(kc):
    votes = {"abc": ["DEFER", "DEFER", "KEEP"]}
    assert kc.aggregate_per_candidate_votes(votes)["abc"] == "DEFER"


def test_aggregate_rejects_invalid_vote_count(kc):
    with pytest.raises(ValueError, match="exactly 3"):
        kc.aggregate_per_candidate_votes({"abc": ["KEEP", "KEEP"]})


# ---------------------------------------------------------------- where the next batch starts


def _g6_record(at: int, batch_ends: int, event_id: str) -> dict:
    payload = {"gate": "g6", "since_ts": "", "turn_end_ts": _ts(batch_ends)}
    return {"ts": _ts(at), "type": "gate_dispatched", "payload": payload, "event_id": event_id}


def _g6_verdict(at: int, answers: str | None = None, **payload) -> dict:
    payload.update(gate="g6", verdict="sound")
    if answers is not None:
        payload["dispatch_event_id"] = answers
    return {"ts": _ts(at), "type": "gate_verdict", "payload": payload, "event_id": f"v{at}"}


@pytest.mark.parametrize(
    "journal, start",
    [
        ([], ""),
        ([_g6_record(11, 10, "r1")], ""),
        ([_g6_record(11, 10, "r1"), _g6_verdict(30, "r1")], _ts(10)),
        ([_g6_record(11, 10, "r1"), _g6_verdict(30)], _ts(30)),
        ([_g6_record(11, 10, "r1"), _g6_verdict(30, "r1"), _g6_verdict(40, "r1")], _ts(10)),
        (
            [_g6_record(11, 10, "r1"), _g6_verdict(30, "r1"), _g6_verdict(40, supersedes="v30")],
            _ts(10),
        ),
        (
            [
                _g6_record(11, 10, "r1"),
                _g6_record(21, 20, "r2"),
                _g6_verdict(30, "r2"),
                _g6_verdict(40, "r1"),
            ],
            _ts(20),
        ),
    ],
    ids=[
        "no-row", "no-vote", "the-record-it-answers", "a-verdict-naming-no-record",
        "a-second-cycle-on-one-record", "a-vote-closed-again", "an-older-batch-voted-last",
    ],
)
def test_the_next_batch_starts_where_the_last_voted_one_ended(kc, journal, start):
    assert kc.next_batch_start(journal) == start


def test_a_record_no_longer_in_the_rows_leaves_every_row_to_the_next_batch(kc):
    """Rows are appended in order, so each row still there was written after the record."""
    assert kc.next_batch_start([_g6_verdict(30, "r1")]) == ""
    assert kc.next_batch_start([_g6_verdict(20), _g6_verdict(30, "r1")]) == _ts(20)


@pytest.mark.parametrize("damaged", [None, 7, "soon"])
def test_a_record_with_no_readable_end_leaves_the_time_of_the_vote(kc, damaged):
    record = _g6_record(11, 10, "r1")
    record["payload"]["turn_end_ts"] = damaged
    assert kc.next_batch_start([record, _g6_verdict(30, "r1")]) == _ts(30)


def test_a_malformed_reply_of_g6s_own_critic_is_not_a_candidate(kc):
    """It stands between the batch G6 judged and the verdict, so it is in the next window.

    Counted, it would arm the gate on what the gate itself wrote.
    """
    def violation(at: int, agent: str) -> dict:
        payload = {"pattern": "return_shape_violation", "agent": agent}
        return {"ts": _ts(at), "type": "error", "payload": payload}

    journal = [violation(10, "g-knowledge-critic"), violation(20, "ivy-builder-agent")]
    found = kc.extract_candidates(journal, since_ts=_ts(0), until_ts=_ts(50))
    assert [c["source_event_ts"] for c in found] == [_ts(20)]


def test_only_g6_rows_bound_the_next_batch(kc):
    """Another gate's verdict judges a spec, not the batch: its rows move nothing."""
    batch = [_g6_record(11, 10, "r1"), _g6_verdict(30, "r1")]
    other = [_g6_record(41, 40, "r2"), _g6_verdict(50, "r2"), _g6_verdict(60)]
    for row in other:
        row["payload"]["gate"] = "g4"
    assert kc.next_batch_start(batch + other) == _ts(10)


def test_the_latest_batch_end_is_the_latest_instant(kc):
    """Another offset sorts later as text and stands earlier in time."""
    journal = [_g6_record(11, 10, "r1"), _g6_record(21, 20, "r2")]
    journal[0]["payload"]["turn_end_ts"] = "2026-05-05T14:00:10+02:00"
    journal[1]["payload"]["turn_end_ts"] = "2026-05-05T12:00:20Z"
    journal += [_g6_verdict(30, "r1"), _g6_verdict(40, "r2")]
    assert kc.next_batch_start(journal) == "2026-05-05T12:00:20Z"


def test_another_error_of_g6s_critic_is_still_a_candidate(kc):
    payload = {"pattern": "mcp_timeout", "agent": "g-knowledge-critic"}
    journal = [{"ts": _ts(10), "type": "error", "payload": payload}]
    (found,) = kc.extract_candidates(journal, since_ts=_ts(0), until_ts=_ts(50))
    assert found["summary"] == "mcp_timeout"


@pytest.mark.parametrize("other_gate", [False, True])
def test_a_verdict_that_names_no_g6_record_offers_the_voted_rows_again(kc, other_gate):
    """The id of another gate's row, or one written wrong, names no batch."""
    voted = {"ts": _ts(5), "type": "progress", "payload": {"kind": "candidate_learning", "summary": "a"}}
    journal = [voted, _g6_record(11, 10, "r1"), _g6_verdict(30, "r2")]
    if other_gate:
        g4 = _g6_record(12, 11, "r2")
        journal.insert(2, g4 | {"payload": g4["payload"] | {"gate": "g4"}})
    since = kc.next_batch_start(journal)
    assert since == ""
    assert len(kc.extract_candidates(journal, since_ts=since, until_ts=_ts(50))) == 1


_LEARNING = {"kind": "candidate_learning"}
_UNSOUND = {"gate": "g4", "verdict": "unsound"}


@pytest.mark.parametrize(
    "row_type, payload, summary",
    [
        ("progress", _LEARNING | {"summary": {"a": 1}}, "{'a': 1}"),
        ("progress", _LEARNING | {"summary": 42}, "42"),
        ("progress", _LEARNING | {"summary": None}, ""),
        ("progress", {"kind": "fix_attempt", "text": ["a", "b"]}, "['a', 'b']"),
        ("error", {"pattern": 404}, "404"),
        ("gate_verdict", _UNSOUND | {"patterns": [404, "#407"]}, "g4 unsound: 404,#407"),
        ("gate_verdict", _UNSOUND | {"patterns": 404}, "g4 unsound: 404"),
        ("gate_verdict", _UNSOUND | {"patterns": "#404"}, "g4 unsound: #404"),
        ("gate_verdict", _UNSOUND | {"patterns": None}, "g4 unsound: "),
    ],
)
def test_a_damaged_row_is_offered_with_its_value_as_text(kc, row_type, payload, summary):
    """The rows beside it are offered as before, and each candidate still gets its id."""
    whole = {"ts": _ts(20), "type": "progress", "payload": _LEARNING | {"summary": "whole"}}
    journal = [{"ts": _ts(10), "type": row_type, "payload": payload}, whole]
    found = kc.extract_candidates(journal, since_ts="", until_ts=_ts(50))
    assert [c["summary"] for c in found] == [summary, "whole"]
    assert kc.apply_dedup(found, journal) == found


def test_a_fix_attempt_keyed_by_a_number_still_gets_its_id(kc):
    payload = {"kind": "fix_attempt", "key": 42, "attempt": 1}
    journal = [{"ts": _ts(10), "type": "progress", "payload": payload}]
    found = kc.extract_candidates(journal, since_ts="", until_ts=_ts(50))
    assert [c["evidence_paths"] for c in found] == [["42"]]
    assert kc.apply_dedup(found, journal) == found


def test_a_captured_row_with_a_damaged_id_hides_no_other(kc):
    row = {"ts": _ts(10), "type": "error", "payload": {"pattern": "p"}}
    found = kc.extract_candidates([row], since_ts="", until_ts=_ts(50))
    damaged = {"type": "knowledge_captured", "payload": {"candidate_id": ["a list"]}}
    assert kc.apply_dedup(found, [damaged]) == found
    captured = {"candidate_id": kc.compute_candidate_id(found[0])}
    whole = {"type": "knowledge_captured", "payload": captured}
    assert kc.apply_dedup(found, [damaged, whole]) == []


def test_a_text_that_utf_8_cannot_carry_still_gets_an_id(kc):
    journal = [
        {"ts": _ts(10), "type": "error", "payload": {"pattern": "a \ud800 b"}},
        {"ts": _ts(20), "type": "error", "payload": {"pattern": "plain"}},
    ]
    found = kc.extract_candidates(journal, since_ts="", until_ts=_ts(50))
    assert len(found) == 2
    assert kc.apply_dedup(found, journal) == found


def _row(row_type: str, **payload) -> dict:
    return {"ts": _ts(15), "type": row_type, **payload}


@pytest.mark.parametrize(
    "damaged",
    [
        "bare text",
        None,
        42,
        ["a", "list"],
        _row("knowledge_captured"),
        _row("knowledge_captured", payload=None),
        _row("knowledge_captured", payload="text"),
        _row("error"),
        _row("error", payload=None),
        _row("error", payload={}),
        _row("error", payload=["pattern"]),
        _row("progress", payload="text"),
        _row("gate_verdict", payload="text"),
        _row("gate_dispatched", payload="text"),
    ],
    ids=repr,
)
def test_a_row_with_no_payload_to_read_is_passed_over(kc, damaged):
    """The rows beside it bound the batch, are offered and are dropped as if it were not there."""
    whole = [
        _g6_record(3, 2, "r1"),
        _g6_verdict(4, "r1"),
        _learning(_ts(10), "first"),
        _learning(_ts(20), "second"),
    ]
    (first,) = kc.extract_candidates(whole, since_ts=_ts(2), until_ts=_ts(10))
    captured = {"candidate_id": kc.compute_candidate_id(first)}
    whole.append({"ts": _ts(30), "type": "knowledge_captured", "payload": captured})
    for at in range(len(whole) + 1):
        journal = [*whole[:at], damaged, *whole[at:]]
        since = kc.next_batch_start(journal)
        assert since == _ts(2), at
        found = kc.extract_candidates(journal, since_ts=since, until_ts=_ts(50))
        assert [c["summary"] for c in found] == ["first", "second"], at
        assert [c["summary"] for c in kc.apply_dedup(found, journal)] == ["second"], at
