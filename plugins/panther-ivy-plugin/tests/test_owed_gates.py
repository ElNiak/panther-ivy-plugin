"""The deferred fan-out's drain (ticket 03, D9 + D12).

Hooks detect and record; the orchestrator dispatches at its next turn boundary.
That hand-off is only safe if the drain is idempotent, and "a durable record
nobody consumes" is this plugin's recurring failure shape — `pending_dispatch`
had a writer long before it had a consumer, and G1 had a dispatch
instruction and no `gate_dispatched` writer at all (it has a hook,
`record/phase-gates.py`, since hook-review ticket 33 -- see the cases at
the end of this file).

So the pairing rule lives in code and is tested here, rather than living only in
`skills/ivy/SKILL.md`'s prose. The map these changes come from is named for
mechanisms believed live on the strength of their own source text; an
idempotency rule asserted only in an instruction would be one more of them.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._gate_votes import CITED, vote_unsound
from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state.owed_gates import (  # noqa: E402
    DEFERRED_GATES,
    GAP_GATES,
    REFUSING_GATES,
    USER_ANSWER_VOTE,
    _parse,
    gap_blocked_gates,
    held_gates,
    is_user_answer,
    owed_gates,
)

NOW = datetime(2026, 5, 5, 12, 0, tzinfo=timezone.utc)


def _ts(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def _dispatched(gate: str, minutes_ago: int, artifact: str = "a.ivy") -> dict:
    return {
        "type": "gate_dispatched",
        "ts": _ts(minutes_ago),
        "event_id": f"d-{gate}-{minutes_ago}",
        "payload": {"gate": gate, "trigger": "test", "artifact": artifact},
    }


def _verdict(
    gate: str, minutes_ago: int, verdict: str = "sound", *, names: str | None = None
) -> dict:
    """A vote's row; ``names`` is the dispatch it names, if any."""
    payload = {"gate": gate, "verdict": verdict, "vote": "2-of-3"}
    if names is not None:
        payload["dispatch_event_id"] = names
    return {
        "type": "gate_verdict",
        "ts": _ts(minutes_ago),
        "event_id": f"v-{gate}-{minutes_ago}",
        "payload": payload,
    }


def _gates(rows) -> list:
    return [r["gate"] for r in rows]


# --------------------------------------------------------------- the core pairing

def test_unpaired_dispatch_is_owed():
    assert _gates(owed_gates([_dispatched("g2", 10)], now=NOW)) == ["g2"]


def test_a_later_verdict_drains_it():
    """The verdict IS the consume-marker. No separate marker exists."""
    journal = [_dispatched("g2", 10), _verdict("g2", 5)]
    assert owed_gates(journal, now=NOW) == []


def test_draining_is_idempotent_across_repeated_reads():
    """Re-reading the journal must not re-dispatch.

    D12 keeps both a durable record and an in-turn directive, which is exactly
    the shape that double-fires if the drain is not a pure function of the
    journal. Three identical reads, three identical answers.
    """
    journal = [_dispatched("g2", 10), _verdict("g2", 5)]
    for _ in range(3):
        assert owed_gates(journal, now=NOW) == []


def test_an_earlier_verdict_does_not_drain_a_newer_dispatch():
    """A second artifact after a closed cycle re-owes the gate."""
    journal = [_dispatched("g2", 60), _verdict("g2", 50), _dispatched("g2", 10)]
    assert _gates(owed_gates(journal, now=NOW)) == ["g2"]


def test_verdict_for_a_different_gate_does_not_drain():
    journal = [_dispatched("g2", 10), _verdict("g3", 5)]
    assert _gates(owed_gates(journal, now=NOW)) == ["g2"]


# --------------------------------------------------------------- ordering and scope

def test_oldest_first_so_nothing_starves():
    """The caller dispatches one at a time; FIFO is what keeps the queue moving."""
    journal = [_dispatched("g3", 5), _dispatched("g2", 30), _dispatched("g5", 15)]
    assert _gates(owed_gates(journal, now=NOW)) == ["g2", "g5", "g3"]


def test_a_gate_appears_at_most_once_for_one_file():
    journal = [_dispatched("g2", 30), _dispatched("g2", 10)]
    rows = owed_gates(journal, now=NOW)
    assert _gates(rows) == ["g2"]
    assert rows[0]["ts"] == _ts(10), "the newest unpaired dispatch represents the file"


# --------------------------------------------------------------- a gate and its file
#
# A verdict answers for one file. Paired by the gate alone, one G2 vote cleared
# every layer file written before it, and nobody had judged the others.


def _files(rows) -> list:
    return [r["artifact"] for r in rows]


def _two_files() -> list[dict]:
    return [_dispatched("g2", 30, "a.ivy"), _dispatched("g2", 20, "b.ivy")]


def test_two_files_of_one_gate_are_owed_apart_oldest_first():
    assert _files(owed_gates(_two_files(), now=NOW)) == ["a.ivy", "b.ivy"]


@pytest.mark.parametrize(
    "named, left", [("d-g2-30", ["b.ivy"]), ("d-g2-20", ["a.ivy"])]
)
def test_one_verdict_settles_only_the_file_it_judged(named, left):
    journal = [*_two_files(), _verdict("g2", 10, names=named)]
    assert _files(owed_gates(journal, now=NOW)) == left


def test_a_verdict_closes_every_earlier_dispatch_of_its_file():
    """Two quick edits of one file ask one question, whichever row the critics named."""
    journal = [
        _dispatched("g2", 40, "a.ivy"),
        _dispatched("g2", 30, "a.ivy"),
        _verdict("g2", 10, names="d-g2-40"),
    ]
    assert owed_gates(journal, now=NOW) == []


@pytest.mark.parametrize("voted, left", [(10, ["a.ivy"]), (25, ["b.ivy"])])
def test_a_verdict_that_names_no_dispatch_belongs_to_the_newest_one_before_it(voted, left):
    """A row written before votes named their dispatch, or by hand without the id."""
    journal = [*_two_files(), _verdict("g2", voted)]
    assert _files(owed_gates(journal, now=NOW)) == left


def test_a_verdict_that_names_no_dispatch_passes_over_another_gates_rows():
    journal = [_dispatched("g2", 30, "a.ivy"), _dispatched("g3", 20, "b.ivy"), _verdict("g2", 10)]
    owed = owed_gates(journal, now=NOW)
    assert [(r["gate"], r["artifact"]) for r in owed] == [("g3", "b.ivy")]


def test_a_verdict_that_names_no_dispatch_answers_none_of_its_own_instant():
    """A row is asked before it is answered, so the vote belongs to the one before."""
    journal = [*_two_files(), _verdict("g2", 20)]
    assert _files(owed_gates(journal, now=NOW)) == ["b.ivy"]


