"""The builder's claim check: ``hooks/scripts/pretooluse/builder-claim-g1.py``.

Workflow Navigation Landing 46, from 43's R5 and the user's plan-time rulings P1, P3 and P4. On
15's third round the relaunch's builder opened its effort's four work tickets, claimed the first
and wrote three layers in one dispatch with no ``"2"``, so G1 never voted. The hook denies a
**builder's** ``record act=claim`` of a **work** ticket whose **effort** has no G1 vote yet:

* a vote is any session's ``gate_verdict`` for ``g1`` newer than the effort's ``opened_at`` (a
  critics' vote of any verdict, or the user's answer to a held G1) (P1, R3);
* G1 is owed when this session has a ``gate_dispatched`` for ``g1`` newer than ``opened_at`` with
  no verdict after it; the reason then says to end the dispatch;
* otherwise the reason names ``set(build, "2")`` and then the end of the dispatch, whatever the
  flag's phase (R5 below ``"2"``, P4 at ``"2"`` or above).

Everything else passes on an ``[ivy-noop]`` line that names the check that declined, including a
home whose journal has rotated past the effort's opening (an archive exists and the live journal's
oldest row is newer than ``opened_at``), where a vote may sit in the archive (P1).

Every case runs the hook as a subprocess with ``IVY_WORKSPACE_ROOT`` pinned at a ``tmp_path``
holding its own ``protocol-testing/`` tree, as WNL 42's ``test_builder_clear_phase.py`` does.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "pretooluse" / "builder-claim-g1.py"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
BUILDER = "panther-ivy-plugin:ivy-builder-agent"

ME = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
EFFORT = "e-6c3f0a9d2b11"
EFFORT_2 = "e-0d4e5f6a7b8c"
WORK = "t-5f0b096b24c7"
WORK_2 = "t-b9e8a27976d2"
GAP = "t-45812747f8bf"
QUESTION = "t-823c90273405"
RESEARCH = "t-d229a3fde6f6"
LOOSE = "t-a1b2c3d4e5f6"

#: Minutes past 10:00 UTC on 2026-11-06. The effort opens at 10:50.
OPENED = 50
SET_2 = (
    'ivy_workflow_state(action="set", workflow="build", phase="2", protocol="minip")'
)


# ---------------------------------------------------------------------------
# Fixtures: a home, its flag, its effort, its tickets and its journal
# ---------------------------------------------------------------------------


def _ts(minute: int) -> str:
    return f"2026-11-06T{10 + minute // 60:02d}:{minute % 60:02d}:00+00:00"


def _home(tmp_path: Path, protocol: str = "minip") -> Path:
    root = tmp_path / "protocol-testing"
    root.mkdir(parents=True, exist_ok=True)
    home = root if protocol == "plugin" else root / protocol
    for directory in ("tickets", "efforts"):
        (home / ".panther-ivy" / directory).mkdir(parents=True, exist_ok=True)
    return home


def _flag(home: Path, *, phase: object = "0", session_id: str | None = ME) -> None:
    flag: dict = {
        "workflow": "build",
        "phase": phase,
        "started": _ts(40),
        "last_activity": _ts(40),
    }
    if session_id is not None:
        flag["session_id"] = session_id
    (home / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(flag), encoding="utf-8"
    )


def _effort(home: Path, effort_id: str = EFFORT, opened: int | None = OPENED) -> None:
    effort: dict = {
        "id": effort_id,
        "goal": "a minip model",
        "fog": [],
        "notes": [],
        "opened_by": "user",
        "opened_citations": [],
        "history": [],
    }
    if opened is not None:
        effort["opened_at"] = _ts(opened)
    (home / ".panther-ivy" / "efforts" / f"{effort_id}.yaml").write_text(
        yaml.safe_dump(effort), encoding="utf-8"
    )


def _ticket(
    home: Path,
    ticket_id: str = WORK,
    kind: str = "work",
    effort: str | None = EFFORT,
    opened_by: str = "session",
) -> None:
    ticket: dict = {
        "id": ticket_id,
        "kind": kind,
        "text": f"a {kind} ticket",
        "opened_at": _ts(OPENED + 5),
        "opened_by": opened_by,
        "blockers": [],
        "notes": [],
        "history": [],
    }
    if effort is not None:
        ticket["effort"] = effort
    (home / ".panther-ivy" / "tickets" / f"{ticket_id}.yaml").write_text(
        yaml.safe_dump(ticket), encoding="utf-8"
    )


def _classification(minute: int = 5) -> tuple:
    """The prose turn's first row, written before the user opened the effort."""
    return (
        "progress",
        {"kind": "classification", "summary": "build minip", "route": "build"},
        ME,
        minute,
    )


