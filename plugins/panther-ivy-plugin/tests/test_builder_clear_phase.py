"""The builder's clear check: ``hooks/scripts/pretooluse/builder-clear-phase.py``.

Workflow Navigation Landing 42, from 40's R5 and the user's plan-time rulings P1 and P2. On
15's third round every build turn's state row read ``build/builder · phase 0`` beside the
builder's terminal line: no builder had called ``set``, so each cleared at the phase the loop
established. The hook denies a **builder's** ``clear`` with ``outcome="completed"`` while the
build flag it ends reads below ``"3"``, when that builder dispatch closed a **work** ticket
**done**; the reason names the ``set`` to make first. Everything else passes, and says why on an
``[ivy-noop]`` line: an ``abandoned`` or unspecified clear, a flag at ``"3"`` or above, a
dispatch that closed no work ticket done (a stopped dispatch, the targeted-fix entry), every
other agent, the main thread, plan mode, and any input the hook cannot read.

Workflow Navigation Landing 50 (47's R5, the user's plan-time ruling P-d) adds a second arm: the
dispatch claimed a **work** ticket (however that claim ended) **and** wrote a file that a G2 or G3
gate now owes, its ``gate_dispatched`` row, both stamped with this session after the dispatch's
start. That is the dispatch an owed gate stopped in Phase 3; its reason names the ``set`` and the
``Phase 3 INCOMPLETE`` line. A claim with no gate row (a stop to ask the user) and a gate row with
no claim (the targeted-fix entry) still pass.

The fixtures follow the shapes of the relaunch's minip home
(``wnl15-r3-first-run-b-20261106-114428``): a ``progress{kind: agent_dispatch_start}`` row per
dispatch, a ``ticket_closed`` row per close (whose payload carries no ``kind``), and the ticket
file that does. Every case runs the hook as a subprocess with ``IVY_WORKSPACE_ROOT`` pinned at a
``tmp_path`` holding its own ``protocol-testing/`` tree.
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
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "pretooluse" / "builder-clear-phase.py"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
BUILDER = "panther-ivy-plugin:ivy-builder-agent"

ME = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
WORK = "t-5f0b096b24c7"
WORK_2 = "t-b9e8a27976d2"
QUESTION = "t-823c90273405"
RESEARCH = "t-d229a3fde6f6"
SET_CALL = (
    'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="minip")'
)


# ---------------------------------------------------------------------------
# Fixtures: a home, its flag, its tickets and its journal
# ---------------------------------------------------------------------------


def _home(tmp_path: Path, protocol: str = "minip") -> Path:
    root = tmp_path / "protocol-testing"
    root.mkdir(parents=True, exist_ok=True)
    home = root if protocol == "plugin" else root / protocol
    (home / ".panther-ivy" / "tickets").mkdir(parents=True, exist_ok=True)
    return home


def _flag(
    home: Path,
    *,
    workflow: str = "build",
    phase: object = "0",
    session_id: str | None = ME,
) -> None:
    flag: dict = {
        "workflow": workflow,
        "phase": phase,
        "started": "2026-11-06T10:47:40+00:00",
        "last_activity": "2026-11-06T10:47:40+00:00",
    }
    if session_id is not None:
        flag["session_id"] = session_id
    (home / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(flag), encoding="utf-8"
    )


def _ticket(home: Path, ticket_id: str, kind: str) -> None:
    ticket = {
        "id": ticket_id,
        "kind": kind,
        "text": f"a {kind} ticket",
        "opened_at": "2026-11-06T10:50:00+00:00",
        "opened_by": "session",
        "blockers": [],
        "notes": [],
        "history": [],
    }
    (home / ".panther-ivy" / "tickets" / f"{ticket_id}.yaml").write_text(
        yaml.safe_dump(ticket), encoding="utf-8"
    )


def _row(kind: str, payload: dict, session_id: str | None, n: int) -> dict:
    return {
        "event_id": f"{n:012x}",
        "payload": payload,
        "phase": "0",
        "session_id": session_id,
        "ts": f"2026-11-06T10:{10 + n:02d}:00+00:00",
        "type": kind,
        "workflow": "build",
    }


def _dispatch(agent: str = "ivy-builder-agent", session_id: str | None = ME) -> tuple:
    return (
        "progress",
        {
            "agent": agent,
            "kind": "agent_dispatch_start",
            "phase": "0",
            "workflow": "build",
        },
        session_id,
    )


def _close(ticket_id: str, word: str = "done", session_id: str | None = ME) -> tuple:
    return (
        "ticket_closed",
        {
            "by": "holder",
            "cites": [],
            "home": "minip",
            "ticket_id": ticket_id,
            "word": word,
        },
        session_id,
    )


#: The file a G2 or G3 row names, as the gate hook writes it (the edit's own absolute path).
TEST_FILE = "/work/protocol-testing/minip/minip_tests/ping_server_test.ivy"
LAYER_FILE = "/work/protocol-testing/minip/minip_stack/ping_packet.ivy"


def _claim(ticket_id: str, session_id: str | None = ME) -> tuple:
    return ("ticket_claimed", {"home": "minip", "ticket_id": ticket_id}, session_id)


def _release(ticket_id: str, session_id: str | None = ME) -> tuple:
    return (
        "ticket_released",
        {
            "by": "holder",
            "holder_session_id": ME,
            "home": "minip",
            "ticket_id": ticket_id,
        },
        session_id,
    )


def _gate(
    gate: str = "g3", artifact: str = TEST_FILE, session_id: str | None = ME
) -> tuple:
    return (
        "gate_dispatched",
        {"artifact": artifact, "gate": gate, "trigger": f"run-gate.py --id {gate}"},
        session_id,
    )


def _journal(home: Path, *rows: tuple) -> None:
    entries = [
        _row(kind, payload, sid, n) for n, (kind, payload, sid) in enumerate(rows)
    ]
    (home / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump(entries), encoding="utf-8"
    )


def _builder_wrote_layers(
    tmp_path: Path, *, phase: object = "0", protocol: str = "minip"
) -> Path:
    """The relaunch's builder 2: dispatched, closed two work tickets done, flag still at phase."""
    home = _home(tmp_path, protocol)
    _flag(home, phase=phase)
    _ticket(home, WORK, "work")
    _ticket(home, WORK_2, "work")
    _journal(home, _dispatch(), _close(WORK), _close(WORK_2))
    return home