def test_of_two_dispatches_of_one_instant_the_later_row_is_the_newest():
    files = [_dispatched("g2", 20, "a.ivy"), _dispatched("g2", 20, "b.ivy")]
    assert _files(owed_gates([*files, _verdict("g2", 10)], now=NOW)) == ["a.ivy"]
    twice = [{**_dispatched("g2", 20), "event_id": name} for name in ("d-first", "d-later")]
    assert [r["event_id"] for r in owed_gates(twice, now=NOW)] == ["d-later"]


def test_a_verdict_naming_a_dispatch_the_journal_lost_closes_nothing():
    """Its file cannot be told, and a file asked about again is the cheaper mistake."""
    journal = [*_two_files(), _verdict("g2", 10, names="d-rotated-away")]
    assert _files(owed_gates(journal, now=NOW)) == ["a.ivy", "b.ivy"]


def test_dispatches_that_name_no_file_pair_by_the_gate():
    journal = [_dispatched("g7", 30, None), _dispatched("g7", 20, None)]
    assert len(owed_gates(journal, now=NOW)) == 1
    assert owed_gates([*journal, _verdict("g7", 10, names="d-g7-20")], now=NOW) == []


def test_a_verdict_that_names_no_dispatch_closes_a_gate_whose_rows_name_no_file():
    assert owed_gates([_dispatched("g7", 30, None), _verdict("g7", 10)], now=NOW) == []


def test_an_artifact_that_is_no_text_pairs_as_none():
    journal = [_dispatched("g2", 30, ["a.ivy"]), _verdict("g2", 10, names="d-g2-30")]
    assert len(owed_gates(journal[:1], now=NOW)) == 1
    assert owed_gates(journal, now=NOW) == []


def test_a_peers_vote_on_the_same_file_closes_ours():
    """The peer's vote names the peer's dispatch, and it is the same file."""
    ours = _dispatched_by("g2", 30, OURS)
    peers = _dispatched_by("g2", 20, THEIRS)
    journal = [ours, peers, _verdict("g2", 10, names="d-g2-20")]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []


# --------------------------------------------------------------- the runs of one test
#
# Every finished run gets its trace review. A run that did not finish is passed over
# only when a later run of the same test on the same implementation finished.


def _run_of(minutes_ago: int, verdict: str, **changed) -> dict:
    row = _dispatched("g5", minutes_ago, f"out/run-{minutes_ago}")
    row["payload"]["artifacts"] = {
        "output_dir": f"out/run-{minutes_ago}",
        "protocol": "bgp",
        "test_name": "bgp_test",
        "iut_name": "frr",
        "verdict": verdict,
        **changed,
    }
    return row


@pytest.mark.parametrize("verdict", ["pass", "fail"])
def test_every_finished_run_is_owed_its_review(verdict):
    journal = [_run_of(30, verdict), _run_of(20, "pass")]
    assert _files(owed_gates(journal, now=NOW)) == ["out/run-30", "out/run-20"]


@pytest.mark.parametrize("verdict", ["incomplete", "timeout", "error"])
def test_an_unfinished_run_waits_for_no_review_once_a_later_one_finished(verdict):
    journal = [_run_of(30, verdict), _run_of(20, "fail")]
    assert _files(owed_gates(journal, now=NOW)) == ["out/run-20"]


@pytest.mark.parametrize(
    "later",
    [
        _run_of(20, "timeout"),
        _run_of(20, "pass", test_name="another_test"),
        _run_of(20, "pass", iut_name="bird"),
        _run_of(20, "pass", protocol="quic"),
    ],
)
def test_an_unfinished_run_is_still_owed_beside_any_other_run(later):
    journal = [_run_of(30, "incomplete"), later]
    assert _files(owed_gates(journal, now=NOW)) == ["out/run-30", "out/run-20"]


def test_an_unfinished_run_after_a_finished_one_is_owed():
    journal = [_run_of(30, "pass"), _run_of(20, "timeout")]
    assert _files(owed_gates(journal, now=NOW)) == ["out/run-30", "out/run-20"]


@pytest.mark.parametrize("key", ["test_name", "iut_name", "protocol"])
def test_a_run_that_does_not_say_what_it_ran_is_never_passed_over(key):
    journal = [_run_of(30, "error", **{key: ""}), _run_of(20, "pass", **{key: ""})]
    assert _files(owed_gates(journal, now=NOW)) == ["out/run-30", "out/run-20"]


def test_stale_dispatches_fall_out_of_the_window():
    """Past 2 h the session has moved on; a ~90 s fan-out would cost more than it informs."""
    assert owed_gates([_dispatched("g2", 60 * 3)], now=NOW) == []
    assert _gates(owed_gates([_dispatched("g2", 60)], now=NOW)) == ["g2"]


@pytest.mark.parametrize("gate", sorted(DEFERRED_GATES))
def test_every_deferred_gate_drains_through_here(gate):
    assert _gates(owed_gates([_dispatched(gate, 10)], now=NOW)) == [gate]


@pytest.mark.parametrize("gate", ["g0", "g6"])
def test_gates_that_do_not_defer_are_ignored(gate):
    """G0 and G6 have their own Phase 1.5 branches.

    Claiming them here would open a second dispatch path for a gate that already
    has one, and two fan-outs open at once make `record/return-shape.py`'s tally
    ambiguous — it writes nothing at all.
    """
    assert owed_gates([_dispatched(gate, 10)], now=NOW) == []


# --------------------------------------------------------------- malformed input

def test_artifact_and_event_id_are_carried_through():
    rows = owed_gates([_dispatched("g5", 10, artifact="out/run-7")], now=NOW)
    assert rows[0]["artifact"] == "out/run-7"
    assert rows[0]["event_id"] == "d-g5-10"
    assert rows[0]["observed_action"] is None


def test_observed_action_is_carried_through_for_g0b():
    """Journal map ticket 15: a G0b row's artifact is the plan and the action
    rides beside it; the drain hands both to the orchestrator so it need not
    re-read the journal to fan out.
    """
    row = _dispatched("g0b", 10, artifact="/plans/p.md")
    row["payload"]["observed_action"] = "echo hi"
    rows = owed_gates([row], now=NOW)
    assert rows[0]["artifact"] == "/plans/p.md"
    assert rows[0]["observed_action"] == "echo hi"


@pytest.mark.parametrize("journal", [
    [],
    None,
    [{"type": "gate_dispatched", "ts": _ts(10)}],           # no payload
    [{"type": "gate_dispatched", "ts": "not-a-date", "payload": {"gate": "g2"}}],
    [{"type": "gate_dispatched", "payload": {"gate": "g2"}}],  # no ts
    ["not a dict"],
    [{"type": "gate_dispatched", "ts": "not-a-date", "payload": {"gate": "g2", "artifact": ["a"]}}],
    [{"type": "gate_dispatched", "ts": _ts(10), "payload": "not a dict"}],
])
def test_malformed_entries_never_raise(journal):
    """This runs on the orchestrator's hot path; a journal it cannot parse must
    degrade to "nothing owed", never to an exception.
    """
    assert owed_gates(journal, now=NOW) == []