def _g1_dispatch(minute: int, session_id: str | None = ME) -> tuple:
    return (
        "gate_dispatched",
        {
            "gate": "g1",
            "trigger": "record/phase-gates.py",
            "artifact": "/w/protocol-testing/minip/.panther-ivy/build-state.yaml",
        },
        session_id,
        minute,
    )


def _verdict(
    minute: int,
    *,
    gate: str = "g1",
    verdict: str = "sound",
    vote: str = "3-of-3",
    session_id: str | None = ME,
    supersedes: str | None = None,
) -> tuple:
    closed_again = {"supersedes": supersedes} if supersedes else {}
    return (
        "gate_verdict",
        {"gate": gate, "verdict": verdict, "vote": vote, **closed_again},
        session_id,
        minute,
    )


def _journal(home: Path, *rows: tuple) -> None:
    entries = [
        {
            "event_id": f"{n:012x}",
            "payload": payload,
            "phase": "2",
            "session_id": sid,
            "ts": _ts(minute),
            "type": kind,
            "workflow": "build",
        }
        for n, (kind, payload, sid, minute) in enumerate(rows)
    ]
    (home / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump(entries), encoding="utf-8"
    )


def _archive(home: Path) -> None:
    """A rotation's archive: the oldest half of the journal, moved out of the live file."""
    archive = home / ".panther-ivy" / "journal-archive"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "2026-11-06.yaml").write_text(yaml.safe_dump([]), encoding="utf-8")


def _first_blueprint(
    tmp_path: Path, *, phase: object = "0", protocol: str = "minip"
) -> Path:
    """The relaunch's builder 2: the effort open, its work ticket open, no G1 row at all."""
    home = _home(tmp_path, protocol)
    _flag(home, phase=phase)
    _effort(home)
    _ticket(home)
    _journal(home, _classification())
    return home


def _payload(
    *,
    action: str = "record",
    act: str | None = "claim",
    state: object = None,
    protocol: str | None = "minip",
    session_id: str | None = ME,
    agent_type: str | None = BUILDER,
    agent_id: str | None = "a4444444444444444",
    permission_mode: str | None = None,
    tool: str = TOOL,
) -> dict:
    tool_input: dict = {"action": action}
    if act is not None:
        tool_input["act"] = act
    tool_input["state"] = json.dumps({"ticket_id": WORK}) if state is None else state
    if protocol is not None:
        tool_input["protocol"] = protocol
    payload: dict = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    if session_id is not None:
        payload["session_id"] = session_id
    if agent_type is not None:
        payload["agent_type"] = agent_type
    if agent_id is not None:
        payload["agent_id"] = agent_id
    if permission_mode is not None:
        payload["permission_mode"] = permission_mode
    return payload


def _run(payload: dict, tmp_path: Path) -> dict:
    (tmp_path / "protocol-testing").mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env.pop("IVY_SESSION_ID", None)
    proc = run_hook_script(HOOK, payload, env=env, inherit=False, timeout=30, raw=True)
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, proc.stdout
    return json.loads(lines[0])


def _denied(envelope: dict) -> bool:
    specific = envelope.get("hookSpecificOutput") or {}
    return specific.get("permissionDecision") == "deny"


def _reason(envelope: dict) -> str:
    return (envelope.get("hookSpecificOutput") or {}).get(
        "permissionDecisionReason", ""
    )


def _line(envelope: dict) -> str:
    return envelope.get("systemMessage", "")


def _passes_saying(envelope: dict, why: str) -> None:
    """A pass is an ``[ivy-noop]`` line that names the check that declined."""
    assert not _denied(envelope), _reason(envelope)
    line = _line(envelope)
    assert line.startswith("[ivy-noop] "), line
    assert why in line, line