def _payload(
    *,
    action: str = "clear",
    outcome: str | None = "completed",
    protocol: str | None = "minip",
    session_id: str | None = ME,
    agent_type: str | None = BUILDER,
    agent_id: str | None = "a4444444444444444",
    permission_mode: str | None = None,
    tool: str = TOOL,
) -> dict:
    tool_input: dict = {"action": action}
    if outcome is not None:
        tool_input["outcome"] = outcome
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


# ---------------------------------------------------------------------------
# Denied: a builder that wrote its layers clears below "3"
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phase", ["0", "1", "2"])
def test_a_builders_completed_clear_below_3_after_a_done_work_close_is_denied(
    phase, tmp_path
):
    _builder_wrote_layers(tmp_path, phase=phase)
    envelope = _run(_payload(), tmp_path)
    assert _denied(envelope)
    assert _line(envelope).startswith("[ivy-phase] denied"), _line(envelope)
    assert f"phase {phase}" in _line(envelope)


def test_the_denial_names_the_set_to_make_first_with_the_calls_protocol(tmp_path):
    _builder_wrote_layers(tmp_path)
    reason = _reason(_run(_payload(), tmp_path))
    assert SET_CALL in reason
    assert 'outcome="completed"' in reason
    assert "2 work ticket(s)" in reason


