"""G0b must actually fire through ``run-gate.py``, not only in-process.

Until 2026-09-09 it never fired once. ``run-gate.py`` called ``gate.predicate(ctx)``
before the block that populates ``ctx["protocol_dir"]``, and ``predicate_g0b``
returns False without it -- so every single invocation emitted
``[ivy-noop] g0b skipped: predicate returned False``. That message reads like
"no unpaired plan_approved" and actually meant "the runner never gave the
predicate what it needs", which is why nobody noticed.

``tests/test_g0b_handlers.py`` did not catch it because it calls
``predicate_g0b(ctx)`` directly with a hand-built ``{"protocol_dir": ...}``,
supplying the very thing the runner was failing to supply. The gap was between
the two pieces, so only an end-to-end invocation closes it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests._selection import write_selection
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOKS = PLUGIN_ROOT / "hooks" / "scripts"
RUN_GATE = str(HOOKS / "posttooluse" / "gates" / "run-gate.py")


def _seed_workspace(tmp_path: Path) -> Path:
    """A workspace where THIS session owns bgp's flag, so the runner files there.

    G0b has ``workflow_required=None``, so the runner resolves its home through
    ``journal_destination(protocol, session_id)`` (journal map ticket 06, landed
    by 16): the edit names no protocol, so the one input is the flag this
    session owns. The session's own selection is written too, and to a DIFFERENT
    protocol on purpose -- it used to be the resolver's fallback and must now
    move nothing.
    """
    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    state = protocol_dir / ".panther-ivy"
    state.mkdir(parents=True, exist_ok=True)
    (state / "active-workflow").write_text(
        yaml.safe_dump(
            {"workflow": "refine", "phase": "compile", "session_id": _SESSION_ID}
        )
    )
    write_selection(tmp_path, _SESSION_ID, "quic")
    return protocol_dir


_SESSION_ID = "e2e-session-0001"


def _seed_watermark(tmp_path: Path, ts: str) -> None:
    """Claim the `plan_approved` at ``ts`` for this test's session (03-A).

    Since 2026-09-11 an unpaired `plan_approved` is not sufficient on its own:
    the journal is shared between sessions, so G0b also requires the entry to
    be one THIS session appended, evidenced by the watermark that
    ``mcp/plan-approved-watermark.py`` writes just before the append. Seeding
    it here is what makes these end-to-end runs represent the session that
    approved the plan rather than a bystander.
    """
    d = tmp_path / "obs" / "sessions" / _SESSION_ID
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan-approved-watermark.json").write_text(json.dumps({"ts": ts}))


def _seed_journal_with_plan_approved(tmp_path: Path, *, owned: bool = True) -> Path:
    """A protocol dir whose journal holds an unpaired plan_approved.

    Args:
        owned: When True (the default) also seed the ownership watermark, so
            the entry belongs to this session. When False the entry is a
            stand-in for another session's plan -- the case that misfired
            twice in production.
    """
    protocol_dir = _seed_workspace(tmp_path)
    (protocol_dir / ".panther-ivy").mkdir(parents=True, exist_ok=True)
    ts = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    if owned:
        _seed_watermark(tmp_path, ts)
    entries = [{
        "type": "plan_approved",
        "ts": ts,
        "payload": {
            "workflow": "refine",
            "phase_before_plan": "compile",
            "plan_file": str(tmp_path / "plan.md"),
        },
    }]
    (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_text(yaml.safe_dump(entries))
    return protocol_dir


def _run_g0b(tmp_path: Path, artifact: Path | None = None) -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    # Pin session identity and where session-scoped state lives, so the 03-A
    # ownership watermark is written and read at the same deterministic path.
    env["IVY_SESSION_ID"] = _SESSION_ID
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    payload = {
        "session_id": _SESSION_ID,
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(
                artifact or (tmp_path / "protocol-testing" / "bgp" / "x.ivy")
            )
        },
        "tool_response": {"output": "ok"},
    }
    proc = subprocess.run(
        [sys.executable, RUN_GATE, "--id", "g0b"],
        input=json.dumps(payload), capture_output=True, text=True,
        timeout=30, env=env, cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip(), "run-gate emitted nothing at all"
    return json.loads(proc.stdout)


def test_g0b_dispatches_on_an_unpaired_plan_approved(tmp_path):
    """The regression: this used to be the misleading predicate-False no-op."""
    _seed_journal_with_plan_approved(tmp_path)
    out = _run_g0b(tmp_path)

    msg = out.get("systemMessage", "")
    assert "predicate returned False" not in msg, (
        "G0b skipped on a journal that has an unpaired plan_approved -- the "
        "run-gate.py ordering bug is back: predicate(ctx) must run AFTER "
        "ctx['protocol_dir'] is populated"
    )
    assert "[G0b plan-fidelity gate]" in out.get("hookSpecificOutput", {}).get(
        "additionalContext", ""
    ), f"expected a G0b dispatch directive, got: {out}"


def test_g0b_override_is_the_holds_answer_and_appends_nothing_else(tmp_path):
    """An override on UNSOUND is an accept, journalled as the user's answer to the hold.

    The directive the model reads names that `gate_verdict` and no `decision`
    row: a `decision` row points at a determination, and an override writes none.
    """
    _seed_journal_with_plan_approved(tmp_path)
    directive = _run_g0b(tmp_path).get("hookSpecificOutput", {}).get("additionalContext", "")

    unsound = directive.split("On VERDICT_UNSOUND:", 1)[1].split("On VERDICT_ABSTAIN:", 1)[0]
    override = unsound.split("(b) override", 1)[1].split("(c)", 1)[0]
    assert "accept" in override, override
    assert 'gate_verdict{gate: "g0b", verdict: "sound", vote: "user"}' in override, override
    assert "decision" not in directive, directive


def test_the_override_names_a_gate_id_the_hold_reads():
    """The hold releases only on a `gate_verdict` whose gate is one of its own ids.

    A user answer written as `G0b` is skipped by the reader, so the gate stays
    held after the user overrode it; the directive spells the id as the reader
    keys it.
    """
    if str(HOOKS) not in sys.path:
        sys.path.insert(0, str(HOOKS))
    from lib.workflow_state.owed_gates import DEFERRED_GATES

    source = (HOOKS / "posttooluse" / "gates" / "gate_handlers.py").read_text(encoding="utf-8")
    (gate,) = re.findall(r'gate_verdict\{gate: "([^"]+)", verdict: "sound", vote: "user"\}', source)
    assert gate in DEFERRED_GATES, gate


def test_g0b_does_not_fire_on_another_sessions_plan_approved(tmp_path):
    """03-A, end to end: an unpaired plan_approved this session did not write.

    The production defect, twice observed: G0b anchored on the newest
    `plan_approved` in a SHARED journal and rendered a plan-fidelity verdict
    against `ts=2026-09-09T12:59:07` from session `f657f451`, in sessions that
    had approved no plan at all. Here the journal entry is identical to the
    firing case above -- the ONLY difference is that no watermark claims it.
    """
    _seed_journal_with_plan_approved(tmp_path, owned=False)
    out = _run_g0b(tmp_path)

    assert "[G0b plan-fidelity gate]" not in json.dumps(out), (
        "G0b dispatched against a plan_approved this session never wrote"
    )
    assert "no plan_approved watermark" in json.dumps(out), (
        "G0b declined for the wrong reason, or said nothing about why -- a "
        f"silent skip is what let this survive. Got: {out}"
    )


def test_g0b_still_skips_when_no_plan_approved(tmp_path):
    """The fix must not make G0b fire unconditionally.

    Without this, moving the predicate later would 'pass' the test above by
    dispatching on every action, which is worse than never dispatching.
    """
    protocol_dir = _seed_workspace(tmp_path)
    (protocol_dir / ".panther-ivy").mkdir(parents=True, exist_ok=True)
    (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_text(yaml.safe_dump([]))

    out = _run_g0b(tmp_path)
    assert "[G0b plan-fidelity gate]" not in out.get("hookSpecificOutput", {}).get(
        "additionalContext", ""
    )
    assert out.get("systemMessage", "").startswith("[ivy-noop]")


def test_g0b_reads_the_sessions_journal_not_the_workspaces_or_the_artifacts(tmp_path):
    """The runner-level half of the destination rule (journal map ticket 06, 16).

    Two protocols, each with its own journal. The **bgp** journal holds an
    unpaired ``plan_approved`` and bgp's flag is THIS session's; the **quic**
    one is empty. The workspace points at quic -- the situation any second
    session creates simply by selecting a workspace, and a G0 critic fan-out
    has been observed flipping that setting on its own -- and the edited file
    is a quic file.

    The gate must consult bgp's journal: the workflow this session owns is
    bgp's, and the artifact is data inside the row, not its destination.
    Before ticket 16 the runner resolved from the artifact's path first (this
    test used to edit a bgp file to make that work), and before 2026-09-10
    through ``active_group``, which read quic's empty journal, found no
    ``plan_approved``, and silently declined to fire -- and had the gate
    fired, it would have written its verdict into quic.

    ``tests/test_protocol_dir_concurrency.py`` pins the resolver in isolation;
    this pins that the runner hands it the session id, which is the seam the
    F4 defect lived in.
    """
    root = tmp_path / "protocol-testing"
    for protocol in ("bgp", "quic"):
        (root / protocol / ".panther-ivy").mkdir(parents=True, exist_ok=True)
    (root / "bgp" / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(
            {"workflow": "refine", "phase": "compile", "session_id": _SESSION_ID}
        )
    )
    write_selection(tmp_path, _SESSION_ID, "quic")

    ts = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    # This test is about WHICH journal the runner reads, not about ownership,
    # so claim the entry for this session and let the protocol-resolution
    # assertion below be the only thing that can fail.
    _seed_watermark(tmp_path, ts)
    (root / "bgp" / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump([{
            "type": "plan_approved",
            "ts": ts,
            "payload": {
                "workflow": "refine",
                "phase_before_plan": "compile",
                "plan_file": str(tmp_path / "plan.md"),
            },
        }])
    )
    (root / "quic" / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump([])
    )

    out = _run_g0b(tmp_path, artifact=root / "quic" / "quic_stack" / "quic_conn.ivy")

    assert "[G0b plan-fidelity gate]" in out.get("hookSpecificOutput", {}).get(
        "additionalContext", ""
    ), (
        "G0b did not fire although this session's bgp journal holds an unpaired "
        "plan_approved -- the runner resolved the home from the workspace's "
        f"active_group (quic) or from the edited file's path instead of from "
        f"the session's own flag. Got: {out}"
    )
    bgp_rows = yaml.safe_load(
        (root / "bgp" / ".panther-ivy" / "workflow-journal.yaml").read_text()
    )
    assert any(r["type"] == "gate_dispatched" for r in bgp_rows), bgp_rows
    assert yaml.safe_load(
        (root / "quic" / ".panther-ivy" / "workflow-journal.yaml").read_text()
    ) == []


# ---------------------------------------------------------------------------
# The WRITER half. Everything above seeds the watermark by hand, which tests
# the reader and believes the writer on the strength of its own source text --
# the exact posture this map exists to refute. The hook fails open and the
# predicate fails closed, so a writer that never fires makes G0b permanently
# silent for EVERY session, with nothing reporting it. These run the hook.
# ---------------------------------------------------------------------------

WATERMARK_HOOK = str(
    PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "plan-approved-watermark.py"
)

_MCP_TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"


def _watermark_path(tmp_path: Path) -> Path:
    return tmp_path / "obs" / "sessions" / _SESSION_ID / "plan-approved-watermark.json"


def _run_watermark_hook(tmp_path: Path, payload: dict) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env["IVY_SESSION_ID"] = _SESSION_ID
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    proc = subprocess.run(
        [sys.executable, WATERMARK_HOOK],
        input=json.dumps(payload), capture_output=True, text=True,
        timeout=30, env=env, cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    return proc


def _plan_approved_payload(tmp_path: Path) -> dict:
    return {
        "session_id": _SESSION_ID,
        "tool_name": _MCP_TOOL,
        "tool_input": {
            "action": "append_journal",
            "protocol": "bgp",
            "event_type": "plan_approved",
            "state": json.dumps({
                "workflow": "refine",
                "phase_before_plan": "compile",
                "plan_file": str(tmp_path / "plan.md"),
            }),
        },
    }


def test_watermark_hook_writes_a_parseable_watermark(tmp_path):
    """The writer fires on a real `plan_approved` append and leaves a ts."""
    _run_watermark_hook(tmp_path, _plan_approved_payload(tmp_path))

    wm = _watermark_path(tmp_path)
    assert wm.exists(), (
        "mcp/plan-approved-watermark.py wrote nothing on a plan_approved "
        "append. The hook fails open and plan_approved_is_ours fails closed, "
        "so this leaves G0b silent for every session and nothing says so."
    )
    ts = json.loads(wm.read_text())["ts"]
    parsed = datetime.fromisoformat(ts)
    assert parsed.tzinfo is not None, "watermark ts must be timezone-aware"
    assert abs((datetime.now(timezone.utc) - parsed).total_seconds()) < 120


@pytest.mark.parametrize("tool_name,why", [
    ("Write", "a non-MCP tool"),
    ("mcp__plugin_panther-ivy-plugin_serena__find_symbol", "a different MCP server"),
])
def test_watermark_hook_ignores_other_tools(tmp_path, tool_name, why):
    payload = _plan_approved_payload(tmp_path)
    payload["tool_name"] = tool_name
    _run_watermark_hook(tmp_path, payload)
    assert not _watermark_path(tmp_path).exists(), f"claimed ownership on {why}"


@pytest.mark.parametrize("field,value", [
    ("action", "set"),
    ("action", "get_journal"),
    ("event_type", "phase_transition"),
])
def test_watermark_hook_ignores_other_journal_calls(tmp_path, field, value):
    """Only a `plan_approved` append claims ownership.

    A watermark written on any other `ivy_workflow_state` call would let G0b
    fire against a peer's plan again -- the peer's entry would fall inside the
    tolerance window of whatever this session happened to be doing.
    """
    payload = _plan_approved_payload(tmp_path)
    payload["tool_input"][field] = value
    _run_watermark_hook(tmp_path, payload)
    assert not _watermark_path(tmp_path).exists(), (
        "wrote a watermark for %s=%s" % (field, value)
    )


def test_hook_then_gate_fires_with_no_hand_seeding(tmp_path):
    """The whole chain, in production order, with nothing seeded by hand.

    Hook writes the watermark -> the journal gains the `plan_approved` the
    call was making -> G0b dispatches. Every other firing test in this file
    writes the watermark itself, so this is the only one that would notice the
    writer going dead.
    """
    protocol_dir = _seed_workspace(tmp_path)
    (protocol_dir / ".panther-ivy").mkdir(parents=True, exist_ok=True)

    # 1. PreToolUse: the hook fires just before the append.
    _run_watermark_hook(tmp_path, _plan_approved_payload(tmp_path))
    assert _watermark_path(tmp_path).exists()

    # 2. The MCP tool then appends the entry the call was carrying.
    entries = [{
        "type": "plan_approved",
        "ts": datetime.now(timezone.utc).isoformat(),
        "payload": {
            "workflow": "refine",
            "phase_before_plan": "compile",
            "plan_file": str(tmp_path / "plan.md"),
        },
    }]
    (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump(entries)
    )

    # 3. PostToolUse on the next action: G0b must dispatch.
    out = _run_g0b(tmp_path)
    assert "[G0b plan-fidelity gate]" in out.get("hookSpecificOutput", {}).get(
        "additionalContext", ""
    ), "the hook wrote a watermark but G0b still declined: %s" % (out,)


def test_a_peers_plan_is_reported_apart_from_a_missing_watermark(tmp_path):
    """The two decline causes must not share a message.

    Here the session HAS a watermark -- it approved a plan of its own -- but
    the journal's newest `plan_approved` is a peer's, landing outside the
    tolerance window. That is a different situation from having no watermark
    at all, which additionally means the writer may be dead. `predicate
    returned False` survived for months because it collapsed two causes into
    one line, and a single message here would inherit exactly that flaw.
    """
    protocol_dir = _seed_workspace(tmp_path)
    (protocol_dir / ".panther-ivy").mkdir(parents=True, exist_ok=True)

    # This session approved its own plan three hours ago...
    _seed_watermark(
        tmp_path, (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    )
    # ...and the journal's newest plan_approved is someone else's, from now.
    entries = [{
        "type": "plan_approved",
        "ts": datetime.now(timezone.utc).isoformat(),
        "payload": {
            "workflow": "refine",
            "phase_before_plan": "compile",
            "plan_file": str(tmp_path / "peer-plan.md"),
        },
    }]
    (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump(entries)
    )

    out = _run_g0b(tmp_path)
    msg = out.get("systemMessage", "")

    assert "[G0b plan-fidelity gate]" not in json.dumps(out), (
        "G0b dispatched against a peer's plan_approved"
    )
    assert "another session" in msg, (
        "expected the foreign-plan cause to be named, got: %s" % msg
    )
    assert "no plan_approved watermark" not in msg, (
        "a session that DID approve a plan was told its watermark was missing "
        "-- the two causes have been collapsed back into one message"
    )