def test_naive_timestamps_are_read_as_utc():
    """Older entries were written without an offset; they must still pair."""
    naive = NOW.replace(tzinfo=None)
    journal = [
        {"type": "gate_dispatched", "ts": (naive - timedelta(minutes=10)).isoformat(),
         "payload": {"gate": "g2", "artifact": "a.ivy"}},
        {"type": "gate_verdict", "ts": (naive - timedelta(minutes=5)).isoformat(),
         "payload": {"gate": "g2", "verdict": "sound", "vote": "2-of-3"}},
    ]
    assert owed_gates(journal, now=NOW) == []


# ------------------------------------------------ a `Z` suffix is the instant it names
#
# The journal's writers stamp `+00:00`, but `_parse` also reads Claude Code's transcripts,
# whose rows end in `Z`. A `_parse` that returned None for `Z` would pass over every
# transcript row, and over a journal row stamped that way, in silence.


@pytest.mark.parametrize("suffix", ["Z", "+00:00"])
def test_a_timestamp_with_z_or_an_offset_parses_as_utc(suffix):
    assert _parse(f"2026-05-05T11:50:00.123{suffix}") == datetime(
        2026, 5, 5, 11, 50, 0, 123000, tzinfo=timezone.utc
    )
    assert _parse(f"2026-05-05T11:50:00{suffix}") == datetime(
        2026, 5, 5, 11, 50, tzinfo=timezone.utc
    )


def test_a_z_suffixed_dispatch_is_owed():
    entry = _dispatched("g1", 0)
    entry["ts"] = "2026-05-05T11:50:00.000Z"
    assert _gates(owed_gates([entry], now=NOW)) == ["g1"]


def test_a_z_suffixed_verdict_pairs_an_offset_dispatch_by_instant():
    """`.124Z` is 0.6 ms after `.123400+00:00`; string order says the same, by luck."""
    dispatch = _dispatched("g2", 0)
    dispatch["ts"] = "2026-05-05T11:50:00.123400+00:00"
    verdict = _verdict("g2", 0)
    verdict["ts"] = "2026-05-05T11:50:00.124Z"
    assert owed_gates([dispatch, verdict], now=NOW) == []


def test_an_earlier_z_verdict_does_not_pair_a_later_dispatch():
    """`.123Z` sorts AFTER `.123400+00:00` as a string but is 0.4 ms earlier."""
    dispatch = _dispatched("g2", 0)
    dispatch["ts"] = "2026-05-05T11:50:00.123400+00:00"
    verdict = _verdict("g2", 0)
    verdict["ts"] = "2026-05-05T11:50:00.123Z"
    assert _gates(owed_gates([dispatch, verdict], now=NOW)) == ["g2"]


# --------------------------------------------------------------- session ownership
#
# The journal is SHARED between concurrent sessions on a protocol. Without a
# filter, Phase 1.4 would drain a peer's `gate_dispatched` and fan out three
# critics on their artifact — and for G0b render a plan-fidelity verdict about a
# stranger's action, offering this user a revert for work they did not do. That
# is precisely the defect 03-A fixed at the writer, reappearing at the consumer.
#
# Unlike `plan_approved`, this plugin OWNS the `gate_dispatched` writer, so the
# id is stamped on the entry itself and no watermark side-channel is needed.

OURS = "session-ours"
THEIRS = "session-theirs"


def _dispatched_by(gate: str, minutes_ago: int, session: str | None) -> dict:
    entry = _dispatched(gate, minutes_ago)
    if session is not None:
        # The envelope key (journal map ticket 14, from 02's ruling) -- until
        # 2026-09-21 the gate writers stamped it inside the payload instead.
        entry["session_id"] = session
    return entry


def test_our_own_gate_is_owed_to_us():
    journal = [_dispatched_by("g2", 10, OURS)]
    assert _gates(owed_gates(journal, now=NOW, session_id=OURS)) == ["g2"]


def test_a_peers_gate_is_not_ours_to_dispatch():
    journal = [_dispatched_by("g2", 10, THEIRS)]
    assert owed_gates(journal, now=NOW, session_id=OURS) == [], (
        "a peer's gate_dispatched was drained here — three critics would fan "
        "out on their artifact, and for G0b a plan-fidelity verdict would be "
        "rendered about a stranger's action"
    )


def test_an_unstamped_gate_is_not_ours_either():
    """Fail closed. An entry with no id predates the stamp or came from
    elsewhere; a missed fan-out is recoverable next turn, a verdict rendered
    about someone else's artifact is not.
    """
    journal = [_dispatched_by("g2", 10, None)]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []


def test_a_peers_gate_does_not_mask_our_own():
    """Both sessions working one protocol: each drains only its own."""
    journal = [_dispatched_by("g2", 30, THEIRS), _dispatched_by("g3", 10, OURS)]
    assert _gates(owed_gates(journal, now=NOW, session_id=OURS)) == ["g3"]
    assert _gates(owed_gates(journal, now=NOW, session_id=THEIRS)) == ["g2"]


def test_a_peers_verdict_still_closes_our_cycle():
    """Ownership decides who may DISPATCH, not what counts as done.

    If a peer already audited this gate after our dispatch, the question has
    been answered; asking it again spends three more agents on it.
    """
    journal = [_dispatched_by("g2", 10, OURS), _verdict("g2", 5)]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []


def test_omitting_the_session_drains_everything():
    """The offline-inspection path, kept explicit so nobody dispatches from it."""
    journal = [_dispatched_by("g2", 30, THEIRS), _dispatched_by("g3", 10, OURS)]
    assert _gates(owed_gates(journal, now=NOW)) == ["g2", "g3"]


@pytest.mark.parametrize("gate", sorted(DEFERRED_GATES))
def test_every_deferred_gate_is_session_scoped(gate):
    """Every one, not just G0b — two live sessions reading one owed gate would
    both dispatch, and `record/return-shape.py` would see six verdicts for it.
    """
    journal = [_dispatched_by(gate, 10, THEIRS)]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []


# ------------------------------------------------ the hook-written G1 and G6 records
# Hook-review ticket 33, landing ticket 15's rulings 1-4. G1 and G6 are recorded
# by hooks at their trigger events now; G1 drains here like the other deferred
# gates, and G6 stays out of the drain -- the orchestrator's Phase 1.5 branch
# pairs the g6 record itself, and a g6 record has no expiry. These run the REAL
# writers, so the rows under test are the rows production writes.


