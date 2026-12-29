"""``record/phase-gates.py``: G1, G7 and G8 are recorded where they are triggered.

Hook-review ticket 33, landing ticket 15's rulings 1 and 2. G1's trigger, then
a ``set`` to the label ``blueprint-done``, was reached 16 times in the live
journals, and the orchestrator's instructed append of its ``gate_dispatched``
never executed once, so the gate never drained. A PostToolUse hook fires every
time; this is that hook. What is pinned here:

* an accepted ``set`` that ends the builder's blueprint phase (workflow
  ``build``, phase ``"2"``) writes exactly one g1 record, filed in the home the
  call named, with the build state as its artifact and the session on the
  envelope (the drain refuses a record that carries no owner);
* the write is idempotent per session and has no time window: while this
  session's g1 is unpaired, a repeat writes nothing and says why; a later g1
  verdict re-arms it; a peer's unpaired g1 does not block ours;
* a refused ``set``, another phase, the same numeral under another workflow and
  another action write nothing;
* triage's write of its diagnosis owes G7 and its write of its repair owes G8,
  each once, and a new one after the drain's window has passed;
* a call that failed owes G7 alone, and one the user interrupted owes nothing;
* the skills write the pairs the hook keys on;
* every exit path emits a line.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script
from tests._reply import reply_blocks

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "phase-gates.py"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
SID = "9f2c41d0-3b7e-4c55-8a61-0d2e6b1f7a33"
TRIGGER = "record/phase-gates.py"


def _protocol_dir(tmp_path: Path) -> Path:
    """The seeded bgp home. ``protocol-testing/`` must exist for any home to resolve."""
    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True, exist_ok=True)
    return protocol_dir


def _seed_build_state(protocol_dir: Path, methodology: str | None = "nct") -> Path:
    state: dict = {
        "protocol": "bgp",
        "layers": {"bgp_types": {"file": "bgp_stack/bgp_types.ivy", "status": "planned"}},
    }
    if methodology:
        state["methodology"] = methodology
    path = protocol_dir / ".panther-ivy" / "build-state.yaml"
    path.write_text(yaml.safe_dump(state))
    return path


def _journal(protocol_dir: Path) -> Path:
    return protocol_dir / ".panther-ivy" / "workflow-journal.yaml"


def _rows(protocol_dir: Path) -> list[dict]:
    path = _journal(protocol_dir)
    if not path.exists():
        return []
    return yaml.safe_load(path.read_text()) or []


def _g1_records(protocol_dir: Path) -> list[dict]:
    return [r for r in _gate_records(protocol_dir) if r["payload"]["gate"] == "g1"]


def _gate_records(protocol_dir: Path) -> list[dict]:
    return [r for r in _rows(protocol_dir) if r.get("type") == "gate_dispatched"]


def _append_rows(protocol_dir: Path, rows: list[dict]) -> None:
    path = _journal(protocol_dir)
    existing = yaml.safe_load(path.read_text()) if path.exists() else []
    path.write_text(yaml.safe_dump((existing or []) + rows))


def _set_payload(
    *,
    action: str = "set",
    workflow: str = "build",
    phase: str = "2",
    protocol: str | None = "bgp",
    session_id: str = SID,
    response: dict | None = None,
    protocol_dir: Path | None = None,
) -> dict:
    tool_input: dict = {"action": action, "workflow": workflow, "phase": phase}
    if protocol is not None:
        tool_input["protocol"] = protocol
    if response is None:
        # The engine's `_handle_set` success shape (ivy_lsp/mcp/tools/workflow_state.py).
        response = {
            "success": True,
            "protocol_dir": str(protocol_dir) if protocol_dir else "",
            "started": datetime.now(timezone.utc).isoformat(),
            "phase_transition": None,
            "journal_event_ids": [],
        }
    return {
        "session_id": session_id,
        "hook_event_name": "PostToolUse",
        "tool_name": TOOL,
        "tool_input": tool_input,
        # What Claude Code delivers: the reply's text blocks, opening with the
        # reply header the engine writes for the result.
        "tool_response": reply_blocks(response),
    }


def _run(tmp_path: Path, payload: dict, *argv: str) -> dict:
    env = {"IVY_WORKSPACE_ROOT": str(tmp_path), "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    return run_hook_script(
        SCRIPT, payload, argv=argv, env=env, cwd=tmp_path, timeout=30
    )


# --- the write ---------------------------------------------------------------


def test_an_accepted_blueprint_done_set_writes_one_g1_record(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    build_state = _seed_build_state(protocol_dir)

    out = _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    (record,) = _g1_records(protocol_dir)
    assert record["payload"] == {
        "gate": "g1",
        "trigger": TRIGGER,
        "artifact": str(build_state),
        "methodology": "nct",
    }
    # The owner rides the envelope: `owed_gates` refuses a record with none.
    assert record["session_id"] == SID
    assert record["workflow"] == "build"
    assert record["phase"] == "2"
    message = out["systemMessage"]
    assert message.startswith("[G1 exploration gate]"), message
    assert "owed after the builder's blueprint phase on protocol=bgp" in message
    assert f"appended to journal at {_journal(protocol_dir)}" in message


def test_methodology_is_omitted_when_the_build_state_has_none(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir, methodology=None)

    _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    (record,) = _g1_records(protocol_dir)
    assert "methodology" not in record["payload"]


def test_the_artifact_is_the_build_state_path_even_before_it_exists(tmp_path):
    """The path is the ruled artifact; the line says the file is not there yet."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    (record,) = _g1_records(protocol_dir)
    assert record["payload"]["artifact"] == str(
        protocol_dir / ".panther-ivy" / "build-state.yaml"
    )
    assert "methodology" not in record["payload"]
    assert "does not exist yet" in out["systemMessage"]