def _denied_naming_set_2(envelope: dict) -> None:
    """The deny that sends the builder to record its blueprint phase and stop."""
    assert _denied(envelope), _line(envelope)
    assert _line(envelope).startswith("[ivy-g1] denied"), _line(envelope)
    reason = _reason(envelope)
    assert reason.startswith("[ivy-g1] Denied:"), reason
    assert SET_2 in reason, reason
    assert "end this dispatch" in reason, reason


# ---------------------------------------------------------------------------
# Denied: the effort's first blueprint has not stopped for G1
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phase", ["0", "1"])
def test_a_builders_work_claim_below_2_with_no_vote_is_denied_naming_set_2(
    phase, tmp_path
):
    """R5: below "2" the reason names the blueprint phase's set, then the end of the dispatch."""
    _first_blueprint(tmp_path, phase=phase)
    envelope = _run(_payload(), tmp_path)
    _denied_naming_set_2(envelope)
    assert f"phase {phase}" in _reason(envelope)
    assert WORK in _reason(envelope) and EFFORT in _reason(envelope)


@pytest.mark.parametrize("phase", ["2", "3", "10"])
def test_a_flag_at_2_or_above_with_no_vote_and_none_owed_is_denied_naming_set_2(
    phase, tmp_path
):
    """P4: with nothing owed, a repeated set of "2" is what makes G1's writer record the gate."""
    _first_blueprint(tmp_path, phase=phase)
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_no_build_flag_is_said_and_still_denied_naming_set_2(tmp_path):
    """The set the reason names writes the flag; a missing one does not let the claim through."""
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "active-workflow").unlink()
    envelope = _run(_payload(), tmp_path)
    _denied_naming_set_2(envelope)
    assert "no build flag" in _reason(envelope)


def test_a_flag_that_is_not_this_sessions_is_said_and_still_denied(tmp_path):
    """A peer's flag is reported in the reason; it is no vote."""
    home = _first_blueprint(tmp_path)
    _flag(home, phase="3", session_id=OTHER)
    envelope = _run(_payload(), tmp_path)
    _denied_naming_set_2(envelope)
    assert "no build flag" in _reason(envelope)


def test_g1_owed_to_this_session_is_denied_with_end_this_dispatch_only(tmp_path):
    """R5: with G1 owed the builder ends its dispatch; the loop fans the gate out."""
    home = _first_blueprint(tmp_path, phase="2")
    _journal(home, _classification(), _g1_dispatch(OPENED + 10))
    envelope = _run(_payload(), tmp_path)
    assert _denied(envelope)
    assert _line(envelope).startswith("[ivy-g1] denied"), _line(envelope)
    reason = _reason(envelope)
    assert "end this dispatch" in reason
    assert "G1 is owed" in reason
    assert 'action="set"' not in reason


def test_g1_owed_wins_over_a_flag_below_2(tmp_path):
    """A flag reset below "2" after the stop still ends the dispatch, not a second set."""
    home = _first_blueprint(tmp_path, phase="0")
    _journal(home, _classification(), _g1_dispatch(OPENED + 10))
    reason = _reason(_run(_payload(), tmp_path))
    assert "G1 is owed" in reason
    assert 'action="set"' not in reason


def test_a_vote_from_before_the_effort_opened_does_not_count(tmp_path):
    """An earlier effort's G1 vote releases nothing in a new effort (the opened_at bound)."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(1),
        _g1_dispatch(10),
        _verdict(20),
    )
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_an_earlier_efforts_vote_closed_again_after_the_opening_does_not_count(
    tmp_path,
):
    """A late reply closes the old vote again: a new row, but still the old blueprint's vote."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(1),
        _verdict(20, vote="2-of-3"),
        _verdict(OPENED + 10, supersedes=f"{1:012x}"),
        _verdict(OPENED + 20, supersedes=f"{2:012x}"),
    )
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_a_dispatch_from_before_the_effort_opened_is_not_owed_for_it(tmp_path):
    """An unpaired g1 row older than the effort belongs to another blueprint."""
    home = _first_blueprint(tmp_path)
    _journal(home, _classification(1), _g1_dispatch(10))
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_a_peers_unpaired_g1_dispatch_is_not_owed_to_this_session(tmp_path):
    """Only this session's loop drains its own owed G1, so a peer's row owes this one nothing."""
    home = _first_blueprint(tmp_path)
    _journal(home, _classification(), _g1_dispatch(OPENED + 10, session_id=OTHER))
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_another_gates_verdict_is_no_g1_vote(tmp_path):
    """A G2 vote on a layer says nothing about the blueprint."""
    home = _first_blueprint(tmp_path)
    _journal(home, _classification(), _verdict(OPENED + 10, gate="g2"))
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_a_state_object_is_read_like_a_json_string(tmp_path):
    """The record act's state arrives as a JSON string or as an object; both name the ticket."""
    _first_blueprint(tmp_path)
    _denied_naming_set_2(_run(_payload(state={"ticket_id": WORK}), tmp_path))