def test_window_hours_none_disables_the_freshness_window():
    """The writers' idempotency check has no window; the drain keeps its 2 h."""
    journal = [_dispatched_by("g1", 60 * 24 * 3, OURS)]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []
    assert _gates(
        owed_gates(journal, now=NOW, window_hours=None, session_id=OURS)
    ) == ["g1"]


_G1_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "phase-gates.py"
_TURN_END_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "turn-end.py"
_HOOK_SID = "3c9e7b21-5a40-4f1e-9d2a-6b8c0e4f1a57"


def _run_real_hook(script: Path, payload: dict, tmp_path: Path) -> None:
    env = {"IVY_WORKSPACE_ROOT": str(tmp_path), "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    run_hook_script(script, payload, env=env, cwd=tmp_path, timeout=30)


def _bgp_journal(tmp_path: Path) -> list[dict]:
    import yaml

    path = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
    return yaml.safe_load(path.read_text()) or []


def test_a_hook_written_g1_is_owed_to_its_session(tmp_path):
    from tests._reply import reply_blocks

    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True)
    _run_real_hook(
        _G1_HOOK,
        {
            "session_id": _HOOK_SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {
                "action": "set",
                "workflow": "build",
                "phase": "2",
                "protocol": "bgp",
            },
            "tool_response": reply_blocks(
                {"success": True, "protocol_dir": str(protocol_dir)}
            ),
        },
        tmp_path,
    )

    journal = _bgp_journal(tmp_path)
    (owed,) = owed_gates(journal, session_id=_HOOK_SID)
    assert owed["gate"] == "g1"
    assert owed["artifact"] == str(protocol_dir / ".panther-ivy" / "build-state.yaml")
    assert owed_gates(journal, session_id="a-peer-session") == []


def test_a_hook_written_g6_record_is_not_drained(tmp_path):
    """Ruling 3: G6 stays out of the drain; its Phase 1.5 branch pairs it."""
    from datetime import datetime, timedelta, timezone

    import yaml

    panther_dir = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
    panther_dir.mkdir(parents=True)
    (panther_dir / "active-workflow").write_text(
        yaml.safe_dump({"workflow": "refine", "phase": "compile", "session_id": _HOOK_SID})
    )
    (panther_dir / "workflow-journal.yaml").write_text(
        yaml.safe_dump(
            [
                {
                    "ts": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
                    "type": "progress",
                    "workflow": "refine",
                    "phase": "compile",
                    "payload": {
                        "kind": "candidate_learning",
                        "summary": "a fresh candidate",
                        "context": "test",
                    },
                    "event_id": "dddddddddddd",
                    "session_id": _HOOK_SID,
                }
            ]
        )
    )
    # The session-activity flag turn-end.py gates on; conftest points the
    # observability root at tmp_path/observability for every test.
    flag = tmp_path / "observability" / "sessions" / _HOOK_SID / "session-activity"
    flag.parent.mkdir(parents=True)
    flag.touch()

    _run_real_hook(_TURN_END_HOOK, {"session_id": _HOOK_SID}, tmp_path)

    journal = _bgp_journal(tmp_path)
    g6 = [
        e
        for e in journal
        if e.get("type") == "gate_dispatched" and e["payload"].get("gate") == "g6"
    ]
    assert len(g6) == 1, "the writer did not run, so this test would prove nothing"
    assert owed_gates(journal, session_id=_HOOK_SID) == []
    assert owed_gates(journal, window_hours=None, session_id=_HOOK_SID) == []


# --------------------------------------------------------------- held gates
#
# A deferred gate whose newest verdict for this session's dispatch is not SOUND
# HOLDS its protocol: specialist work on that protocol waits until the user
# answers accept or fix. The answer is journalled as a gate_verdict of its own,
# marked by its vote, and it releases the hold whichever way it goes -- a "fix"
# is written as UNSOUND, so without the marker it would hold the gate again.


def _answer(gate: str, minutes_ago: int, answer: str, answers: str = "v-g2-20") -> dict:
    return {
        "type": "gate_verdict",
        "ts": _ts(minutes_ago),
        "event_id": f"a-{gate}-{minutes_ago}",
        "payload": {
            "gate": gate,
            "verdict": "sound" if answer == "accept" else "unsound",
            "vote": USER_ANSWER_VOTE,
            "tier": USER_ANSWER_VOTE,
            "answer": answer,
            "answers": answers,
        },
    }


@pytest.mark.parametrize("verdict", ["abstain", "unsound"])
def test_a_verdict_that_is_not_sound_holds_our_gate(verdict):
    journal = [_dispatched_by("g2", 30, OURS), _verdict("g2", 20, verdict)]
    assert _gates(held_gates(journal, session_id=OURS)) == ["g2"]


def test_a_sound_verdict_holds_nothing():
    journal = [_dispatched_by("g2", 30, OURS), _verdict("g2", 20, "sound")]
    assert held_gates(journal, session_id=OURS) == []


def test_an_upper_case_sound_reads_as_sound():
    """The orchestrator's fallback path once wrote SOUND in upper case."""
    journal = [_dispatched_by("g2", 30, OURS), _verdict("g2", 20, "SOUND")]
    assert held_gates(journal, session_id=OURS) == []


def test_an_unpaired_dispatch_is_owed_not_held():
    journal = [_dispatched_by("g2", 10, OURS)]
    assert held_gates(journal, session_id=OURS) == []
    assert _gates(owed_gates(journal, now=NOW, session_id=OURS)) == ["g2"]


def test_a_held_gate_is_not_owed():
    """Held and owed never name the same gate: the verdict closed the fan-out."""
    journal = [_dispatched_by("g2", 30, OURS), _verdict("g2", 20, "abstain")]
    assert owed_gates(journal, now=NOW, session_id=OURS) == []


def test_a_newer_sound_verdict_releases_the_hold():
    journal = [
        _dispatched_by("g2", 30, OURS),
        _verdict("g2", 20, "abstain"),
        _verdict("g2", 10, "sound"),
    ]
    assert held_gates(journal, session_id=OURS) == []


@pytest.mark.parametrize("answer", ["accept", "fix"])
def test_the_users_answer_releases_the_hold_either_way(answer):
    journal = [
        _dispatched_by("g2", 30, OURS),
        _verdict("g2", 20, "abstain"),
        _answer("g2", 10, answer),
    ]
    assert held_gates(journal, session_id=OURS) == []


def test_a_hold_never_expires():
    """Owed falls out of its window; a hold lasts until it is released."""
    days = 60 * 24 * 10
    journal = [_dispatched_by("g2", days + 5, OURS), _verdict("g2", days, "unsound")]
    assert _gates(held_gates(journal, session_id=OURS)) == ["g2"]