# --- idempotency: one unpaired g1 per session, no window ----------------------


def test_a_repeat_writes_nothing_while_this_sessions_g1_is_unpaired(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)

    _run(tmp_path, _set_payload(protocol_dir=protocol_dir))
    out = _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    assert len(_g1_records(protocol_dir)) == 1
    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "already owed" in message


def test_an_old_unpaired_g1_still_blocks_a_repeat(tmp_path):
    """No time window: the 2 h freshness rule is the drain's, not the writer's."""
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)
    three_days_ago = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    _append_rows(
        protocol_dir,
        [
            {
                "ts": three_days_ago,
                "type": "gate_dispatched",
                "workflow": "build",
                "phase": "2",
                "payload": {"gate": "g1", "trigger": TRIGGER, "artifact": None},
                "event_id": "aaaaaaaaaaaa",
                "session_id": SID,
            }
        ],
    )

    out = _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    assert len(_g1_records(protocol_dir)) == 1
    assert out["systemMessage"].startswith("[ivy-noop]")


def test_a_later_g1_verdict_re_arms_the_writer(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)
    _run(tmp_path, _set_payload(protocol_dir=protocol_dir))
    _append_rows(
        protocol_dir,
        [
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "type": "gate_verdict",
                "workflow": "build",
                "phase": "2",
                "payload": {"gate": "g1", "verdict": "sound", "vote": "3-of-3"},
                "event_id": "bbbbbbbbbbbb",
                "session_id": SID,
            }
        ],
    )

    _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    assert len(_g1_records(protocol_dir)) == 2


def test_a_peers_unpaired_g1_does_not_block_ours(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)
    _append_rows(
        protocol_dir,
        [
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "type": "gate_dispatched",
                "workflow": "build",
                "phase": "2",
                "payload": {"gate": "g1", "trigger": TRIGGER, "artifact": None},
                "event_id": "cccccccccccc",
                "session_id": "peer-session",
            }
        ],
    )

    _run(tmp_path, _set_payload(protocol_dir=protocol_dir))

    owners = [r["session_id"] for r in _g1_records(protocol_dir)]
    assert owners == ["peer-session", SID]


# --- nothing to record ----------------------------------------------------------


def test_a_refused_set_writes_nothing(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)

    out = _run(
        tmp_path,
        _set_payload(
            response={"success": False, "message": "action='set' requires 'workflow' parameter."}
        ),
    )

    assert _g1_records(protocol_dir) == []
    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "refused" in message


def test_an_unreadable_response_writes_nothing(tmp_path):
    """Fail closed: a response with no reply header proves no accepted set."""
    protocol_dir = _protocol_dir(tmp_path)
    payload = _set_payload(protocol_dir=protocol_dir)
    payload["tool_response"] = '{"success": true, "journal_event_ids": []}'

    out = _run(tmp_path, payload)

    assert _g1_records(protocol_dir) == []
    assert out["systemMessage"].startswith("[ivy-noop]")


