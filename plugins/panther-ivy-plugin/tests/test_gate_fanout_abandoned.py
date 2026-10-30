"""An abandoned gate fan-out is discarded at the next user prompt (ticket 27, R5).

A gate fan-out is the three critics dispatched for one gate in one turn. When
the turn ends with fewer than three returns -- a user interrupt, a harness
that stopped -- the tally used to stay open for the rest of the session, and
the owed-gates drain re-fanned the gate onto the stale list the next turn
(ticket 27, facts 2, 4 and 5).

``prompt/style.py`` (UserPromptSubmit) now discards every tally short of three,
tells the user and the model which gate and how many had returned, and writes no
``gate_verdict``: the gate stays owed. Measured on the wire (ticket 42, Step
0.2): a prompt queued while critics run fires UserPromptSubmit only after all of
them returned, so the discard never races a live fan-out and needs no age guard.

Also here, because it only holds together with R5: the PreToolUse opener in
``record/agent-dispatch.py`` keeps a live list (ticket 42, site 4).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
STYLE = SCRIPTS / "prompt" / "style.py"
DISPATCH = SCRIPTS / "record" / "agent-dispatch.py"
RETURN = SCRIPTS / "record" / "return-shape.py"
SID = "s-r5"


@pytest.fixture(autouse=True)
def _scripts_on_path():
    sys.path.insert(0, str(SCRIPTS))
    yield
    sys.path.remove(str(SCRIPTS))
    sys.modules.pop("lib.side_state", None)
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    for name in list(sys.modules):
        if name == "lib.workflow_state" or name.startswith("lib.workflow_state."):
            del sys.modules[name]


def _run(
    script: Path,
    payload: dict,
    tmp_path: Path,
    *args: str,
    env_extra: dict | None = None,
) -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env.update(env_extra or {})
    result = subprocess.run(
        [sys.executable, str(script), *args],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
        cwd=str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else {}


def _dispatch(tmp_path: Path, description: str, sid: str = SID) -> dict:
    return _run(
        DISPATCH,
        {
            "session_id": sid,
            "tool_name": "Agent",
            "tool_input": {
                "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
                "description": description,
            },
        },
        tmp_path,
        "--event",
        "PreToolUse",
    )


def _return(tmp_path: Path, description: str, text: str, sid: str = SID) -> dict:
    return _run(
        RETURN,
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "tool_name": "Agent",
            "tool_input": {
                "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
                "description": description,
            },
            "tool_response": {
                "status": "completed",
                "content": [{"type": "text", "text": text}],
            },
        },
        tmp_path,
        "--event",
        "PostToolUse",
    )


def _prompt(tmp_path: Path) -> dict:
    return _run(
        STYLE,
        {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": "next"},
        tmp_path,
    )


def _tallies(sid: str = SID) -> dict:
    from lib.side_state import GATE_TALLY, side_state

    return side_state({"session_id": sid}).read(GATE_TALLY)


def _seed_workflow(tmp_path: Path, session_id: str | None = SID) -> Path:
    protocol_dir = tmp_path / "protocol-testing"
    protocol_dir.mkdir(exist_ok=True)
    state_dir = protocol_dir / ".panther-ivy"
    state_dir.mkdir(exist_ok=True)
    state = {"workflow": "refine", "phase": "compile"}
    if session_id is not None:
        state["session_id"] = session_id
    (state_dir / "active-workflow").write_text(yaml.safe_dump(state))
    return protocol_dir


def _verdicts(tallies: dict) -> dict:
    """Each open tally as its verdicts, in return order (an entry keeps more)."""
    from lib.gate_tally import tally_entries

    return {
        gate: [e["verdict"] for e in tally_entries(value)]
        for gate, value in tallies.items()
    }


def _dispatched(protocol_dir: Path, gate: str) -> None:
    """This session's ``gate_dispatched`` row for *gate*, which its tally binds to."""
    from lib.workflow_state import append_journal_event

    assert append_journal_event(
        str(protocol_dir),
        "gate_dispatched",
        {"gate": gate, "trigger": "test", "artifact": None},
        "refine",
        "compile",
        session_id=SID,
    )


def _gate_verdicts(protocol_dir: Path) -> list:
    path = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    if not path.exists():
        return []
    return [
        e
        for e in yaml.safe_load(path.read_text()) or []
        if e.get("type") == "gate_verdict"
    ]


