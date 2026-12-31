"""A gate directive is true to the journal, also when its ``gate_dispatched`` row was refused.

The five gates a hook makes owed (G0b, G2, G3, G4 and G5) append that row and then tell the
model where the obligation is kept. The orchestrator finds an owed gate by the row alone. So in
a state folder that cannot be written the directive must not say that the journal holds the
obligation, that a later turn finds it or that a pairing closes it: it says that the final reply
carries it. Every gate is run as a process, in a writable home and in a closed one. The words
are spelled out here, so a sentence reworded on one side alone turns a test red.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._reply import reply_text

pytestmark = pytest.mark.unit

SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
RUN_GATE = SCRIPTS / "posttooluse" / "gates" / "run-gate.py"
WORKFLOW_ERROR = SCRIPTS / "record" / "workflow-error.py"
TOOLS = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
SID = "17417417-4174-4174-8174-174174174174"
GATES = ("g0b", "g2", "g3", "g4", "g5")

#: What a directive says when the row is in the journal, each resting on the row.
RECORDED = (
    "The three-critic dispatch happens at the orchestrator's next turn boundary",
    "The obligation is durable -- it is the `gate_dispatched` entry in the workflow journal, "
    "and it stays owed until a `gate_verdict` for this gate on this same file, plan or run is "
    "written.",
    "have already dispatched this gate on it this turn, skip it",
    "the drain is idempotent by that pairing",
)
#: What it says in their place when there is none.
REFUSED = (
    "**This gate is now OWED, but the workflow journal holds no `gate_dispatched` entry for it",
    "so no later turn finds this one by itself.",
    "Your final reply is what keeps the obligation: say in it that the `gate_dispatched` entry "
    "was not written, and name the gate and what it audits",
    "fan this gate out at your next turn boundary, unless you have already dispatched it on this "
    "same file, plan or run this turn",
)
#: What it says either way.
ALWAYS = ("Do not spawn critics from here", "When the orchestrator fans out at that boundary")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """The bgp home of a build this session runs, its approved plan not yet judged by G0b."""
    protocol = tmp_path / "protocol-testing" / "bgp"
    state = protocol / ".panther-ivy"
    state.mkdir(parents=True)
    approved = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    flag = {"workflow": "build", "phase": "0", "started": approved, "session_id": SID}
    (state / "active-workflow").write_text(yaml.safe_dump(flag))
    plan = {"type": "plan_approved", "ts": approved, "payload": {"plan_file": "plan.md"}}
    (state / "workflow-journal.yaml").write_text(yaml.safe_dump([plan]))
    watermark = tmp_path / "obs" / "sessions" / SID / "plan-approved-watermark.json"
    watermark.parent.mkdir(parents=True)
    watermark.write_text(json.dumps({"ts": approved}))
    for name in ("bgp_open.ivy", "bgp_server_test.ivy"):
        (protocol / name).write_text("#lang ivy1.7\n")
    return protocol


def _payload(gate: str, home: Path) -> dict:
    """The tool call that makes a gate owed."""
    if gate == "g4":
        reply = reply_text({"success": True, "outcome": {"status": "PASS", "detail": "ok"}})
        return {
            "tool_name": f"{TOOLS}ivy_verify",
            "tool_input": {"relative_path": "protocol-testing/bgp/bgp_open.ivy"},
            "tool_response": reply,
        }
    if gate == "g5":
        run = {"output_dir": "outputs/run-1", "test_name": "bgp_server_test", "verdict": "fail"}
        return {
            "tool_name": f"{TOOLS}ivy_iut_test",
            "tool_input": {"protocol": "bgp"},
            "tool_response": reply_text(run),
        }
    name = "bgp_server_test.ivy" if gate == "g3" else "bgp_open.ivy"
    return {"tool_name": "Edit", "tool_input": {"file_path": str(home / name)}}


def _run(gate: str, home: Path, *, closed: bool, **extra: object) -> tuple[str, str]:
    """Run a gate's hook; return the user's line and the directive the model reads."""
    root = home.parents[1]
    state = home / ".panther-ivy"
    state.chmod(0o555 if closed else 0o755)
    try:
        out = run_hook_script(
            WORKFLOW_ERROR if gate == "g4" else RUN_GATE,
            {"session_id": SID, **_payload(gate, home), **extra},
            argv=() if gate == "g4" else ("--id", gate),
            env={"IVY_WORKSPACE_ROOT": str(root), "IVY_OBSERVABILITY_DIR": str(root / "obs")},
            unset=("IVY_SESSION_ID",),
            timeout=30,
        )
    finally:
        state.chmod(0o755)
    return out["systemMessage"], out["hookSpecificOutput"]["additionalContext"]


def _rows(home: Path) -> list[str]:
    journal = yaml.safe_load((home / ".panther-ivy" / "workflow-journal.yaml").read_text())
    return [row["payload"]["gate"] for row in journal if row["type"] == "gate_dispatched"]


@pytest.mark.parametrize("gate", GATES)
def test_a_recorded_gate_is_said_to_be_in_the_journal(gate, home):
    line, directive = _run(gate, home, closed=False)

    assert _rows(home) == [gate]
    assert "gate_dispatched appended to journal at " in line, line
    for said in (*RECORDED, *ALWAYS):
        assert said in directive, said
    for said in REFUSED:
        assert said not in directive, said


@pytest.mark.parametrize("gate", GATES)
def test_a_gate_whose_row_was_refused_is_left_to_the_final_reply(gate, home):
    line, directive = _run(gate, home, closed=True)

    assert _rows(home) == []
    assert "gate_dispatched append REJECTED (see warning)" in line, line
    assert "gate_dispatched not written to " in line, line
    for said in (*REFUSED, *ALWAYS):
        assert said in directive, said
    for said in RECORDED:
        assert said not in directive, said
    assert "the `gate_dispatched` row's" not in directive


def test_a_gate_with_no_home_to_record_it_in_is_left_to_the_final_reply(home):
    """A run of a protocol that has no folder here: no append was tried, so none is reported."""
    absent = {"output_dir": "outputs/run-1", "test_name": "x_test", "verdict": "fail"}
    line, directive = _run(
        "g5",
        home,
        closed=False,
        tool_input={"protocol": "nosuch"},
        tool_response=reply_text(absent),
    )

    assert _rows(home) == []
    assert "[G5 trace-analysis gate]" in line and "gate_dispatched" not in line, line
    for said in REFUSED:
        assert said in directive, said
    for said in RECORDED:
        assert said not in directive, said


@pytest.mark.parametrize("gate", ["g2", "g3"])
def test_a_builder_whose_gate_was_refused_keeps_its_exit(gate, home):
    """Its closing line names the gate and the file, which is what the loop then goes by."""
    _, directive = _run(
        gate, home, closed=True, agent_type="panther-ivy-plugin:ivy-builder-agent", agent_id="a1"
    )

    assert f"`[ivy-build] Phase 3 INCOMPLETE ({gate.upper()} owed on bgp_" in directive
    for said in REFUSED:
        assert said in directive, said
    for said in RECORDED:
        assert said not in directive, said