@pytest.mark.parametrize("phase", ["0", "1", "3", "blueprint-done"])
def test_another_phase_writes_nothing(tmp_path, phase):
    """Only "2" ends the blueprint phase; the label that once did is retired."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(phase=phase, protocol_dir=protocol_dir))

    assert _g1_records(protocol_dir) == []
    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert phase in message


@pytest.mark.parametrize("workflow", ["refine", "review", "experiment", "meta"])
def test_the_blueprint_numeral_under_another_workflow_writes_nothing(tmp_path, workflow):
    """Every specialist writes "2" at some point; only the builder's ends a blueprint."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(workflow=workflow, protocol_dir=protocol_dir))

    assert _g1_records(protocol_dir) == []
    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert workflow in message


def _load_hook_module():
    """Import the hook by path: its file name is not an identifier."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("phase_gates", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_table_holds_the_three_gates_a_phase_write_owes():
    table = _load_hook_module().PHASE_GATES
    assert {pair: owes.gate for pair, owes in table.items()} == {
        ("build", "2"): "g1",
        ("triage", "2"): "g7",
        ("triage", "3"): "g8",
    }


def test_the_builder_writes_the_pair_the_hook_keys_on():
    """The writer and the trigger are one fact kept in two files.

    The builder's skill ends its blueprint phase with a documented ``set``, and
    the hook owes G1 on that call and no other. If either side changes alone,
    the gate never fires and nothing says so.
    """
    builder = (PLUGIN_ROOT / "skills" / "scaffold-ops" / "SKILL.md").read_text()
    step = builder.split("#### Step 5: Update state")[1].split("\n#### ")[0]
    assert 'workflow="build", phase="2"' in step, step[:300]


@pytest.mark.parametrize(
    "phase, start, end",
    [("2", "### Phase 2 ", "### Phase 3 "), ("3", "### Phase 3 ", "## Process Flow")],
)
def test_triage_writes_each_pair_once_in_the_phase_it_ends(phase, start, end):
    triage = (PLUGIN_ROOT / "skills" / "triage-ops" / "SKILL.md").read_text()
    section = triage.split(start, 1)[1].split(end, 1)[0]
    assert section.count(f'workflow="triage", phase="{phase}"') == 1


# --- triage's two gates -------------------------------------------------------

_TRIAGE = [("2", "g7", "[G7 diagnosis gate]"), ("3", "g8", "[G8 repair gate]")]


@pytest.mark.parametrize("phase, gate, marker", _TRIAGE)
def test_triages_phase_write_owes_its_gate_once(tmp_path, phase, gate, marker):
    """The write names no component, so the record names none; triage's reply does."""
    protocol_dir = _protocol_dir(tmp_path)
    payload = _set_payload(workflow="triage", phase=phase, protocol_dir=protocol_dir)

    first = _run(tmp_path, payload)
    second = _run(tmp_path, payload)

    (record,) = _gate_records(protocol_dir)
    assert record["payload"] == {"gate": gate, "trigger": TRIGGER, "artifact": None}
    assert (record["session_id"], record["workflow"], record["phase"]) == (SID, "triage", phase)
    assert first["systemMessage"].startswith(f"{marker} owed after triage's ")
    assert f"appended to journal at {_journal(protocol_dir)}" in first["systemMessage"]
    assert "does not exist yet" not in first["systemMessage"]
    assert second["systemMessage"].startswith(f"[ivy-noop] {gate.upper()} already owed")


@pytest.mark.parametrize("phase, gate, _marker", _TRIAGE)
def test_a_record_past_the_drains_window_does_not_stop_a_new_one(
    tmp_path, phase, gate, _marker
):
    """The drain no longer reads the old one, and this diagnosis needs its own review."""
    protocol_dir = _protocol_dir(tmp_path)
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    row = {"gate": gate, "trigger": TRIGGER, "artifact": None}
    _append_rows(
        protocol_dir,
        [{"ts": old, "type": "gate_dispatched", "workflow": "triage", "phase": phase,
          "payload": row, "event_id": "aaaaaaaaaaaa", "session_id": SID}],
    )

    _run(tmp_path, _set_payload(workflow="triage", phase=phase, protocol_dir=protocol_dir))

    assert len(_gate_records(protocol_dir)) == 2


def _failed(phase: str, *, workflow: str = "triage", interrupted: bool = False) -> dict:
    """The payload of a phase write whose call failed: an ``error``, and no response."""
    payload = _set_payload(workflow=workflow, phase=phase)
    del payload["tool_response"]
    return {
        **payload,
        "hook_event_name": "PostToolUseFailure",
        "error": "MCP error -32000: Connection closed",
        "is_interrupt": interrupted,
    }


