"""The deferred fan-out's drain (ticket 03, D9 + D12).

Hooks detect and record; the orchestrator dispatches at its next turn boundary.
That hand-off is only safe if the drain is idempotent, and "a durable record
nobody consumes" is this plugin's recurring failure shape — `pending_dispatch`
had a writer long before it had a consumer, and G1 had a dispatch
instruction and no `gate_dispatched` writer at all (it has a hook,
`record/g1-blueprint-done.py`, since hook-review ticket 33 -- see the cases at
the end of this file).

So the pairing rule lives in code and is tested here, rather than living only in
`skills/ivy/SKILL.md`'s prose. The map these changes come from is named for
mechanisms believed live on the strength of their own source text; an
idempotency rule asserted only in an instruction would be one more of them.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state.owed_gates import (  # noqa: E402
    DEFERRED_GATES,
    GAP_GATES,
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


def _verdict(gate: str, minutes_ago: int, verdict: str = "sound") -> dict:
    return {
        "type": "gate_verdict",
        "ts": _ts(minutes_ago),
        "event_id": f"v-{gate}-{minutes_ago}",
        "payload": {"gate": gate, "verdict": verdict, "vote": "2-of-3"},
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
    """The caller dispatches one per turn; FIFO is what keeps the queue moving."""
    journal = [_dispatched("g3", 5), _dispatched("g2", 30), _dispatched("g5", 15)]
    assert _gates(owed_gates(journal, now=NOW)) == ["g2", "g5", "g3"]


def test_a_gate_appears_at_most_once():
    journal = [_dispatched("g2", 30), _dispatched("g2", 10)]
    rows = owed_gates(journal, now=NOW)
    assert _gates(rows) == ["g2"]
    assert rows[0]["ts"] == _ts(10), "the newest unpaired dispatch represents the gate"


def test_stale_dispatches_fall_out_of_the_window():
    """Past 2 h the session has moved on; a ~90 s fan-out would cost more than it informs."""
    assert owed_gates([_dispatched("g2", 60 * 3)], now=NOW) == []
    assert _gates(owed_gates([_dispatched("g2", 60)], now=NOW)) == ["g2"]


@pytest.mark.parametrize("gate", sorted(DEFERRED_GATES))
def test_every_deferred_gate_drains_through_here(gate):
    assert _gates(owed_gates([_dispatched(gate, 10)], now=NOW)) == [gate]


@pytest.mark.parametrize("gate", ["g0", "g6", "g7", "g8"])
def test_gates_that_do_not_defer_are_ignored(gate):
    """G0/G6 have their own Phase 1.5 branches; G7/G8 dispatch in triage-ops.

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
# The hooks' `python3` is 3.10.12, whose `datetime.fromisoformat` rejects a
# trailing `Z`: `_parse` returned None for one, so a Z-stamped row was neither
# owed nor able to pair (hook-review ticket 44). Every live writer emits
# `+00:00` today; the parser is shared, so it is fixed once, here.


def test_a_z_suffixed_timestamp_parses_as_utc():
    assert _parse("2026-05-05T11:50:00.123Z") == datetime(
        2026, 5, 5, 11, 50, 0, 123000, tzinfo=timezone.utc
    )
    assert _parse("2026-05-05T11:50:00Z") == datetime(2026, 5, 5, 11, 50, tzinfo=timezone.utc)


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
    """All six, not just G0b — two live sessions reading one owed gate would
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


_G1_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "g1-blueprint-done.py"
_TURN_END_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "turn-end.py"
_HOOK_SID = "3c9e7b21-5a40-4f1e-9d2a-6b8c0e4f1a57"


def _run_real_hook(script: Path, payload: dict, tmp_path: Path) -> None:
    import json
    import os
    import subprocess

    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr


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


def _answer(gate: str, minutes_ago: int, answer: str, answers: str = "v-held") -> dict:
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
        _answer("g2", 20, "fix"),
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


@pytest.mark.parametrize("gate", sorted(DEFERRED_GATES))
def test_every_deferred_gate_can_be_held(gate):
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
    found = gap_blocked_gates(str(tmp_path))
    assert found.by_gate == {}
    assert found.unreadable == ["t-00000000000a.yaml", "t-00000000000b.yaml"]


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


@pytest.mark.parametrize("gate", ["g0", "g0b", "g6", "g7", "g8"])
def test_a_gate_that_opens_no_gap_ticket_is_never_blocked(tmp_path, gate):
    _gap(tmp_path, 1, gate)
    assert gap_blocked_gates(str(tmp_path)).by_gate == {}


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