def test_a_bare_builder_type_is_read_like_a_prefixed_one(tmp_path):
    _builder_wrote_layers(tmp_path)
    assert _denied(_run(_payload(agent_type="ivy-builder-agent"), tmp_path))


def test_an_integer_phase_in_the_flag_is_compared_as_a_number(tmp_path):
    _builder_wrote_layers(tmp_path, phase=2)
    assert _denied(_run(_payload(), tmp_path))


def test_a_repair_that_closes_a_gap_work_ticket_done_is_held(tmp_path):
    # A gate's UNSOUND vote opens a work ticket per cited finding; the repair that fixes it
    # closes it done, and that dispatch edited and compiled a layer (R6).
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _close(WORK))
    assert _denied(_run(_payload(), tmp_path))


def test_a_builder_in_the_plugin_home_is_read_from_the_root(tmp_path):
    home = _builder_wrote_layers(tmp_path, protocol="plugin")
    assert home == tmp_path / "protocol-testing"
    reason = _reason(_run(_payload(protocol="plugin"), tmp_path))
    assert 'protocol="plugin"' in reason


# ---------------------------------------------------------------------------
# Passes: the phase already reads what the builder finished
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phase", ["3", "5", "6", "10"])
def test_a_flag_at_3_or_above_passes(phase, tmp_path):
    # "10" is past the 0-7 range on purpose: it is ordered as a number, never as a string.
    _builder_wrote_layers(tmp_path, phase=phase)
    _passes_saying(_run(_payload(), tmp_path), "is 3 or above")


# ---------------------------------------------------------------------------
# Passes: the clear is not the one R5 holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["abandoned", "unspecified"])
def test_a_clear_that_is_not_completed_passes(outcome, tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(
        _run(_payload(outcome=outcome), tmp_path), "outcome is not completed"
    )


def test_a_clear_with_no_outcome_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(outcome=None), tmp_path), "outcome is not completed")


@pytest.mark.parametrize("action", ["set", "get", "record", "append_journal"])
def test_another_action_passes(action, tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(action=action), tmp_path), "not a clear")


def test_another_tool_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    tool = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
    _passes_saying(
        _run(_payload(tool=tool), tmp_path), "not an ivy_workflow_state call"
    )


def test_plan_mode_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(permission_mode="plan"), tmp_path), "plan mode")


# ---------------------------------------------------------------------------
# Passes: not a builder's call
# ---------------------------------------------------------------------------


def test_the_main_threads_clear_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    envelope = _run(_payload(agent_type=None, agent_id=None), tmp_path)
    _passes_saying(envelope, "not a builder's call")


@pytest.mark.parametrize(
    "agent",
    [
        "panther-ivy-plugin:ivy-refiner-agent",
        "panther-ivy-plugin:ivy-reviewer-agent",
        "panther-ivy-plugin:ivy-experimenter-agent",
        "panther-ivy-plugin:ivy-triage-agent",
        "panther-ivy-plugin:ivy-meta-agent",
        "general-purpose",
    ],
)
def test_another_agents_clear_passes(agent, tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(agent_type=agent), tmp_path), "not a builder's call")


# ---------------------------------------------------------------------------
# Passes: this dispatch closed no work ticket done
# ---------------------------------------------------------------------------


def test_a_dispatch_that_closed_nothing_passes(tmp_path):
    # A stopped dispatch (`ask the user:`), the targeted-fix entry, or a repair of a file whose
    # ticket closed earlier: the hook does not hold it (R5, R6, R9).
    home = _home(tmp_path)
    _flag(home, phase="0")
    _journal(home, _dispatch())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_closes_before_the_latest_builder_dispatch_are_not_this_dispatchs(tmp_path):
    # The relaunch's builders 3 and 4: builder 3 closed work tickets, builder 4 (the repair)
    # closed nothing; only builder 4's own closes count for its clear.
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _close(WORK), _dispatch())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_the_main_threads_question_closes_before_the_dispatch_do_not_count(tmp_path):
    # The relaunch's 10:53 question closes, before builder 2's dispatch at 10:54:02.
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, QUESTION, "question")
    _ticket(home, WORK, "work")
    _journal(home, _close(WORK), _close(QUESTION), _dispatch())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize("word", ["abandoned", "out_of_scope"])