def test_a_bare_builder_type_is_read_like_a_prefixed_one(tmp_path):
    """resolve_agent reads the short name with or without the plugin prefix."""
    _first_blueprint(tmp_path)
    assert _denied(_run(_payload(agent_type="ivy-builder-agent"), tmp_path))


def test_a_builder_in_the_plugin_home_is_read_from_the_root(tmp_path):
    """The plugin home is protocol-testing/ itself, and the reason names its protocol."""
    home = _first_blueprint(tmp_path, protocol="plugin")
    assert home == tmp_path / "protocol-testing"
    reason = _reason(_run(_payload(protocol="plugin"), tmp_path))
    assert 'protocol="plugin"' in reason


def test_an_empty_journal_with_no_archive_is_no_vote(tmp_path):
    """A fresh home whose journal starts after the effort opened never rotated: nothing hides a vote."""
    home = _first_blueprint(tmp_path)
    _journal(home, ("progress", {"detail": "a later row"}, ME, OPENED + 20))
    _denied_naming_set_2(_run(_payload(), tmp_path))


def test_a_missing_journal_with_no_archive_is_no_vote(tmp_path):
    """No journal file at all reads as no rows."""
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "workflow-journal.yaml").unlink()
    _denied_naming_set_2(_run(_payload(), tmp_path))


# ---------------------------------------------------------------------------
# Passes: the effort's G1 has voted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("verdict", "vote"),
    [("sound", "3-of-3"), ("unsound", "2-of-3"), ("abstain", "2-of-3")],
)
def test_any_critics_vote_after_the_effort_opened_passes(verdict, vote, tmp_path):
    """A vote of any verdict is a vote; a held one is the loop's to hold, not this hook's."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10),
        _verdict(OPENED + 20, verdict=verdict, vote=vote),
    )
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")


def test_the_users_answer_to_a_held_g1_passes(tmp_path):
    """R5: the user's answer counts as the effort's vote."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10),
        _verdict(OPENED + 20, verdict="abstain", vote="2-of-3"),
        _verdict(OPENED + 30, vote="user"),
    )
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")


@pytest.mark.parametrize("session_id", [OTHER, None])
def test_a_vote_written_in_another_session_passes(session_id, tmp_path):
    """R3: G1 votes once per effort, so a resumed effort's earlier vote counts here."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10, session_id=OTHER),
        _verdict(OPENED + 20, session_id=session_id),
    )
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")


def test_the_efforts_own_vote_closed_again_still_passes(tmp_path):
    """The newer row is the effort's too, and the line names it."""
    home = _first_blueprint(tmp_path)
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10),
        _verdict(OPENED + 20, verdict="unsound", vote="2-of-3"),
        _verdict(OPENED + 30, supersedes=f"{2:012x}"),
    )
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")
    assert "sound by 3-of-3" in _line(_run(_payload(), tmp_path))


def test_a_repairs_claim_of_a_gap_ticket_after_the_vote_passes(tmp_path):
    """R3: a vote's GAP work ticket, opened by the gate tally writer in the effort, owes no G1."""
    home = _first_blueprint(tmp_path)
    _ticket(home, GAP, opened_by="gate_tally_writer")
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10),
        _verdict(OPENED + 20, verdict="unsound", vote="2-of-3"),
    )
    envelope = _run(_payload(state=json.dumps({"ticket_id": GAP})), tmp_path)
    _passes_saying(envelope, "G1 has voted")


