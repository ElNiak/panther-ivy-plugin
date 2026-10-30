"""Unit tests for hooks/scripts/lib/workflow_state/knowledge_capture.py."""

from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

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
        for mod_name in list(sys.modules):
            if mod_name.startswith("lib.workflow_state"):
                del sys.modules[mod_name]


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