def test_a_peers_held_gate_does_not_hold_us():
    journal = [_dispatched_by("g2", 30, THEIRS), _verdict("g2", 20, "abstain")]
    assert held_gates(journal, session_id=OURS) == []
    assert _gates(held_gates(journal, session_id=THEIRS)) == ["g2"]


def test_an_unstamped_dispatch_holds_no_session():
    journal = [_dispatched_by("g2", 30, None), _verdict("g2", 20, "abstain")]
    assert held_gates(journal, session_id=OURS) == []


def test_a_peers_newer_verdict_releases_our_hold():
    """Verdicts are not session-filtered: whoever audits the gate closes it."""
    peers_sound = _verdict("g2", 10, "sound")
    peers_sound["session_id"] = THEIRS
    journal = [_dispatched_by("g2", 30, OURS), _verdict("g2", 20, "abstain"), peers_sound]
    assert held_gates(journal, session_id=OURS) == []


def test_a_fresh_dispatch_after_the_hold_is_owed_again():
    """The fix's edit records a new gate: it is owed, and the old hold is gone."""
    journal = [
        _dispatched_by("g2", 40, OURS),
        _verdict("g2", 30, "unsound"),
        _answer("g2", 20, "fix", answers="v-g2-30"),
        _dispatched_by("g2", 10, OURS),
    ]
    assert held_gates(journal, session_id=OURS) == []
    assert _gates(owed_gates(journal, now=NOW, session_id=OURS)) == ["g2"]


def test_a_fresh_record_after_an_unanswered_hold_is_owed_not_held():
    """The gate's newest record is the one owed or held; an older verdict answers nothing new."""
    journal = [
        _dispatched_by("g2", 40, OURS),
        _verdict("g2", 30, "abstain"),
        _dispatched_by("g2", 10, OURS),
    ]
    assert held_gates(journal, session_id=OURS) == []
    assert _gates(owed_gates(journal, now=NOW, session_id=OURS)) == ["g2"]


def test_an_answer_alone_holds_nothing():
    """A user answer with no critic verdict before it is not a hold."""
    journal = [_dispatched_by("g2", 30, OURS), _answer("g2", 20, "fix")]
    assert held_gates(journal, session_id=OURS) == []


def test_a_held_gate_carries_what_the_question_needs():
    dispatch = _dispatched_by("g2", 30, OURS)
    verdict = _verdict("g2", 20, "abstain")
    verdict["payload"]["vote"] = "2-of-3"
    verdict["payload"]["tally"] = "SOUND/SOUND/UNSOUND"
    (held,) = held_gates([dispatch, verdict], session_id=OURS)
    assert held == {
        "gate": "g2",
        "artifact": "a.ivy",
        "verdict": "abstain",
        "vote": "2-of-3",
        "tally": "SOUND/SOUND/UNSOUND",
        "verdict_event_id": "v-g2-20",
        "dispatch_event_id": "d-g2-30",
        "ts": _ts(20),
    }


def test_held_gates_come_oldest_verdict_first():
    journal = [
        _dispatched_by("g3", 50, OURS),
        _dispatched_by("g2", 40, OURS),
        _verdict("g2", 30, "abstain"),
        _verdict("g3", 20, "unsound"),
    ]
    assert _gates(held_gates(journal, session_id=OURS)) == ["g2", "g3"]


def _two_holds() -> list[dict]:
    """Two layer files, each with its own vote that was not SOUND."""
    first, second = _dispatched_by("g2", 50, OURS), _dispatched_by("g2", 40, OURS)
    second["payload"]["artifact"] = "b.ivy"
    return [
        first,
        second,
        _verdict("g2", 30, "abstain", names="d-g2-50"),
        _verdict("g2", 20, "unsound", names="d-g2-40"),
    ]


def test_two_files_of_one_gate_are_held_apart():
    held = held_gates(_two_holds(), session_id=OURS)
    assert [(h["artifact"], h["verdict"]) for h in held] == [
        ("a.ivy", "abstain"),
        ("b.ivy", "unsound"),
    ]


@pytest.mark.parametrize("answered, left", [("v-g2-30", "b.ivy"), ("v-g2-20", "a.ivy")])
def test_an_answer_releases_only_the_hold_it_names(answered, left):
    journal = [*_two_holds(), _answer("g2", 10, "accept", answers=answered)]
    assert _files(held_gates(journal, session_id=OURS)) == [left]


def test_an_answer_that_names_no_known_vote_releases_nothing():
    """The read prints each held vote's id, so a wrong one is put right and asked again."""
    journal = [*_two_holds(), _answer("g2", 10, "accept", answers="v-mistyped")]
    assert _files(held_gates(journal, session_id=OURS)) == ["a.ivy", "b.ivy"]


def test_a_sound_vote_on_another_file_leaves_the_hold():
    journal = _two_holds()
    journal[3] = _verdict("g2", 20, "sound", names="d-g2-40")
    assert _files(held_gates(journal, session_id=OURS)) == ["a.ivy"]


def test_a_newer_dispatch_of_another_file_does_not_hide_a_hold():
    later = _dispatched_by("g2", 10, OURS)
    later["payload"]["artifact"] = "c.ivy"
    journal = [*_two_holds(), later]
    assert _files(held_gates(journal, session_id=OURS)) == ["a.ivy", "b.ivy"]
    assert _files(owed_gates(journal, now=NOW, session_id=OURS)) == ["c.ivy"]


def test_a_vote_that_names_no_dispatch_holds_one_file():
    """The vote judged one file: the newest one asked about before it."""
    first, second = _two_holds()[:2]
    (held,) = held_gates([first, second, _verdict("g2", 20, "unsound")], session_id=OURS)
    assert held["artifact"] == "b.ivy"


def test_a_vote_that_names_no_dispatch_holds_nothing_once_its_file_is_asked_about_again():
    """It judged b.ivy, so the older a.ivy is still to be judged and is not held."""
    first, second = _two_holds()[:2]
    again = _dispatched_by("g2", 10, OURS)
    again["payload"]["artifact"] = "b.ivy"
    journal = [first, second, _verdict("g2", 20, "unsound"), again]
    assert held_gates(journal, session_id=OURS) == []
    assert _files(owed_gates(journal, now=NOW, session_id=OURS)) == ["a.ivy", "b.ivy"]


def test_a_vote_that_names_no_dispatch_can_belong_to_a_peers():
    """A peer asked about another file after us, so our own file was not judged."""
    ours, peers = _two_holds()[:2]
    peers["session_id"] = THEIRS
    journal = [ours, peers, _verdict("g2", 20, "unsound")]
    assert held_gates(journal, session_id=OURS) == []
    assert _files(owed_gates(journal, now=NOW, session_id=OURS)) == ["a.ivy"]
    assert _files(held_gates(journal, session_id=THEIRS)) == ["b.ivy"]