def test_a_work_close_that_is_not_done_does_not_arm_the_deny(word, tmp_path):
    # P2: only a done close cites a compile.
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _close(WORK, word=word))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize(
    ("ticket_id", "kind"), [(QUESTION, "question"), (RESEARCH, "research")]
)
def test_a_done_close_of_another_kind_does_not_arm_the_deny(ticket_id, kind, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, ticket_id, kind)
    _journal(home, _dispatch(), _close(ticket_id))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize("session_id", [OTHER, None])
def test_a_close_not_stamped_with_this_session_does_not_count(session_id, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _close(WORK, session_id=session_id))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_a_close_whose_ticket_file_is_missing_does_not_count(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _journal(home, _dispatch(), _close(WORK))
    envelope = _run(_payload(), tmp_path)
    _passes_saying(envelope, "closed no work ticket done")
    assert (
        f"1 ticket file(s) missing or unreadable, read as no work ticket: {WORK}.yaml"
        in _line(envelope)
    )


# ---------------------------------------------------------------------------
# Denied: an owed gate stopped this dispatch after it claimed a work ticket and wrote a file
# (Workflow Navigation Landing 50: 47's R5 and the user's plan-time ruling P-d)
# ---------------------------------------------------------------------------


def _gate_stopped(home: Path, *after: tuple, gate: str = "g3") -> None:
    """Round four's 13:35:07 builder: claimed its work ticket, wrote the test, G3 owed."""
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _gate(gate), *after)


@pytest.mark.parametrize(
    "ending",
    [
        pytest.param((), id="claim-still-held"),
        pytest.param((_release(WORK),), id="claim-released"),
        pytest.param((_close(WORK, word="abandoned"),), id="claim-closed-abandoned"),
    ],
)
def test_a_claim_beside_a_g3_row_is_denied_however_the_claim_ended(ending, tmp_path):
    _gate_stopped(_home(tmp_path), *ending)
    envelope = _run(_payload(), tmp_path)
    assert _denied(envelope), _line(envelope)
    assert _line(envelope).startswith("[ivy-phase] denied"), _line(envelope)
    assert "phase 0" in _line(envelope)


def test_a_claim_beside_a_g2_row_is_denied(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _gate("g2", LAYER_FILE))
    assert _denied(_run(_payload(), tmp_path))


def test_the_gate_stopped_denial_names_the_set_the_gate_and_the_incomplete_line(tmp_path):
    _gate_stopped(_home(tmp_path), _release(WORK))
    reason = _reason(_run(_payload(), tmp_path))
    assert SET_CALL in reason
    assert 'outcome="completed"' in reason
    assert "G3" in reason
    assert "ping_server_test.ivy" in reason
    assert "[ivy-build] Phase 3 INCOMPLETE (G3 owed on ping_server_test.ivy)." in reason


def test_a_change_that_wrote_several_files_has_them_all_named(tmp_path):
    """Each file once, after its own gate, in the user's line and in the line to end on."""
    home = _home(tmp_path)
    _gate_stopped(
        home, _gate("g2", LAYER_FILE), _gate("g2", "/work/ping_shim.ivy"), _gate("g2", LAYER_FILE)
    )
    envelope = _run(_payload(), tmp_path)
    owed = "(G3 owed on ping_server_test.ivy; G2 owed on ping_packet.ivy, ping_shim.ivy)"
    assert f"`[ivy-build] Phase 3 INCOMPLETE {owed}.`" in _reason(envelope)
    assert _line(envelope).endswith(f"after an owed gate stopped it {owed}")