class TestASessionlessPrompt:
    """Hook-review ticket 47, site 2: the discard is the PAYLOAD's session's.

    The session came from the ambient chain, so a prompt naming none took
    ``IVY_SESSION_ID`` -- a peer -- and DELETED the peer's in-flight fan-out
    tally, then composed the peer's overlay into this run. Now nothing is
    discarded or composed, and the line says why.
    """

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_a_peers_short_tally_survives_and_the_line_says_why(
        self, tmp_path, payload_session
    ):
        _seed_workflow(tmp_path, session_id="peer")
        _dispatch(tmp_path, "G2 critic 1", sid="peer")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND", sid="peer")
        payload = {"hook_event_name": "UserPromptSubmit", "prompt": "next"}
        if payload_session is not None:
            payload["session_id"] = payload_session

        out = _run(STYLE, payload, tmp_path, env_extra={"IVY_SESSION_ID": "peer"})

        assert _verdicts(_tallies("peer")) == {
            "g2": ["SOUND"]
        }, f"the peer's tally was discarded: {out}"
        assert "additionalContext" not in out.get(
            "hookSpecificOutput", {}
        ), "neither the discard nor the peer's overlay may reach this run"
        # `in`, not `startswith`: a sessionless run's outcome-record warning
        # is drained ahead of the hook's own text (hook-review ticket 44).
        assert (
            "[ivy-noop] the hook input names no session — no fan-out discarded, "
            "no overlay composed"
        ) in out["systemMessage"], out["systemMessage"]


class TestTheOpenerKeepsALiveList:
    """Site 4: a later critic's dispatch must not reset the verdicts already in."""

    def test_a_second_dispatch_keeps_the_first_return(self, tmp_path):
        _dispatch(tmp_path, "G2 critic 1")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND")
        _dispatch(tmp_path, "G2 critic 2")
        assert _verdicts(_tallies()) == {"g2": ["SOUND"]}


class TestAbandonedFanOutIsDiscarded:
    def test_no_workflow_the_discard_is_announced_on_both_channels(self, tmp_path):
        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G3 critic {n}")
        _return(tmp_path, "G3 critic 1", "VERDICT_SOUND")

        out = _prompt(tmp_path)
        line = "[ivy-gate] G3 fan-out abandoned (1 of 3 returned); tally discarded, gate still owed"
        assert out["systemMessage"].startswith(line)
        assert not out["systemMessage"].startswith("[ivy-noop]")
        assert line in out["hookSpecificOutput"]["additionalContext"]
        assert _tallies() == {}

    def test_every_short_tally_gets_its_own_line(self, tmp_path):
        _dispatch(tmp_path, "G2 critic 1")
        _dispatch(tmp_path, "G6 critic 1")
        _return(tmp_path, "G6 critic 1", "VERDICT_ABSTAIN")
        _return(tmp_path, "G6 critic 1", "prose only")

        out = _prompt(tmp_path)
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "[ivy-gate] G2 fan-out abandoned (0 of 3 returned)" in context
        assert "[ivy-gate] G6 fan-out abandoned (2 of 3 returned)" in context
        assert _tallies() == {}

    def test_the_discard_writes_no_gate_verdict_and_keeps_the_overlay(self, tmp_path):
        protocol_dir = _seed_workflow(tmp_path)
        _dispatch(tmp_path, "G2 critic 1")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND")
        _return(tmp_path, "G2 critic 1", "VERDICT_SOUND")

        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith(
            "[ivy-gate] G2 fan-out abandoned (2 of 3"
        )
        # The hook's own job still happens in the same, single envelope.
        assert "[ivy-style] composed overlay for refine" in out["systemMessage"]
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-gate] G2 fan-out abandoned")
        assert len(context) > 200, "the style overlay must still be injected"
        assert _gate_verdicts(protocol_dir) == []
        assert _tallies() == {}

    def test_an_unstamped_workflow_does_not_hide_the_discard(self, tmp_path):
        """A flag this session does not own composes no overlay; the discard still runs."""
        _seed_workflow(tmp_path, session_id=None)
        _dispatch(tmp_path, "G2 critic 1")

        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith(
            "[ivy-gate] G2 fan-out abandoned (0 of 3"
        )
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context == (
            "[ivy-gate] G2 fan-out abandoned (0 of 3 returned); "
            "tally discarded, gate still owed"
        ), "only the discard may reach the model, never an overlay it does not own"
        assert _tallies() == {}

    def test_nothing_open_leaves_the_hook_unchanged(self, tmp_path):
        out = _prompt(tmp_path)
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "fan-out abandoned" not in json.dumps(out)

    def test_a_re_fan_after_the_discard_starts_from_an_empty_tally(self, tmp_path):
        """Ticket 27, fact 2: the re-fan used to complete the dead tally."""
        protocol_dir = _seed_workflow(tmp_path)
        _dispatched(protocol_dir, "g2")
        _dispatch(tmp_path, "G2 critic 1")
        _return(tmp_path, "G2 critic 1", "VERDICT_UNSOUND")
        _return(tmp_path, "G2 critic 1", "VERDICT_UNSOUND")
        _prompt(tmp_path)

        for n in (1, 2, 3):
            _dispatch(tmp_path, f"G2 critic {n}")
        for n in (1, 2):
            _return(tmp_path, f"G2 critic {n}", "VERDICT_SOUND")
        assert _gate_verdicts(protocol_dir) == []
        third = _return(tmp_path, "G2 critic 3", "VERDICT_SOUND")
        assert third["systemMessage"].startswith("[ivy-gate] G2 SOUND by 3-of-3")
        verdicts = _gate_verdicts(protocol_dir)
        assert [v["payload"]["tally"] for v in verdicts] == ["SOUND/SOUND/SOUND"]