def test_an_answer_releases_the_file_of_a_vote_that_names_no_dispatch():
    """The answer goes where its vote went, whatever was asked about in between."""
    first, later = _two_holds()[:2]
    later["ts"] = _ts(20)
    journal = [
        first,
        _verdict("g2", 30, "unsound"),
        later,
        _answer("g2", 10, "accept", answers="v-g2-30"),
    ]
    assert _files(held_gates(journal[:3], session_id=OURS)) == ["a.ivy"]
    assert held_gates(journal, session_id=OURS) == []
    assert _files(owed_gates(journal, now=NOW, session_id=OURS)) == ["b.ivy"]


def test_an_answer_that_names_no_vote_releases_the_hold_of_a_named_one():
    """The newest verdict on a file counts, whether or not it names its dispatch."""
    answer = _answer("g2", 10, "accept")
    del answer["payload"]["answers"]
    named = _verdict("g2", 20, "unsound", names="d-g2-30")
    journal = [_dispatched_by("g2", 30, OURS), named, answer]
    assert _files(held_gates(journal[:2], session_id=OURS)) == ["a.ivy"]
    assert held_gates(journal, session_id=OURS) == []


@pytest.mark.parametrize("loop", ["v-g2-20", "v-g2-10"])
def test_verdicts_that_name_each_other_in_a_ring_never_hang(loop):
    ring = [_answer("g2", 20, "fix", answers="v-g2-10"), _answer("g2", 10, "fix", answers=loop)]
    for row, minutes in zip(ring, (20, 10)):
        row["event_id"] = f"v-g2-{minutes}"
    journal = [_dispatched_by("g2", 30, OURS), *ring]
    assert _files(owed_gates(journal, now=NOW, session_id=OURS)) == ["a.ivy"]


@pytest.mark.parametrize("gate", sorted(REFUSING_GATES))
def test_every_refusing_gate_can_be_held(gate):
    journal = [_dispatched_by(gate, 30, OURS), _verdict(gate, 20, "abstain")]
    assert _gates(held_gates(journal, session_id=OURS)) == [gate]


@pytest.mark.parametrize("gate", ["g0", "g6", "g7", "g8"])
def test_gates_with_their_own_routing_are_never_held(gate):
    journal = [_dispatched_by(gate, 30, OURS), _verdict(gate, 20, "abstain")]
    assert held_gates(journal, session_id=OURS) == []


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"vote": USER_ANSWER_VOTE}, True),
        ({"vote": "2-of-3"}, False),
        ({"vote": "inline-1-of-1"}, False),
        ({}, False),
        (None, False),
        ("user", False),
    ],
)
def test_a_user_answer_is_known_by_its_vote(payload, expected):
    assert is_user_answer(payload) is expected


def test_malformed_entries_never_raise_on_the_held_read():
    journal = [None, "x", {"type": "gate_verdict"}, {"payload": "x"}]
    assert held_gates(journal, session_id=OURS) == []


# --------------------------------------------------------------- the GAP tickets a gate waits on
#
# An UNSOUND vote of G1-G5 opens one work ticket per finding (the gate tally
# writer). While any of a gate's tickets is open and not deferred, the gate's
# next run is refused. The tickets are read from their files alone: each keeps
# its gate in the copied verdict payload, so journal rotation cannot release one.


def _gap(home: Path, n: int, gate: str = "g2", **fields) -> str:
    """Write a GAP ticket shaped as the gate tally writer writes it; return its id."""
    tid = f"t-{n:012x}"
    folder = home / ".panther-ivy" / "tickets"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"home": home.name, "event_id": "v-unsound"}
    ticket = {
        "id": tid,
        "kind": "work",
        "text": f"[GAP: #201] a missing guard at a.ivy:3 ({gate.upper()} UNSOUND)",
        "opened_at": "2026-10-12T07:00:00+00:00",
        "opened_by": "gate_tally_writer",
        "blockers": [],
        "notes": [],
        "history": [],
        "opener": {"kind": "journal_row", **row},
        "opened_citations": [
            {
                "kind": "journal_row",
                "pointer": row,
                "attached_at": "2026-10-12T07:00:00+00:00",
                "attached_by": OURS,
                "at_settling": True,
                "note": f"the {gate.upper()} gate_verdict",
                "payload_copy": {"gate": gate, "verdict": "unsound", "vote": "2-of-3"},
            }
        ],
    }
    ticket.update(fields)
    (folder / f"{tid}.yaml").write_text(yaml.safe_dump(ticket))
    return tid


def test_an_open_gap_ticket_blocks_its_gate(tmp_path):
    tid = _gap(tmp_path, 1)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {"g2": [tid]}


def test_a_closed_gap_ticket_blocks_nothing(tmp_path):
    _gap(tmp_path, 1, close={"by": "holder", "at": "2026-10-12T08:00:00+00:00", "word": "done"})
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


@pytest.mark.parametrize("close", [None, "", "settled by hand", ["done"]])
def test_a_close_that_is_no_mapping_leaves_the_gate_blocked(tmp_path, close):
    tid = _gap(tmp_path, 1, close=close)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {"g2": [tid]}


def test_a_close_that_is_an_empty_mapping_blocks_nothing(tmp_path):
    _gap(tmp_path, 1, close={})
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


def test_a_deferred_gap_ticket_blocks_nothing(tmp_path):
    _gap(tmp_path, 1, deferral={"on": "2026-10-12", "citations": []})
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"kind": "question"}, id="a-question-ticket"),
        pytest.param({"opened_by": "session"}, id="charted-by-a-session"),
        pytest.param({"opened_by": "question_recorder"}, id="opened-by-the-question-recorder"),
    ],
)
def test_a_ticket_the_gate_tally_writer_did_not_open_as_work_blocks_nothing(tmp_path, fields):
    _gap(tmp_path, 1, **fields)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


def test_a_ticket_blocks_only_its_own_gate_and_ids_come_sorted(tmp_path):
    later = _gap(tmp_path, 9, "g2")
    earlier = _gap(tmp_path, 3, "g2")
    other = _gap(tmp_path, 5, "g3")
    assert gap_blocked_gates(str(tmp_path)).by_gate == {"g2": [earlier, later], "g3": [other]}


def test_a_peers_gap_ticket_blocks_the_gate_too(tmp_path):
    """Every GAP ticket in the home counts, whichever session's fan-out opened it."""
    cite = {
        "kind": "journal_row",
        "pointer": {"home": tmp_path.name, "event_id": "v-peer"},
        "attached_at": "2026-10-12T07:00:00+00:00",
        "attached_by": THEIRS,
        "at_settling": True,
        "note": "the G2 gate_verdict",
        "payload_copy": {"gate": "g2", "verdict": "unsound", "vote": "3-of-3"},
    }
    tid = _gap(tmp_path, 1, opened_citations=[cite])
    assert gap_blocked_gates(str(tmp_path)).by_gate == {"g2": [tid]}