def test_a_claim_with_no_gate_row_passes(tmp_path):
    # P-d: a dispatch that claimed, found it must ask the user, and wrote nothing records only
    # the phases it finished.
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _release(WORK))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_a_gate_row_with_no_claim_passes(tmp_path):
    # The targeted-fix entry and a repair of a file whose ticket closed earlier write a file
    # (a gate row) and claim nothing (42's P2 stands).
    home = _home(tmp_path)
    _flag(home, phase="0")
    _journal(home, _dispatch(), _gate("g2", LAYER_FILE))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize(
    ("ticket_id", "kind"), [(QUESTION, "question"), (RESEARCH, "research")]
)
def test_a_claim_of_another_kind_beside_a_gate_row_passes(ticket_id, kind, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, ticket_id, kind)
    _journal(home, _dispatch(), _claim(ticket_id), _gate())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize("gate", ["g4", "g5", "g0b"])
def test_a_claim_beside_a_gate_row_that_is_not_g2_or_g3_passes(gate, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _gate(gate))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize("session_id", [OTHER, None])
def test_a_gate_row_not_stamped_with_this_session_does_not_count(session_id, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _gate(session_id=session_id))
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


@pytest.mark.parametrize("session_id", [OTHER, None])
def test_a_claim_not_stamped_with_this_session_does_not_count(session_id, tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK, session_id=session_id), _gate())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_a_claim_and_gate_row_before_the_latest_builder_dispatch_are_not_this_dispatchs(
    tmp_path,
):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _gate(), _dispatch())
    _passes_saying(_run(_payload(), tmp_path), "closed no work ticket done")


def test_a_gate_stopped_dispatch_whose_flag_reads_3_passes(tmp_path):
    home = _home(tmp_path)
    _gate_stopped(home, _release(WORK))
    _flag(home, phase="3")
    _passes_saying(_run(_payload(), tmp_path), "is 3 or above")


# ---------------------------------------------------------------------------
# Passes: an input the hook cannot read refuses nothing
# ---------------------------------------------------------------------------


def test_a_payload_that_names_no_session_passes(tmp_path):
    # run_hook_main leads such a run's line with its own WARN (no outcome record is written for
    # a run whose input names no session); the hook's noop follows it.
    _builder_wrote_layers(tmp_path)
    envelope = _run(_payload(session_id=None), tmp_path)
    assert not _denied(envelope)
    line = _line(envelope)
    assert line.startswith("WARN: [ivy-hook] outcome record not written"), line
    assert line.endswith(
        "| [ivy-noop] builder clear check: the hook input names no session"
    ), line


def test_a_call_that_names_no_protocol_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(protocol=None), tmp_path), "names no protocol")


def test_a_protocol_with_no_home_passes(tmp_path):
    _builder_wrote_layers(tmp_path)
    _passes_saying(_run(_payload(protocol="nosuch"), tmp_path), "names no home")


def test_no_flag_passes(tmp_path):
    home = _builder_wrote_layers(tmp_path)
    (home / ".panther-ivy" / "active-workflow").unlink()
    _passes_saying(_run(_payload(), tmp_path), "no active workflow")


@pytest.mark.parametrize("workflow", ["refine", "review"])
def test_a_flag_that_is_not_build_passes(workflow, tmp_path):
    home = _builder_wrote_layers(tmp_path)
    _flag(home, workflow=workflow, phase="0")
    _passes_saying(_run(_payload(), tmp_path), "is not build")


@pytest.mark.parametrize("session_id", [OTHER, None])
def test_a_flag_that_is_not_this_sessions_passes(session_id, tmp_path):
    home = _builder_wrote_layers(tmp_path)
    _flag(home, phase="0", session_id=session_id)
    _passes_saying(_run(_payload(), tmp_path), "not this session's")


@pytest.mark.parametrize("phase", ["", "two", None])
def test_a_phase_that_is_not_a_number_passes(phase, tmp_path):
    _builder_wrote_layers(tmp_path, phase=phase)
    _passes_saying(_run(_payload(), tmp_path), "is not a number")