def test_a_second_effort_needs_its_own_vote_and_the_first_keeps_its_own(tmp_path):
    """The opened_at key, both sides: effort 2 opened after effort 1's vote is held, effort 1 is not."""
    home = _first_blueprint(tmp_path)
    _effort(home, EFFORT_2, opened=OPENED + 40)
    _ticket(home, WORK_2, effort=EFFORT_2)
    _journal(
        home,
        _classification(),
        _g1_dispatch(OPENED + 10),
        _verdict(OPENED + 20),
    )
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")
    _denied_naming_set_2(
        _run(_payload(state=json.dumps({"ticket_id": WORK_2})), tmp_path)
    )


# ---------------------------------------------------------------------------
# Passes: the journal no longer reaches the effort's opening (P1)
# ---------------------------------------------------------------------------


def test_a_journal_rotated_past_the_effort_opening_passes(tmp_path):
    """An archive exists and the live journal starts after opened_at: a vote may be archived."""
    home = _first_blueprint(tmp_path)
    _archive(home)
    _journal(home, ("progress", {"detail": "kept half"}, ME, OPENED + 20))
    _passes_saying(_run(_payload(), tmp_path), "rotated past")


def test_an_archive_from_before_the_effort_does_not_pass_it(tmp_path):
    """A rotation older than the effort leaves the live journal reaching back past its opening."""
    home = _first_blueprint(tmp_path)
    _archive(home)
    _journal(home, _classification(1))
    _denied_naming_set_2(_run(_payload(), tmp_path))


# ---------------------------------------------------------------------------
# Passes: not the claim R5 holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "act", ["close", "release", "open_ticket", "amend_ticket", None]
)
def test_another_record_act_passes(act, tmp_path):
    """Only a claim is held."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(act=act), tmp_path), "not a record claim")


@pytest.mark.parametrize("action", ["set", "clear", "get", "append_journal"])
def test_another_action_passes(action, tmp_path):
    """Only the record action is read."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(action=action), tmp_path), "not a record claim")


def test_another_tool_passes(tmp_path):
    """Only ivy_workflow_state is read."""
    _first_blueprint(tmp_path)
    tool = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
    _passes_saying(
        _run(_payload(tool=tool), tmp_path), "not an ivy_workflow_state call"
    )


def test_plan_mode_passes(tmp_path):
    """Plan mode writes nothing, so it claims nothing."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(permission_mode="plan"), tmp_path), "plan mode")


def test_the_main_threads_claim_passes(tmp_path):
    """The relaunch's main thread claimed its question tickets at 10:53:22."""
    _first_blueprint(tmp_path)
    envelope = _run(_payload(agent_type=None, agent_id=None), tmp_path)
    _passes_saying(envelope, "not a builder's call")


@pytest.mark.parametrize(
    "agent",
    [
        "panther-ivy-plugin:ivy-refiner-agent",
        "panther-ivy-plugin:ivy-reviewer-agent",
        "panther-ivy-plugin:ivy-meta-agent",
        "general-purpose",
    ],
)
def test_another_agents_claim_passes(agent, tmp_path):
    """Only the builder writes an effort's layers."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(agent_type=agent), tmp_path), "not a builder's call")


@pytest.mark.parametrize(
    ("ticket_id", "kind"), [(QUESTION, "question"), (RESEARCH, "research")]
)
def test_a_claim_of_another_kind_passes(ticket_id, kind, tmp_path):
    """Only a work ticket is a layer's."""
    home = _first_blueprint(tmp_path)
    _ticket(home, ticket_id, kind)
    envelope = _run(_payload(state=json.dumps({"ticket_id": ticket_id})), tmp_path)
    _passes_saying(envelope, "not a work ticket")


def test_a_work_ticket_in_no_effort_passes(tmp_path):
    """A loose work ticket has no blueprint for G1 to judge."""
    home = _first_blueprint(tmp_path)
    _ticket(home, LOOSE, effort=None)
    envelope = _run(_payload(state=json.dumps({"ticket_id": LOOSE})), tmp_path)
    _passes_saying(envelope, "names no effort")


# ---------------------------------------------------------------------------
# Passes: an input the hook cannot read refuses nothing
# ---------------------------------------------------------------------------