def test_a_diagnosis_whose_write_failed_still_owes_its_review(tmp_path):
    """Triage writes its diagnosis while the tool server may be down."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _failed("2"), "--event", "PostToolUseFailure")

    (record,) = _gate_records(protocol_dir)
    assert record["payload"] == {"gate": "g7", "trigger": TRIGGER, "artifact": None}
    assert out["systemMessage"].startswith("[G7 diagnosis gate] owed after triage's diagnosis")
    assert "though the write itself failed" in out["systemMessage"]


@pytest.mark.parametrize("workflow, phase", [("build", "2"), ("triage", "3")])
def test_no_other_failed_write_owes_a_gate(tmp_path, workflow, phase):
    """A blueprint's write is made again, and a repair whose write fails did not take."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _failed(phase, workflow=workflow), "--event", "PostToolUseFailure")

    assert _gate_records(protocol_dir) == []
    assert out["systemMessage"].startswith("[ivy-noop] the set failed; ")


def test_an_interrupted_write_owes_nothing(tmp_path):
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _failed("2", interrupted=True), "--event", "PostToolUseFailure")

    assert _gate_records(protocol_dir) == []
    assert "the user interrupted the set" in out["systemMessage"]


@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
def test_the_hook_runs_when_the_write_is_accepted_and_when_it_fails(event):
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    commands = [
        hook["command"]
        for group in hooks[event]
        if group.get("matcher") == "mcp__.*ivy_workflow_state"
        for hook in group["hooks"]
    ]
    (command,) = [c for c in commands if "/record/phase-gates.py" in c]
    assert command.endswith("--event PostToolUseFailure") is (event != "PostToolUse")


@pytest.mark.parametrize("action", ["get", "clear", "append_journal", "get_journal"])
def test_another_action_writes_nothing(tmp_path, action):
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(action=action, protocol_dir=protocol_dir))

    assert _g1_records(protocol_dir) == []
    assert out["systemMessage"].startswith("[ivy-noop]")


def test_no_payload_session_writes_nothing(tmp_path):
    """A record with no owner would never drain, so none is written."""
    protocol_dir = _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(session_id="unknown", protocol_dir=protocol_dir))

    assert _g1_records(protocol_dir) == []
    # The outcome record refuses the same unattributable run and says so ahead
    # of the hook's own line (hook-review ticket 44).
    warn, _, line = out["systemMessage"].partition(" | ")
    assert warn.startswith("WARN: [ivy-hook] outcome record not written"), warn
    assert line.startswith("[ivy-noop]"), line
    assert "session" in line


def test_a_protocol_with_no_home_writes_nothing(tmp_path):
    _protocol_dir(tmp_path)

    out = _run(tmp_path, _set_payload(protocol="quic"))

    assert not (tmp_path / "protocol-testing" / "quic").exists()
    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]")
    assert "quic" in message


# --- the check and the append are one critical section (hook-review ticket 44) ---

_RACERS = 4


def test_concurrent_runs_write_exactly_one_g1_record(tmp_path):
    """Parallel blueprint-done sets owe G1 once, not once per set.

    The "already owed?" read and the append were two critical sections, so
    runs started together could each find no unpaired g1 and each append one;
    the Phase 1.4 drain would then fan G1 out twice. The test holds the
    journal's own lock while the runs start, so each is parked at it: before
    the fix every run had already read an empty journal by then, after it none
    has read anything. The sleep only widens the RED window; GREEN does not
    depend on it.
    """
    scripts = str(PLUGIN_ROOT / "hooks" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from lib.workflow_state.locking import journal_lock

    protocol_dir = _protocol_dir(tmp_path)
    _seed_build_state(protocol_dir)
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    payload = json.dumps(_set_payload(protocol_dir=protocol_dir))

    with journal_lock(_journal(protocol_dir)):
        racers = [
            subprocess.Popen(
                [plugin_python(), str(SCRIPT)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                cwd=str(tmp_path),
            )
            for _ in range(_RACERS)
        ]
        for proc in racers:
            proc.stdin.write(payload)
            proc.stdin.close()
        time.sleep(2.0)

    outputs = []
    for proc in racers:
        proc.wait(timeout=30)
        outputs.append((proc.returncode, proc.stdout.read(), proc.stderr.read()))
    assert all(code == 0 for code, _, _ in outputs), outputs

    assert len(_g1_records(protocol_dir)) == 1
    messages = [json.loads(out)["systemMessage"] for _, out, _ in outputs]
    assert sum("already owed" in message for message in messages) == _RACERS - 1, messages