def test_an_unreadable_ticket_file_is_named_and_blocks_nothing(tmp_path):
    folder = tmp_path / ".panther-ivy" / "tickets"
    folder.mkdir(parents=True)
    (folder / "t-00000000000a.yaml").write_text("{not: [a list")
    (folder / "t-00000000000b.yaml").write_text("- a list, not a mapping\n")
    (folder / "t-00000000000c.yaml").write_bytes(b"text: caf\xe9\n")
    (folder / "t-00000000000d.yaml").write_text("opened_at: 2026-99-99\n")
    (folder / "t-00000000000e.yaml").write_text("[" * 5000 + "]" * 5000)
    found = gap_blocked_gates(str(tmp_path))
    assert found.by_gate == {}
    assert found.unreadable == [f"t-00000000000{n}.yaml" for n in "abcde"]


@pytest.mark.parametrize(
    "citations", [7, [{"kind": "journal_row", "payload_copy": 7}]], ids=["citations", "copy"]
)
def test_a_ticket_with_citations_of_a_wrong_shape_hides_no_other_ticket(tmp_path, citations):
    broken = _gap(tmp_path, 1, opened_citations=citations)
    whole = _gap(tmp_path, 2)
    found = gap_blocked_gates(str(tmp_path))
    assert found.by_gate == {"g2": [whole]}
    assert found.unreadable == [f"{broken}.yaml"]


def test_a_gap_ticket_naming_no_gate_is_named_not_guessed(tmp_path):
    """Its text says '(G2 UNSOUND)', but only the copied verdict names a gate."""
    tid = _gap(tmp_path, 1, opened_citations=[])
    found = gap_blocked_gates(str(tmp_path))
    assert found.by_gate == {}
    assert found.unattributed == [tid]


def test_an_interrupted_writes_temporary_is_never_read(tmp_path):
    _gap(tmp_path, 1)
    folder = tmp_path / ".panther-ivy" / "tickets"
    (folder / "t-000000000002.yaml.tmp").write_text("{not: [a list")
    found = gap_blocked_gates(str(tmp_path))
    assert list(found.by_gate) == ["g2"] and found.unreadable == []


def test_a_home_with_no_tickets_blocks_nothing(tmp_path):
    found = gap_blocked_gates(str(tmp_path))
    assert (found.by_gate, found.unreadable, found.unattributed) == ({}, [], [])


@pytest.mark.parametrize(
    "error",
    [
        "NotADirectoryError",
        pytest.param(
            "PermissionError",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root lists a mode-000 folder"),
        ),
    ],
)
def test_a_tickets_folder_that_cannot_be_listed_is_not_a_home_with_no_tickets(tmp_path, error):
    folder = tmp_path / ".panther-ivy" / "tickets"
    folder.parent.mkdir()
    if error == "PermissionError":
        folder.mkdir(mode=0)
    else:
        folder.write_text("a file, where the folder should be")
    try:
        with pytest.raises(OSError, match="tickets") as excinfo:
            gap_blocked_gates(str(tmp_path))
    finally:
        if error == "PermissionError":
            folder.chmod(0o755)
    assert excinfo.typename == error


@pytest.mark.parametrize("name", [".panther-ivy", ".panther-ivy/tickets"], ids=["state", "tickets"])
def test_a_link_that_leads_nowhere_is_not_a_home_with_no_tickets(tmp_path, name):
    link = tmp_path / name
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(tmp_path / "gone", target_is_directory=True)
    with pytest.raises(FileNotFoundError, match="tickets"):
        gap_blocked_gates(str(tmp_path))


def test_a_linked_state_folder_with_no_tickets_blocks_nothing(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / ".panther-ivy").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


@pytest.mark.parametrize("gate", ["g0", "g0b", "g6", "g7", "g8"])
def test_a_gate_that_opens_no_gap_ticket_is_never_blocked(tmp_path, gate):
    _gap(tmp_path, 1, gate)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


def test_triages_two_gates_are_drained_and_refuse_nothing():
    assert DEFERRED_GATES - REFUSING_GATES == {"g7", "g8"}
    assert REFUSING_GATES < DEFERRED_GATES


def test_the_gap_gates_are_the_gates_whose_vote_writes_records():
    from lib.gate_tally import DETERMINATION_GATES

    assert GAP_GATES == DETERMINATION_GATES


def test_a_ticket_the_record_writer_opened_blocks_its_gate(tmp_path, monkeypatch):
    """Through the writer the gate tally writer calls, so a change of shape is seen here."""
    from lib.workflow_state import record_writer

    home_dir = tmp_path / "protocol-testing" / "minip"
    home_dir.mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    home = record_writer.Home("minip", str(home_dir))
    payload = {"gate": "g4", "verdict": "unsound", "vote": "2-of-3", "tally": "UNSOUND/UNSOUND/SOUND"}
    with record_writer.record_hold(home, session_id=OURS) as hold:
        row = record_writer.citation(
            "journal_row",
            {"home": "minip", "event_id": "v-g4"},
            attached_at=hold.now,
            attached_by=OURS,
            note="the G4 gate_verdict",
            payload_copy=payload,
        )
        tid = record_writer.open_ticket(
            hold,
            kind="work",
            text="[GAP: #403] a check commented out at a.ivy:9 (G4 UNSOUND)",
            by="gate_tally_writer",
            opener={"kind": "journal_row", "home": "minip", "event_id": "v-g4"},
            opened_citations=[row],
        )
    assert gap_blocked_gates(str(home_dir)).by_gate == {"g4": [tid]}


# ------------------------------------------------- the file a GAP ticket's vote judged
#
# A ticket blocks its gate on the file its vote judged, not on another. The ticket
# does not name that file: its subject is where the finding sits. The determination
# the same vote wrote names it, and both cite the vote's `gate_verdict` row.