def test_a_payload_that_names_no_session_passes(tmp_path):
    """run_hook_main leads such a run's line with its own WARN; the hook's noop follows it."""
    _first_blueprint(tmp_path)
    envelope = _run(_payload(session_id=None), tmp_path)
    assert not _denied(envelope)
    line = _line(envelope)
    assert line.startswith("WARN: [ivy-hook] outcome record not written"), line
    assert line.endswith(
        "| [ivy-noop] builder claim check: the hook input names no session"
    ), line


def test_a_call_that_names_no_protocol_passes(tmp_path):
    """The engine refuses such a write anyway."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(protocol=None), tmp_path), "names no protocol")


def test_a_protocol_with_no_home_passes(tmp_path):
    """A name that matches no directory under protocol-testing/ names no home."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(protocol="nosuch"), tmp_path), "names no home")


@pytest.mark.parametrize(
    "state",
    ["not json", json.dumps({"note": "x"}), json.dumps({"ticket_id": "bogus"}), 7],
)
def test_a_state_that_names_no_ticket_passes(state, tmp_path):
    """No readable ticket id, no ticket to judge."""
    _first_blueprint(tmp_path)
    _passes_saying(_run(_payload(state=state), tmp_path), "names no ticket")


def test_a_missing_ticket_file_passes(tmp_path):
    """The engine refuses a claim of a ticket it cannot find."""
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "tickets" / f"{WORK}.yaml").unlink()
    _passes_saying(_run(_payload(), tmp_path), "no ticket file")


def test_a_ticket_that_is_not_utf_8_passes(tmp_path):
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "tickets" / f"{WORK}.yaml").write_bytes(b"text: caf\xe9\n")
    _passes_saying(_run(_payload(), tmp_path), "(missing or unreadable)")


def test_a_missing_effort_file_passes(tmp_path):
    """No effort record, no opening time to read votes from."""
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "efforts" / f"{EFFORT}.yaml").unlink()
    _passes_saying(_run(_payload(), tmp_path), "no readable opened_at")


@pytest.mark.parametrize(
    "text",
    [
        b"{not: [yaml",
        b"goal: caf\xe9\n",
        b"opened_at: 2026-99-99\n",
        b"opened_at: !!timestamp x\n",
    ],
    ids=["yaml", "utf-8", "date", "tag"],
)
def test_an_unreadable_effort_file_passes(tmp_path, text):
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "efforts" / f"{EFFORT}.yaml").write_bytes(text)
    _passes_saying(_run(_payload(), tmp_path), "no readable opened_at")


def test_an_effort_with_no_opening_time_passes(tmp_path):
    """An effort file that carries no opened_at is unreadable for this check."""
    home = _first_blueprint(tmp_path)
    _effort(home, opened=None)
    _passes_saying(_run(_payload(), tmp_path), "no readable opened_at")


@pytest.mark.parametrize("text", [b"{not: [yaml", b"- caf\xe9\n"], ids=["yaml", "utf-8"])
def test_an_unreadable_journal_passes(tmp_path, text):
    """A corrupt journal is not an empty one: the hook cannot tell whether G1 voted."""
    home = _first_blueprint(tmp_path)
    (home / ".panther-ivy" / "workflow-journal.yaml").write_bytes(text)
    _passes_saying(_run(_payload(), tmp_path), "journal unreadable")


@pytest.mark.parametrize(
    "damaged",
    ["bare text", None, ["a", "list"], {"type": "gate_verdict", "payload": "text"}],
    ids=repr,
)
def test_a_row_that_cannot_be_read_hides_no_vote_and_is_none(tmp_path, damaged):
    """The hook answers as it does without the row: a deny before the vote, a pass after it."""
    journal = _first_blueprint(tmp_path) / ".panther-ivy" / "workflow-journal.yaml"

    def put_beside(rows: list) -> None:
        journal.write_text(yaml.safe_dump([damaged, *rows, damaged]), encoding="utf-8")

    put_beside(yaml.safe_load(journal.read_text(encoding="utf-8")))
    _denied_naming_set_2(_run(_payload(), tmp_path))
    _journal(journal.parents[1], _classification(), _verdict(OPENED + 10))
    put_beside(yaml.safe_load(journal.read_text(encoding="utf-8")))
    _passes_saying(_run(_payload(), tmp_path), "G1 has voted")