def test_no_builder_dispatch_row_of_this_session_passes(tmp_path):
    # A journal rotated past the dispatch row, or a dispatch journalled under another session.
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(session_id=OTHER), _close(WORK))
    _passes_saying(_run(_payload(), tmp_path), "no builder dispatch row")


def test_a_refiner_dispatch_row_is_not_the_builders(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(agent="ivy-refiner-agent"), _close(WORK))
    _passes_saying(_run(_payload(), tmp_path), "no builder dispatch row")


@pytest.mark.parametrize("text", [b"text: [unclosed", b"text: caf\xe9\n"], ids=["yaml", "utf-8"])
def test_an_unreadable_ticket_is_not_a_work_ticket(tmp_path, text):
    home = _builder_wrote_layers(tmp_path)
    for ticket_id in (WORK, WORK_2):
        (home / ".panther-ivy" / "tickets" / f"{ticket_id}.yaml").write_bytes(text)
    envelope = _run(_payload(), tmp_path)
    _passes_saying(envelope, "closed no work ticket done")
    assert (
        "2 ticket file(s) missing or unreadable, read as no work ticket: "
        f"{WORK}.yaml, {WORK_2}.yaml"
    ) in _line(envelope)


def test_a_denial_names_the_ticket_it_could_not_read_once(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, WORK, "work")
    _journal(home, _dispatch(), _claim(WORK), _close(WORK), _claim(WORK_2), _close(WORK_2))
    envelope = _run(_payload(), tmp_path)
    assert _denied(envelope)
    assert WORK_2 not in _reason(envelope)
    assert f"read as no work ticket: {WORK_2}.yaml" in _line(envelope)
    assert _line(envelope).count(WORK_2) == 1


def test_a_missing_ticket_that_was_only_claimed_is_named(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _journal(home, _dispatch(), _claim(WORK))
    envelope = _run(_payload(), tmp_path)
    _passes_saying(envelope, "closed no work ticket done")
    assert (
        f"1 ticket file(s) missing or unreadable, read as no work ticket: {WORK}.yaml"
        in _line(envelope)
    )


def test_a_ticket_of_another_kind_is_not_named_as_unread(tmp_path):
    home = _home(tmp_path)
    _flag(home, phase="0")
    _ticket(home, QUESTION, "question")
    _journal(home, _dispatch(), _close(QUESTION))
    assert "ticket file(s)" not in _line(_run(_payload(), tmp_path))


@pytest.mark.parametrize("text", [b"{not: [yaml", b"- caf\xe9\n"], ids=["yaml", "utf-8"])
def test_an_unreadable_journal_passes(tmp_path, text):
    home = _builder_wrote_layers(tmp_path)
    (home / ".panther-ivy" / "workflow-journal.yaml").write_bytes(text)
    envelope = _run(_payload(), tmp_path)
    assert not _denied(envelope)
    assert "no builder dispatch row" in _line(envelope)


@pytest.mark.parametrize(
    "damaged",
    ["bare text", None, ["a", "list"], {"type": "progress", "payload": "text"}],
    ids=repr,
)
def test_a_row_that_cannot_be_read_hides_no_close(tmp_path, damaged):
    """The hook denies as it does without the row, before the dispatch or among its closes."""
    home = _builder_wrote_layers(tmp_path)
    whole = _run(_payload(), tmp_path)
    assert _denied(whole), _line(whole)
    journal = home / ".panther-ivy" / "workflow-journal.yaml"
    dispatch, *closes = yaml.safe_load(journal.read_text(encoding="utf-8"))
    rows = [damaged, dispatch, damaged, *closes, damaged]
    journal.write_text(yaml.safe_dump(rows), encoding="utf-8")
    assert _reason(_run(_payload(), tmp_path)) == _reason(whole)