@pytest.fixture
def bgp(tmp_path, monkeypatch):
    """A workspace's ``bgp`` home with two model files, and the root the library reads."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    home = tmp_path / "protocol-testing" / "bgp"
    home.mkdir(parents=True)
    for name in ("one.ivy", "two.ivy"):
        (home / name).write_text("#lang ivy1.7\n")
    return home


def _determination(home: Path) -> Path:
    (path,) = (home / ".panther-ivy" / "determinations").glob("d-*.yaml")
    return path


@pytest.mark.parametrize("gate", ["g1", "g2", "g3", "g4"])
def test_a_ticket_blocks_its_gate_on_the_file_its_vote_judged_and_on_no_other(bgp, gate):
    tid = vote_unsound(bgp, gate, str(bgp / "one.ivy"), OURS)
    found = gap_blocked_gates(str(bgp))
    assert found.by_gate == {gate: [tid]}
    assert found.blocking(gate, str(bgp / "one.ivy")) == [tid]
    assert found.blocking(gate, str(bgp / "two.ivy")) == []
    assert found.judged == {tid: "protocol-testing/bgp/one.ivy"}


def test_the_place_a_ticket_cites_is_not_the_file_its_gate_waits_on(bgp):
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    cited = CITED.partition(":")[0]
    ticket = yaml.safe_load((bgp / ".panther-ivy" / "tickets" / f"{tid}.yaml").read_text())
    assert ticket["subject"]["file"] == cited
    assert gap_blocked_gates(str(bgp)).blocking("g2", str(bgp.parents[1] / cited)) == []


def test_each_file_waits_on_the_tickets_of_its_own_votes(bgp):
    one = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    two = vote_unsound(bgp, "g2", str(bgp / "two.ivy"), THEIRS)
    found = gap_blocked_gates(str(bgp))
    assert found.blocking("g2", str(bgp / "one.ivy")) == [one]
    assert found.blocking("g2", str(bgp / "two.ivy")) == [two]


def test_a_critic_whose_file_is_not_known_waits_on_every_ticket_of_its_gate(bgp):
    tids = [vote_unsound(bgp, "g2", str(bgp / name), OURS) for name in ("one.ivy", "two.ivy")]
    assert gap_blocked_gates(str(bgp)).blocking("g2", None) == sorted(tids)


def test_a_trace_review_waits_on_every_ticket_of_its_gate(bgp):
    """Each run writes a folder of its own, so no later review judges the same one."""
    tid = vote_unsound(bgp, "g5", str(bgp / "run-1"), OURS)
    found = gap_blocked_gates(str(bgp))
    assert found.blocking("g5", str(bgp / "run-2")) == [tid]
    assert found.judged == {}


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda text: None, id="gone"),
        pytest.param(lambda text: "{not: [a list\n" + text, id="unreadable"),
        pytest.param(lambda text: yaml.safe_dump([yaml.safe_load(text)]), id="a-list"),
        pytest.param(lambda text: text.replace("decider: gate", "decider: model"), id="a-model-act"),
        pytest.param(lambda text: _changed(text, subject=None), id="no-subject"),
        pytest.param(lambda text: _changed(text, subject="one.ivy"), id="subject-of-a-wrong-shape"),
        pytest.param(lambda text: _changed(text, citations=7), id="citations-of-a-wrong-shape"),
    ],
)
def test_a_ticket_whose_vote_names_no_file_blocks_the_gate_on_every_file(bgp, damage):
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    path = _determination(bgp)
    text = damage(path.read_text())
    if text is None:
        path.unlink()
    else:
        path.write_text(text)
    found = gap_blocked_gates(str(bgp))
    assert found.blocking("g2", str(bgp / "two.ivy")) == [tid]
    assert found.judged == {} and found.unreadable == []


def _changed(text: str, **fields) -> str:
    """A determination with fields replaced, the vote's row still named in its text."""
    record = yaml.safe_load(text)
    kept = str(record["citations"])
    return yaml.safe_dump({**record, "rationale": kept, **fields})


def test_two_votes_that_claim_one_ticket_leave_its_file_unknown(bgp):
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    path = _determination(bgp)
    other = _changed(path.read_text(), subject={"kind": "file_symbol", "file": "two.ivy"})
    path.with_name("d-00000000000a.yaml").write_text(other)
    assert gap_blocked_gates(str(bgp)).blocking("g2", str(bgp / "three.ivy")) == [tid]


def test_a_vote_with_one_record_that_names_no_file_leaves_its_file_unknown(bgp):
    """Two records of one vote that do not agree say nothing, so the wide refusal stands."""
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    path = _determination(bgp)
    other = _changed(path.read_text(), subject=None)
    path.with_name("d-00000000000a.yaml").write_text(other)
    found = gap_blocked_gates(str(bgp))
    assert found.blocking("g2", str(bgp / "two.ivy")) == [tid]
    assert found.judged == {}


def test_a_file_kept_or_asked_for_in_another_form_is_the_same_file(bgp):
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    path = _determination(bgp)
    kept = {"kind": "file_symbol", "file": str(bgp / "one.ivy")}
    path.write_text(_changed(path.read_text(), subject=kept))
    found = gap_blocked_gates(str(bgp))
    for form in (str(bgp / "one.ivy"), "protocol-testing/bgp/one.ivy", "bgp/one.ivy"):
        assert found.blocking("g2", form) == [tid], form
    assert found.blocking("g2", str(bgp / "two.ivy")) == []


def test_a_file_written_under_two_spellings_is_one_question(bgp):
    """The row keeps the path as it was given; only the comparison takes one form."""
    absolute, relative = str(bgp / "one.ivy"), "protocol-testing/bgp/one.ivy"
    rows = [
        _dispatched("g2", 40, absolute),
        _dispatched("g2", 30, relative),
        _dispatched("g2", 20, str(bgp / "two.ivy")),
    ]
    owed = owed_gates(rows, now=NOW)
    assert _files(owed) == [relative, str(bgp / "two.ivy")]
    vote = _verdict("g2", 10, "unsound", names="d-g2-40")
    assert _files(owed_gates([*rows, vote], now=NOW)) == [str(bgp / "two.ivy")]
    assert _files(held_gates([*rows, vote])) == [relative]


def test_one_file_name_in_two_folders_is_two_questions(bgp):
    first, second = str(bgp / "stack" / "one.ivy"), str(bgp / "tests" / "one.ivy")
    rows = [_dispatched("g2", 40, first), _dispatched("g2", 30, second)]
    vote = _verdict("g2", 10, "sound", names="d-g2-40")
    assert _files(owed_gates([*rows, vote], now=NOW)) == [second]


@pytest.mark.parametrize("damaged", ["a\0.ivy", "a\ud800.ivy"], ids=["nul", "surrogate"])
def test_a_text_that_no_path_can_hold_hides_no_other_row(bgp, damaged):
    whole = str(bgp / "one.ivy")
    rows = [_dispatched("g2", 40, damaged), _dispatched("g2", 30, whole)]
    assert _files(owed_gates(rows, now=NOW)) == [damaged, whole]


def test_a_judged_file_that_is_gone_is_still_the_same_file(bgp):
    tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), OURS)
    (bgp / "one.ivy").unlink()
    assert gap_blocked_gates(str(bgp)).blocking("g2", str(bgp / "one.ivy")) == [tid]
