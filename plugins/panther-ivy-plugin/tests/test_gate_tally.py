"""Tests for the mechanical 2-of-3 critic vote.

`parallel-dispatch.md` specified a four-branch asymmetric vote that nothing
executed: the three critics returned VERDICT_* strings and the orchestrator was
asked, in prose, to count them.

What is under test is the *tally*, not enforcement. Two of the four outcomes
require halting and asking the user, or re-dispatching, and only the orchestrator
can do either -- so these cases pin that the arithmetic is right, that the result
is journalled, and above all that an ambiguous attribution produces nothing.
"""

import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_HOOK_SCRIPTS_DIR = str(_PLUGIN_ROOT / "hooks" / "scripts")
_HOOK = str(_PLUGIN_ROOT / "hooks" / "scripts" / "record" / "return-shape.py")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    sys.modules.pop("lib.gate_tally", None)
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    for name in list(sys.modules):
        if name == "lib.workflow_state" or name.startswith("lib.workflow_state."):
            del sys.modules[name]


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Isolate the tally directory for both in-process and subprocess calls.

    ``monkeypatch.setenv("TMPDIR", ...)`` is NOT enough on its own:
    ``tempfile.gettempdir()`` caches its answer in ``tempfile.tempdir`` on the
    first call, so a later env change does not move it and every test in the
    session shares whichever directory was resolved first. Setting
    ``tempfile.tempdir`` directly is what actually redirects in-process calls;
    the env var is what redirects the hook subprocess.
    """
    import tempfile

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _mod():
    return importlib.import_module("lib.gate_tally")


def _open(gate: str, payload: dict):
    """Open a gate's tally exactly the way ``record/agent-dispatch.py`` does.

    The storage moved to ``lib.side_state.GATE_TALLY``, so there is no
    ``open_gate`` to call any more: opening IS the slot's update, and writing
    it out here rather than wrapping it keeps the test honest about what the
    hook does. A gate that binds is bound to this session's one unpaired
    dispatch row, found by the search (the description names no id here).
    """
    from lib.gate_tally import BINDABLE_GATES, opened_tally
    from lib.side_state import GATE_TALLY, side_state
    from lib.workflow_state.owed_gates import bind_dispatch

    opening = opened_tally(None, None)
    if gate in BINDABLE_GATES:
        bound = bind_dispatch(gate, payload.get("session_id"))
        opening = opened_tally(bound, None) if isinstance(bound, dict) else opened_tally(None, bound)
    return side_state(payload).update(
        GATE_TALLY, lambda v: opening if v is None else v, key=gate
    )


def _dispatched(protocol_dir, gate, artifact=None, **extra):
    """This session's ``gate_dispatched`` row for *gate*, which a tally binds to."""
    ws = importlib.import_module("lib.workflow_state")
    payload = {"gate": gate, "trigger": "test", "artifact": artifact, **extra}
    assert ws.append_journal_event(
        str(protocol_dir), "gate_dispatched", payload, "refine", "1",
        session_id="s-e2e",
    )


def _tally_entries(gate):
    """The entries of this session's open tally for *gate*."""
    from lib.gate_tally import tally_entries
    from lib.side_state import GATE_TALLY, side_state

    return tally_entries(side_state({"session_id": "s-e2e"}).read(GATE_TALLY, gate))


class TestGateFromDescription:
    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("G0 critic", "g0"),
            ("G0b plan-fidelity critic", "g0b"),
            ("G6 knowledge critic", "g6"),
            ("g2 modeling critic", "g2"),
            ("review coverage on bgp", None),
            ("", None),
        ],
    )
    def test_extraction(self, description, expected):
        assert _mod().gate_from_description(description) == expected


class TestAggregate:
    """The rule is asymmetric on purpose: one UNSOUND blocks a quiet majority."""

    @pytest.mark.parametrize(
        ("verdicts", "outcome"),
        [
            (["SOUND", "SOUND", "SOUND"], "SOUND"),
            (["SOUND", "SOUND", "ABSTAIN"], "SOUND"),
            (["UNSOUND", "UNSOUND", "SOUND"], "UNSOUND"),
            (["UNSOUND", "UNSOUND", "UNSOUND"], "UNSOUND"),
            (["ABSTAIN", "ABSTAIN", "SOUND"], "ABSTAIN"),
            # The case the asymmetry exists for: a majority SOUND does NOT
            # outvote a single dissenting UNSOUND.
            (["SOUND", "SOUND", "UNSOUND"], "ABSTAIN"),
            (["SOUND", "UNSOUND", "ABSTAIN"], "ABSTAIN"),
        ],
    )
    def test_branches(self, verdicts, outcome):
        assert _mod().aggregate(verdicts)[0] == outcome

    def test_a_lone_unsound_is_not_outvoted(self):
        outcome, action = _mod().aggregate(["SOUND", "SOUND", "UNSOUND"])
        assert outcome == "ABSTAIN"
        assert "reconcile" in action


class TestUnreadableCountsAsAbstain:
    """Ticket 27, R4 and R8: an unreadable reply is a vote, and an ABSTAIN one.

    A reply the tally cannot read (no verdict token, empty, or an errored
    critic) used to be skipped, which left the gate open forever. It is now
    recorded as the literal ``UNREADABLE`` -- so ``tally`` shows what happened
    -- and counted as ABSTAIN by the vote, so the gate closes on its third
    return and the asymmetric rule decides.
    """

    @pytest.mark.parametrize(
        ("verdicts", "outcome", "vote"),
        [
            (["SOUND", "UNREADABLE", "SOUND"], "SOUND", "2-of-3"),
            (["UNREADABLE", "UNREADABLE", "SOUND"], "ABSTAIN", "2-of-3"),
            (["UNREADABLE", "ABSTAIN", "UNREADABLE"], "ABSTAIN", "3-of-3"),
            (["UNSOUND", "UNREADABLE", "UNSOUND"], "UNSOUND", "2-of-3"),
            (["SOUND", "UNREADABLE", "UNSOUND"], "ABSTAIN", "1-of-3"),
        ],
    )
    def test_aggregate_and_vote(self, verdicts, outcome, vote):
        mod = _mod()
        assert mod.aggregate(verdicts)[0] == outcome
        assert mod.vote(verdicts, outcome) == vote

    def test_tally_keeps_the_literal(self):
        assert (
            _mod().tally(["SOUND", "UNREADABLE", "SOUND"]) == "SOUND/UNREADABLE/SOUND"
        )

    @pytest.mark.parametrize(
        ("verdicts", "reason"),
        [
            (["UNREADABLE", "UNREADABLE", "SOUND"], "unreadable_reply"),
            (["ABSTAIN", "ABSTAIN", "UNREADABLE"], "unreadable_reply"),
            # Readable ABSTAINs carry no reason: nothing was unreadable.
            (["ABSTAIN", "ABSTAIN", "SOUND"], None),
            # An UNREADABLE that did not decide an ABSTAIN outcome carries none.
            (["SOUND", "UNREADABLE", "SOUND"], None),
        ],
    )
    def test_abstain_reason(self, verdicts, reason):
        mod = _mod()
        outcome, _ = mod.aggregate(verdicts)
        assert mod.abstain_reason(verdicts, outcome) == reason

    def test_pending_gate_is_retired(self):
        """R2: each return names its own gate, so "the one open gate" is gone."""
        assert not hasattr(_mod(), "pending_gate")


class TestTallyLifecycle:
    """The tally lives in side-state now; the vote arithmetic stays here."""

    def _store(self):
        from lib.side_state import GATE_TALLY, side_state

        return side_state({"session_id": "s1"}), GATE_TALLY

    def test_records_until_complete(self):
        mod = _mod()
        st, slot = self._store()
        assert mod.is_complete(st.append(slot, "g0", "SOUND").current) is False
        assert mod.is_complete(st.append(slot, "g0", "SOUND").current) is False
        assert mod.is_complete(st.append(slot, "g0", "ABSTAIN").current) is True

    def test_opening_is_idempotent_across_the_three_dispatches(self):
        """All three Agent calls open the gate; only the first sees it absent."""
        st, slot = self._store()
        opener = lambda v: [] if v is None else v  # noqa: E731
        first = st.update(slot, opener, key="g0")
        assert first.applied and first.previous is None
        st.append(slot, "g0", "SOUND")
        for _ in range(2):
            again = st.update(slot, opener, key="g0")
            assert again.applied and again.previous == ["SOUND"]
        assert st.read(slot) == {"g0": ["SOUND"]}


def _seed_workflow(tmp_path, session_id="s-e2e"):
    protocol_dir = tmp_path / "protocol-testing"
    protocol_dir.mkdir(exist_ok=True)
    ws = importlib.import_module("lib.workflow_state")
    seed_active_workflow(str(protocol_dir), "refine", "compile")
    # The payloads say "s-e2e": a writer files by the flag its session owns
    # (journal map ticket 16), so the flag is stamped with it.
    ws.stamp_workflow_session(str(protocol_dir), session_id)
    return protocol_dir


def _journal(protocol_dir):
    path = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    return (yaml.safe_load(path.read_text()) or []) if path.exists() else []


def _agent_result(text=None, *, status="completed", content=None):
    """The ``tool_response`` shape measured on the wire (ticket 42, Step 0.1).

    ``content`` is a LIST of blocks, not a string; the reply is the joined text
    of the ``type == "text"`` blocks.
    """
    if content is None:
        content = [{"type": "text", "text": text}] if text is not None else []
    return {
        "status": status,
        "content": content,
        "agentId": "a1",
        "agentType": "panther-ivy-plugin:g-plan-critic",
        "totalDurationMs": 1000,
    }


class TestEndToEndThroughTheHook:
    """The tally runs on PostToolUse:Agent, where each return names its gate.

    Until 2026-09-23 (ticket 27, R2) these tests drove SubagentStop, which
    carries no ``description``, so a returning verdict was attributed to "the
    one open gate" and an unreadable reply was never tallied.
    """

    def _run(
        self,
        tmp_path,
        tool_response,
        *,
        description="G0 plan critic",
        subagent_type="panther-ivy-plugin:g-plan-critic",
        event="PostToolUse",
        extra=None,
    ):
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(_PLUGIN_ROOT)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
        env["TMPDIR"] = str(tmp_path)
        payload = {
            "session_id": "s-e2e",
            "hook_event_name": event,
            "tool_name": "Agent",
            "tool_input": {
                "description": description,
                "subagent_type": subagent_type,
                "prompt": "<critic prompt>",
            },
        }
        if tool_response is not None:
            payload["tool_response"] = tool_response
        payload.update(extra or {})
        result = subprocess.run(
            [sys.executable, _HOOK, "--event", event],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def _verdicts(self, protocol_dir):
        return [e for e in _journal(protocol_dir) if e.get("type") == "gate_verdict"]

    def test_three_verdicts_produce_a_journalled_gate_verdict(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})

        first = self._run(sandbox, _agent_result('VERDICT_SOUND(#01, "ok", "plan")'))
        assert first["systemMessage"].startswith("[ivy-noop]")
        assert "G0 verdict 1 of 3 recorded (SOUND)" in first["systemMessage"]
        self._run(sandbox, _agent_result('VERDICT_SOUND(#01, "ok", "plan")'))
        third = self._run(
            sandbox, _agent_result('VERDICT_ABSTAIN(#02, "thin", "plan")')
        )

        assert third["systemMessage"].startswith("[ivy-gate] G0 SOUND by 2-of-3")
        verdicts = self._verdicts(protocol_dir)
        assert len(verdicts) == 1
        assert verdicts[0]["payload"]["gate"] == "g0"
        assert verdicts[0]["payload"]["verdict"] == "sound"
        assert verdicts[0]["payload"]["vote"] == "2-of-3"
        assert verdicts[0]["session_id"] == "s-e2e"
        assert "abstain_reason" not in verdicts[0]["payload"]

    def test_the_third_return_reaches_the_model_as_additional_context(self, sandbox):
        """R6: PostToolUse delivers additionalContext to the orchestrator.

        This replaces ``test_the_orchestrator_must_aggregate_the_verdicts_itself``,
        which pinned the opposite on SubagentStop -- true there, and the reason
        the count moved.
        """
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g6")
        _open("g6", {"session_id": "s-e2e"})
        for text in ('VERDICT_ABSTAIN(#01, "thin", "batch")',) * 2:
            self._run(sandbox, _agent_result(text), description="G6 knowledge critic")
        third = self._run(
            sandbox,
            _agent_result('VERDICT_SOUND(#02, "ok", "batch")'),
            description="G6 knowledge critic",
        )
        line = third["systemMessage"]
        assert line.startswith("[ivy-gate] G6 ABSTAIN by 2-of-3 asymmetric vote")
        assert "gather more evidence and re-dispatch" in line
        assert "appended to journal" in line
        hso = third["hookSpecificOutput"]
        assert hso["hookEventName"] == "PostToolUse"
        # The user's line carries the injection ledger's "-> model N B" suffix;
        # the model receives the same line without it.
        assert line.startswith(hso["additionalContext"])
        assert hso["additionalContext"].startswith("[ivy-gate] G6 ABSTAIN by 2-of-3")
        assert len(self._verdicts(protocol_dir)) == 1

    def test_a_unanimous_abstain_records_three_of_three_not_two(self, sandbox):
        """`vote` is the real margin, not a constant. Row 14 of wave 3."""
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        for n in (1, 2, 3):
            self._run(sandbox, _agent_result(f'VERDICT_ABSTAIN(#0{n}, "thin", "plan")'))
        payload = self._verdicts(protocol_dir)[0]["payload"]
        assert payload["verdict"] == "abstain"
        assert payload["vote"] == "3-of-3"
        assert payload["tally"] == "ABSTAIN/ABSTAIN/ABSTAIN"

    def test_a_critic_using_the_rubric_colon_form_is_still_tallied(self, sandbox):
        """The parser accepts ``VERDICT: <value>``, not only ``VERDICT_<value>``.

        Row 13; the strings are the shapes critics actually emitted in ticket
        09's retained transcripts.
        """
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        self._run(sandbox, _agent_result("VERDICT: ABSTAIN"))
        self._run(
            sandbox,
            _agent_result('VERDICT: UNSOUND(#306, "receive-side only", "f.ivy:77-97")'),
        )
        third = self._run(
            sandbox, _agent_result('VERDICT_UNSOUND(#306, "mixed", "f.ivy:80")')
        )
        assert third["systemMessage"].startswith("[ivy-gate]")
        verdicts = self._verdicts(protocol_dir)
        assert len(verdicts) == 1, "the fan-out must close exactly once"
        assert verdicts[0]["payload"]["verdict"] == "unsound"
        assert verdicts[0]["payload"]["tally"] == "ABSTAIN/UNSOUND/UNSOUND"

    def test_list_content_blocks_are_joined(self, sandbox):
        """Only ``type == "text"`` blocks carry the reply; the token may be in any."""
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        response = _agent_result(
            content=[
                {"type": "text", "text": "Reviewed the layer."},
                {"type": "image", "source": "VERDICT_UNSOUND"},
                {"type": "text", "text": 'VERDICT_SOUND(#01, "ok", "l.ivy:1")'},
            ]
        )
        out = self._run(sandbox, response, description="G2 modeling gate critic 1")
        assert "G2 verdict 1 of 3 recorded (SOUND)" in out["systemMessage"]

    def test_a_plain_string_content_is_accepted_too(self, sandbox):
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        response = _agent_result(content='VERDICT_UNSOUND(#01, "bad", "l.ivy:1")')
        out = self._run(sandbox, response, description="G2 modeling gate critic 1")
        assert "G2 verdict 1 of 3 recorded (UNSOUND)" in out["systemMessage"]

    def test_the_acceptance_shape_sound_unreadable_sound(self, sandbox):
        """Ticket 42's probe case: one critic answers in prose only."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g2")
        _open("g2", {"session_id": "s-e2e"})
        desc = "G2 modeling gate critic {}"
        self._run(sandbox, _agent_result("VERDICT_SOUND"), description=desc.format(1))
        prose = self._run(
            sandbox, _agent_result("The layer looks fine."), description=desc.format(2)
        )
        # Not a noop: the violation was journalled.
        assert prose["systemMessage"].startswith("[ivy-return]")
        assert "G2 verdict 2 of 3 recorded (UNREADABLE)" in prose["systemMessage"]
        third = self._run(
            sandbox, _agent_result("VERDICT_SOUND"), description=desc.format(3)
        )
        assert third["systemMessage"].startswith("[ivy-gate] G2 SOUND by 2-of-3")
        assert (
            "SOUND/UNREADABLE/SOUND" in third["hookSpecificOutput"]["additionalContext"]
        )

        entries = _journal(protocol_dir)
        verdicts = [e for e in entries if e.get("type") == "gate_verdict"]
        assert len(verdicts) == 1
        assert verdicts[0]["payload"]["tally"] == "SOUND/UNREADABLE/SOUND"
        assert "abstain_reason" not in verdicts[0]["payload"]
        errors = [e for e in entries if e.get("type") == "error"]
        assert len(errors) == 1
        assert errors[0]["payload"]["pattern"] == "return_shape_violation"
        assert errors[0]["payload"]["contract_section"] == "§6.2"
        assert errors[0]["session_id"] == "s-e2e"
        assert "session_id" not in errors[0]["payload"]

    @pytest.mark.parametrize(
        ("response", "event", "extra"),
        [
            (_agent_result(""), "PostToolUse", None),
            (_agent_result(content=[]), "PostToolUse", None),
            (_agent_result("The plan looks fine."), "PostToolUse", None),
            (_agent_result("VERDICT_SOUND", status="failed"), "PostToolUse", None),
            (None, "PostToolUseFailure", {"error": "agent crashed"}),
            # No `content` at all: the dispatch prompt quoting a token must
            # never be read as the critic's vote.
            (
                {"status": "completed", "prompt": "reply VERDICT_SOUND"},
                "PostToolUse",
                None,
            ),
        ],
        ids=[
            "empty-text",
            "no-blocks",
            "prose",
            "not-completed",
            "failure",
            "no-content-key",
        ],
    )
    def test_every_unreadable_shape_is_tallied_unreadable(
        self, sandbox, response, event, extra
    ):
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g3")
        _open("g3", {"session_id": "s-e2e"})
        out = self._run(
            sandbox, response, description="G3 critic", event=event, extra=extra
        )
        assert "G3 verdict 1 of 3 recorded (UNREADABLE)" in out["systemMessage"]
        assert "conforms" not in out["systemMessage"]
        assert [e["verdict"] for e in _tally_entries("g3")] == ["UNREADABLE"]
        errors = [e for e in _journal(protocol_dir) if e.get("type") == "error"]
        assert [e["payload"]["pattern"] for e in errors] == ["return_shape_violation"]

    def test_two_unreadable_and_a_sound_close_abstain_with_a_reason(self, sandbox):
        """R8: ``abstain_reason: unreadable_reply``."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g3")
        _open("g3", {"session_id": "s-e2e"})
        self._run(sandbox, _agent_result(""), description="G3 critic")
        self._run(
            sandbox,
            None,
            description="G3 critic",
            event="PostToolUseFailure",
            extra={"error": "boom"},
        )
        third = self._run(
            sandbox, _agent_result("VERDICT_SOUND"), description="G3 critic"
        )
        assert third["systemMessage"].startswith("[ivy-gate] G3 ABSTAIN by 2-of-3")
        assert third["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-gate] G3"
        )
        payload = self._verdicts(protocol_dir)[0]["payload"]
        assert payload["verdict"] == "abstain"
        assert payload["tally"] == "UNREADABLE/UNREADABLE/SOUND"
        assert payload["abstain_reason"] == "unreadable_reply"

    def test_a_failure_closing_the_gate_speaks_on_its_own_event(self, sandbox):
        _seed_workflow(sandbox)
        _open("g3", {"session_id": "s-e2e"})
        self._run(sandbox, _agent_result("VERDICT_SOUND"), description="G3 critic")
        self._run(sandbox, _agent_result("VERDICT_SOUND"), description="G3 critic")
        third = self._run(
            sandbox,
            None,
            description="G3 critic",
            event="PostToolUseFailure",
            extra={"error": "boom"},
        )
        assert third["hookSpecificOutput"]["hookEventName"] == "PostToolUseFailure"
        assert third["systemMessage"].startswith("[ivy-gate] G3 SOUND by 2-of-3")

    def test_two_gates_interleaved_tally_independently(self, sandbox):
        """Two open gates used to silence both (``pending_gate`` returned None)."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g2")
        _dispatched(protocol_dir, "g6")
        _open("g2", {"session_id": "s-e2e"})
        _open("g6", {"session_id": "s-e2e"})
        order = [
            ("G2 critic", "VERDICT_SOUND"),
            ("G6 critic", "VERDICT_UNSOUND"),
            ("G2 critic", "VERDICT_SOUND"),
            ("G6 critic", "VERDICT_UNSOUND"),
            ("G6 critic", "VERDICT_SOUND"),
            ("G2 critic", "VERDICT_ABSTAIN"),
        ]
        outs = [self._run(sandbox, _agent_result(t), description=d) for d, t in order]
        assert outs[4]["systemMessage"].startswith("[ivy-gate] G6 UNSOUND by 2-of-3")
        assert outs[5]["systemMessage"].startswith("[ivy-gate] G2 SOUND by 2-of-3")
        by_gate = {
            v["payload"]["gate"]: v["payload"]["tally"]
            for v in self._verdicts(protocol_dir)
        }
        assert by_gate == {"g2": "SOUND/SOUND/ABSTAIN", "g6": "UNSOUND/UNSOUND/SOUND"}

    def test_a_fourth_return_on_a_closed_gate_is_a_noop(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        for _ in range(3):
            self._run(sandbox, _agent_result("VERDICT_SOUND"))
        fourth = self._run(sandbox, _agent_result("VERDICT_UNSOUND"))
        assert fourth["systemMessage"].startswith("[ivy-noop]")
        assert "no open tally" in fourth["systemMessage"]
        assert len(self._verdicts(protocol_dir)) == 1
        from lib.side_state import GATE_TALLY, side_state

        assert side_state({"session_id": "s-e2e"}).read(GATE_TALLY) == {}

    def test_a_return_with_no_open_tally_is_a_noop(self, sandbox):
        out = self._run(sandbox, _agent_result("VERDICT_SOUND"))
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "no open tally" in out["systemMessage"]

    @pytest.mark.parametrize(
        ("subagent_type", "description"),
        [
            ("panther-ivy-plugin:ivy-refiner-agent", "G2 refine"),
            ("Explore", "G2 survey"),
            ("panther-ivy-plugin:g-plan-critic", "plan critic, no gate named"),
        ],
    )
    def test_a_non_critic_or_gateless_agent_call_is_a_plain_noop(
        self, sandbox, subagent_type, description
    ):
        _open("g2", {"session_id": "s-e2e"})
        out = self._run(
            sandbox,
            _agent_result("VERDICT_SOUND"),
            subagent_type=subagent_type,
            description=description,
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert (
            "hookSpecificOutput" not in out
            or "additionalContext" not in out["hookSpecificOutput"]
        )
        assert _tally_entries("g2") == []

    def test_no_workflow_still_closes_the_gate_and_says_so(self, sandbox):
        _open("g0", {"session_id": "s-e2e"})
        for _ in range(2):
            self._run(sandbox, _agent_result("VERDICT_SOUND"))
        third = self._run(sandbox, _agent_result("VERDICT_SOUND"))
        assert "not journalled (no active workflow)" in third["systemMessage"]
        assert third["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-gate] G0 SOUND"
        )


class TestG0GateDispatched:
    """G0 had no `gate_dispatched` writer anywhere until record/agent-dispatch.py.

    posttooluse/gates/ writes g0b/g2/g3/g5 and record/workflow-error.py writes
    g4. G1 and G6 had no writer either: the orchestrator was told to write both
    and never once did, until record/g1-blueprint-done.py and
    record/turn-end.py became their writers (hook-review ticket 33). This
    docstring said "the orchestrator writes g6" until ticket 44. Without a
    writer the plan-gate, the one deciding whether an approved plan may
    execute, was invisible in the journal.
    """

    def _dispatch(self, tmp_path, description):
        hook = str(_PLUGIN_ROOT / "hooks" / "scripts" / "record" / "agent-dispatch.py")
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(_PLUGIN_ROOT)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
        env["TMPDIR"] = str(tmp_path)
        result = subprocess.run(
            [sys.executable, hook, "--event", "PreToolUse"],
            input=json.dumps(
                {
                    "session_id": "s-g0",
                    "tool_name": "Agent",
                    "tool_input": {
                        "subagent_type": "panther-ivy-plugin:g-plan-critic",
                        "description": description,
                        "prompt": "<verbatim critic prompt>",
                    },
                }
            ),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    def _entries(self, protocol_dir):
        return yaml.safe_load(
            (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").read_text()
        )

    def _seed(self, tmp_path, with_plan=True):
        protocol_dir = tmp_path / "protocol-testing"
        protocol_dir.mkdir(exist_ok=True)
        ws = importlib.import_module("lib.workflow_state")
        seed_active_workflow(str(protocol_dir), "refine", "compile")
        # `_dispatch` says "s-g0": the writer files by this session's own flag.
        ws.stamp_workflow_session(str(protocol_dir), "s-g0")
        if with_plan:
            ws.append_journal_event(
                str(protocol_dir),
                "plan_approved",
                {
                    "workflow": "refine",
                    "phase_before_plan": "compile",
                    "plan_file": "/plans/the-plan.md",
                },
                "refine",
                "compile",
            )
        return protocol_dir

    def test_g0_fanout_journals_gate_dispatched_with_the_plan_file(self, sandbox):
        protocol_dir = self._seed(sandbox)
        self._dispatch(sandbox, "G0 critic")

        dispatched = [
            e for e in self._entries(protocol_dir) if e.get("type") == "gate_dispatched"
        ]
        assert len(dispatched) == 1
        assert dispatched[0]["payload"]["gate"] == "g0"
        assert dispatched[0]["payload"]["artifact"] == "/plans/the-plan.md"

    def test_only_the_first_of_the_three_critics_journals_it(self, sandbox):
        """All three Agent calls hit this path; the entry must appear once."""
        protocol_dir = self._seed(sandbox)
        for _ in range(3):
            self._dispatch(sandbox, "G0 critic")

        dispatched = [
            e for e in self._entries(protocol_dir) if e.get("type") == "gate_dispatched"
        ]
        assert len(dispatched) == 1

    def test_a_gate_that_already_has_a_writer_is_not_duplicated(self, sandbox):
        """g0b is journalled by posttooluse/gates/; writing it here would double."""
        protocol_dir = self._seed(sandbox)
        self._dispatch(sandbox, "G0b plan-fidelity critic")

        dispatched = [
            e for e in self._entries(protocol_dir) if e.get("type") == "gate_dispatched"
        ]
        assert dispatched == []


# `TestConcurrentVerdicts` lived here until the tally moved to side-state. Its
# job -- eight parallel writers must lose no verdict -- is now
# `tests/test_side_state_contention.py::test_tally`, which drives the same
# eight-process contention through the owning store rather than through a
# second copy of the lock this module no longer holds.


class TestTheTallyIsRegisteredOnTheAgentResult:
    """R2's count needs both registrations, or an errored critic never counts."""

    @pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
    def test_return_shape_is_registered_on_agent(self, event):
        config = json.loads((_PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
        commands = [
            hook["command"]
            for group in config["hooks"][event]
            if "Agent" in group.get("matcher", "").split("|")
            for hook in group["hooks"]
        ]
        assert any(
            c.endswith(f"record/return-shape.py --event {event}") for c in commands
        ), commands


class TestTheTailDependsOnTheGate:
    """A deferred gate that did not vote SOUND holds its protocol.

    Whether the work a gate audited models the protocol faithfully is a
    modelling call, so for the gates the orchestrator drains (G0b, G1 to G5)
    every outcome that is not SOUND ends the same way: the loop reads the
    dissent, says what it means for the model, and asks the user accept or
    fix. No second round of critics. G0 and G6 keep their re-dispatch, and G7
    and G8 route inside triage.
    """

    _NOT_SOUND = [
        ["UNSOUND", "UNSOUND", "SOUND"],
        ["ABSTAIN", "ABSTAIN", "SOUND"],
        ["SOUND", "SOUND", "UNSOUND"],
        ["UNREADABLE", "UNREADABLE", "UNREADABLE"],
    ]

    @pytest.mark.parametrize("gate", ["g0b", "g1", "g2", "g3", "g4", "g5"])
    @pytest.mark.parametrize("verdicts", _NOT_SOUND)
    def test_a_deferred_gate_holds_and_asks(self, gate, verdicts):
        outcome, action = _mod().aggregate(verdicts, gate=gate)
        assert outcome != "SOUND"
        assert "accept or fix" in action
        assert "held" in action
        assert "re-dispatch" not in action

    @pytest.mark.parametrize("gate", ["g0b", "g2"])
    def test_a_deferred_gate_that_votes_sound_proceeds(self, gate):
        assert _mod().aggregate(["SOUND", "SOUND", "ABSTAIN"], gate=gate) == (
            "SOUND",
            "proceed",
        )

    @pytest.mark.parametrize("gate", ["g0", "g6", "g7", "g8", None])
    @pytest.mark.parametrize(
        ("verdicts", "action"),
        [
            (["UNSOUND", "UNSOUND", "SOUND"], "halt and surface to the user via AskUserQuestion"),
            (["ABSTAIN", "ABSTAIN", "SOUND"], "gather more evidence and re-dispatch"),
            (["SOUND", "SOUND", "UNSOUND"], "reconcile the dissenting UNSOUND before proceeding"),
        ],
    )
    def test_every_other_gate_keeps_its_tail(self, gate, verdicts, action):
        assert _mod().aggregate(verdicts, gate=gate)[1] == action

    def test_the_outcome_never_depends_on_the_gate(self):
        mod = _mod()
        for verdicts in self._NOT_SOUND:
            assert mod.aggregate(verdicts, gate="g2")[0] == mod.aggregate(verdicts)[0]


class TestADeferredGatesLineAsksTheUser:
    def test_a_g2_abstain_line_names_the_hold(self, sandbox):
        run = TestEndToEndThroughTheHook()._run
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        description = "G2 modeling critic"
        critic = "panther-ivy-plugin:g-fidelity-critic"
        for text in ('VERDICT_SOUND(#01, "ok", "x.ivy:1")',) * 2:
            run(sandbox, _agent_result(text), description=description, subagent_type=critic)
        third = run(
            sandbox,
            _agent_result('VERDICT_UNSOUND(#255, "require", "x.ivy:9")'),
            description=description,
            subagent_type=critic,
        )
        line = third["hookSpecificOutput"]["additionalContext"]
        assert line.startswith("[ivy-gate] G2 ABSTAIN by 0-of-3")
        assert "accept or fix" in line
        assert "reconcile" not in line


class TestVerdictLineParser:
    """A verdict line names a pattern, a reason and a scope; the writer reads all three."""

    @pytest.mark.parametrize(
        ("line", "parsed"),
        [
            (
                'VERDICT_UNSOUND(#212, "missing guard", "bgp/bgp_fsm.ivy:44")',
                ("UNSOUND", "#212", "missing guard", "bgp/bgp_fsm.ivy:44"),
            ),
            (
                '  - VERDICT_SOUND(#01, "conforms", "x.ivy:1-9") trailing prose',
                ("SOUND", "#01", "conforms", "x.ivy:1-9"),
            ),
            # The knowledge critic's verdict is per batch: two fields, no scope.
            (
                'VERDICT_UNSOUND(#02, "nothing portable")',
                ("UNSOUND", "#02", "nothing portable", None),
            ),
            (
                r'VERDICT_ABSTAIN(#03, "says \"maybe\"", "y.ivy:3")',
                ("ABSTAIN", "#03", 'says "maybe"', "y.ivy:3"),
            ),
            # The tolerated colon form carries a token and nothing else.
            ("VERDICT: SOUND", ("SOUND", None, None, None)),
            ("VERDICT_ABSTAIN", ("ABSTAIN", None, None, None)),
        ],
    )
    def test_fields(self, line, parsed):
        assert tuple(_mod().parse_verdict_line(line)) == parsed

    @pytest.mark.parametrize("line", ["", "the plan looks fine", None])
    def test_no_verdict_is_none(self, line):
        assert _mod().parse_verdict_line(line) is None


def _entry(verdict, line=None, **extra):
    return {"verdict": verdict, "line": line, **extra}


def _records(protocol_dir, directory):
    folder = protocol_dir / ".panther-ivy" / directory
    if not folder.exists():
        return []
    return [yaml.safe_load(p.read_text()) for p in sorted(folder.glob("*.yaml"))]


class TestTheCompletingReturnWritesTheGatesRecords:
    """A G1-G5 fan-out's third return writes what it settled beside ``gate_verdict``."""

    _CRITIC = "panther-ivy-plugin:g-fidelity-critic"

    def _dispatch(self, protocol_dir, gate, artifact, **extra):
        ws = importlib.import_module("lib.workflow_state")
        payload = {"gate": gate, "trigger": "test", "artifact": artifact, **extra}
        assert ws.append_journal_event(
            str(protocol_dir), "gate_dispatched", payload, "refine", "1",
            session_id="s-e2e",
        )

    def _fan_out(self, sandbox, gate, replies, models=None):
        run = TestEndToEndThroughTheHook()._run
        models = models or [f"model-{n % 2}" for n in range(len(replies))]
        out = None
        for n, (text, model) in enumerate(zip(replies, models), start=1):
            response = _agent_result(text)
            response["agentId"] = f"a-{n}"
            if model is not None:
                response["resolvedModel"] = model
            out = run(
                sandbox, response,
                description=f"{gate.upper()} critic {n}", subagent_type=self._CRITIC,
            )
        return out

    def _seed(self, sandbox, gate="g2"):
        protocol_dir = _seed_workflow(sandbox)
        artifact = sandbox / "layer.ivy"
        artifact.write_text("#lang ivy1.7\n")
        self._dispatch(protocol_dir, gate, str(artifact))
        _open(gate, {"session_id": "s-e2e"})
        return protocol_dir, str(artifact)

    def _verdict_row(self, protocol_dir):
        (row,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]
        return row

    def test_a_sound_g2_writes_one_gate_determination(self, sandbox):
        import hashlib

        protocol_dir, artifact = self._seed(sandbox)
        out = self._fan_out(sandbox, "g2", [
            'VERDICT_SOUND(#201, "conforms", "layer.ivy:1")',
            'VERDICT_SOUND(#202, "no gap", "layer.ivy:1")',
            'VERDICT_ABSTAIN(#203, "thin", "layer.ivy:1")',
        ])

        (det,) = _records(protocol_dir, "determinations")
        assert det["decider"] == "gate"
        assert det["question"] == f"Is {artifact} sound under G2 (modeling)?"
        assert [a["text"] for a in det["alternatives"]] == ["SOUND", "UNSOUND", "ABSTAIN"]
        assert [a["argument"] for a in det["alternatives"]] == [
            "conforms; no gap", "no critic voted it", "thin",
        ]
        assert not any("recommended" in a for a in det["alternatives"])
        assert det["answer"] == "SOUND"
        assert det["rationale"] == "conforms; no gap"
        assert det["subject"] == {"kind": "file_symbol", "value": artifact, "file": artifact}
        assert det["session_id"] == "s-e2e"
        assert det["ai_stamp"]["models"] == ["model-0", "model-1"]

        verdict = self._verdict_row(protocol_dir)
        kinds = [c["kind"] for c in det["citations"]]
        (row_cite,) = [c for c in det["citations"] if c["kind"] == "journal_row"]
        assert row_cite["pointer"] == {"home": "plugin", "event_id": verdict["event_id"]}
        assert row_cite["payload_copy"] == verdict["payload"]
        subs = [c["pointer"].get("sub_kind") for c in det["citations"]
                if c["kind"] == "preserved_output"]
        assert subs.count("agent_reply") == 3 and subs.count("prompt") == 4
        (ai,) = [c for c in det["citations"]
                 if c["pointer"].get("sub_kind") == "ai_output"]
        assert ai["pointer"]["digest"] == hashlib.sha256(b"#lang ivy1.7\n").hexdigest()
        assert "unresolved" not in ai
        unheld = [c for c in det["citations"] if c["pointer"].get("sub_kind") == "prompt"
                  and c.get("unresolved", "").startswith(
                      "not preserved: the gate tally writer does not hold")]
        assert len(unheld) == 1
        assert kinds.count("journal_row") == 1
        # No prompt-capture hook ran, so each critic's prompt file is absent: the
        # citation is unresolved, and still names the prompt by its digest.
        critic_prompts = [c for c in det["citations"]
                          if c.get("note", "").endswith("dispatch prompt")]
        assert len(critic_prompts) == 3
        for cite in critic_prompts:
            assert cite["unresolved"].startswith("not preserved: ")
            assert cite["pointer"] == {
                "digest": hashlib.sha256(b"<critic prompt>").hexdigest(),
                "size": len(b"<critic prompt>"),
                "sub_kind": "prompt",
            }

        decisions = [e for e in _journal(protocol_dir) if e["type"] == "decision"]
        assert [d["payload"]["determination_id"] for d in decisions] == [det["id"]]
        assert f"recorded determination {det['id']}" in out["systemMessage"]
        assert "recorded determination" in out["hookSpecificOutput"]["additionalContext"]

    def test_an_unsound_g3_opens_one_gap_ticket_per_distinct_finding(self, sandbox):
        protocol_dir, _ = self._seed(sandbox, "g3")
        out = self._fan_out(sandbox, "g3", [
            'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")',
            'VERDICT_UNSOUND(#212, "missing guard", "x.ivy:9")',
            'VERDICT_UNSOUND(#300, "over-constrained", "y.ivy:4")',
        ])

        (det,) = _records(protocol_dir, "determinations")
        assert det["answer"] == "UNSOUND"
        tickets = _records(protocol_dir, "tickets")
        verdict = self._verdict_row(protocol_dir)
        assert sorted(t["text"] for t in tickets) == [
            "[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)",
            "[GAP: #300] over-constrained at y.ivy:4 (G3 UNSOUND)",
        ]
        for ticket in tickets:
            assert ticket["kind"] == "work"
            assert ticket["opened_by"] == "gate_tally_writer"
            assert ticket["opener"] == {
                "kind": "journal_row", "home": "plugin", "event_id": verdict["event_id"],
            }
        by_text = {t["text"]: t for t in tickets}
        assert by_text["[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"]["subject"] == {
            "kind": "file_symbol", "value": "x.ivy:9", "file": "x.ivy",
        }
        opened = [e for e in _journal(protocol_dir) if e["type"] == "ticket_opened"]
        assert [e["payload"]["by"] for e in opened] == ["gate_tally_writer"] * 2
        ids = ", ".join(e["payload"]["ticket_id"] for e in opened)
        assert f"2 GAP ticket(s) ({ids})" in out["hookSpecificOutput"]["additionalContext"]

    def test_an_abstain_writes_no_determination_and_one_question_ticket(self, sandbox):
        protocol_dir, artifact = self._seed(sandbox)
        out = self._fan_out(sandbox, "g2", [
            'VERDICT_SOUND(#1, "fine", "a:1")',
            'VERDICT_SOUND(#2, "fine too", "a:1")',
            'VERDICT_UNSOUND(#255, "require", "a:9")',
        ])

        assert _records(protocol_dir, "determinations") == []
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["kind"] == "question"
        assert ticket["opened_by"] == "gate_tally_writer"
        assert ticket["text"].startswith(f"Is {artifact} sound under G2 (modeling)?")
        assert "SOUND/SOUND/UNSOUND" in ticket["text"]
        assert ticket["opener"]["event_id"] == self._verdict_row(protocol_dir)["event_id"]
        assert f"question ticket {ticket['id']}" in out["systemMessage"]

    def test_every_record_written_has_its_schemas_keys(self, sandbox):
        from lib.workflow_state.record_schema import RECORD_SCHEMA

        def keys_ok(record, shape):
            spec = RECORD_SCHEMA[shape]
            assert set(spec["required"]) <= set(record), (shape, record)
            assert set(record) <= set(spec["required"]) | set(spec["optional"]), (shape, record)

        protocol_dir, _ = self._seed(sandbox, "g3")
        self._fan_out(sandbox, "g3", ['VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        keys_ok(det, "determination")
        keys_ok(det["ai_stamp"], "ai_stamp")
        keys_ok(det["source_stamp"], "source_stamp")
        keys_ok(det["subject"], "subject")
        for alt in det["alternatives"]:
            keys_ok(alt, "alternative")
        for cite in det["citations"]:
            keys_ok(cite, "citation")
        (ticket,) = _records(protocol_dir, "tickets")
        keys_ok(ticket, "ticket")
        keys_ok(ticket["subject"], "subject")

    def test_a_peers_newer_dispatch_is_not_the_subject(self, sandbox):
        protocol_dir, artifact = self._seed(sandbox)
        ws = importlib.import_module("lib.workflow_state")
        assert ws.append_journal_event(
            str(protocol_dir), "gate_dispatched",
            {"gate": "g2", "trigger": "test", "artifact": "/peer/other.ivy"},
            "refine", "1", session_id="peer",
        )
        self._fan_out(sandbox, "g2", ['VERDICT_SOUND(#1, "ok", "a:1")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        assert det["subject"]["value"] == artifact

    def test_a_dispatch_that_names_no_artifact_makes_the_subject_none_recorded(
        self, sandbox
    ):
        protocol_dir = _seed_workflow(sandbox)
        self._dispatch(protocol_dir, "g1", None)
        _open("g1", {"session_id": "s-e2e"})
        self._fan_out(sandbox, "g1", ['VERDICT_SOUND(#1, "ok", "b:1")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        assert det["subject"] is None
        assert det["question"] == "Is none recorded sound under G1 (exploration)?"

    def test_a_routing_gate_writes_no_record(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        run = TestEndToEndThroughTheHook()._run
        for _ in range(3):
            out = run(sandbox, _agent_result('VERDICT_UNSOUND(#01, "gap", "plan:1")'))
        assert _records(protocol_dir, "determinations") == []
        assert _records(protocol_dir, "tickets") == []
        assert "record" not in out["hookSpecificOutput"]["additionalContext"]

    def test_with_no_dispatch_row_bound_nothing_is_written_and_the_line_says_why(
        self, sandbox
    ):
        protocol_dir = _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        out = self._fan_out(sandbox, "g2", ['VERDICT_SOUND(#1, "ok", "a:1")'] * 3)
        assert "no record written (no dispatch row bound:" in out["systemMessage"]
        assert not [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]

    @pytest.mark.parametrize("preserved", ["kept", "gone", "absent"])
    def test_a_g4_determination_cites_the_judged_runs_output(self, sandbox, preserved):
        protocol_dir = _seed_workflow(sandbox)
        output = b"PASS this"
        digest = hashlib.sha256(output).hexdigest()
        if preserved == "kept":
            stored = protocol_dir / ".panther-ivy" / "preserved" / "tool_output" / digest
            stored.parent.mkdir(parents=True)
            stored.write_bytes(output)
        pointer = {"digest": digest, "size": len(output), "sub_kind": "tool_output",
                   "protocol": "plugin"}
        extra = {"preserved_output": pointer} if preserved != "absent" else {}
        self._dispatch(protocol_dir, "g4", "bgp/t.ivy", **extra)
        _open("g4", {"session_id": "s-e2e"})
        out = self._fan_out(sandbox, "g4", ['VERDICT_SOUND(#401, "holds", "t:1")'] * 3)

        (det,) = _records(protocol_dir, "determinations")
        (tool,) = [c for c in det["citations"]
                   if c["pointer"].get("sub_kind") == "tool_output"]
        if preserved != "absent":
            assert tool["pointer"] == {"digest": digest, "size": len(output),
                                       "sub_kind": "tool_output"}
        if preserved == "kept":
            assert "unresolved" not in tool
        elif preserved == "gone":
            # A pointer the store no longer holds is kept, marked, and named on the line.
            reason = f"no preserved tool_output {digest} in home plugin"
            assert tool["unresolved"] == reason
            assert f"is cited unresolved: {reason}" in out["systemMessage"]
            assert f"is cited unresolved: {reason}" in out["hookSpecificOutput"]["additionalContext"]
        else:
            assert tool["unresolved"].startswith("not preserved: ")
        assert not [c for c in det["citations"]
                    if c["pointer"].get("sub_kind") == "ai_output"]

    def test_a_g2_determination_carries_the_five_checks_not_run(self, sandbox):
        protocol_dir, _ = self._seed(sandbox)
        self._fan_out(sandbox, "g2", ['VERDICT_SOUND(#201, "conforms", "layer.ivy:1")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        checks = [c for c in det["citations"] if c["kind"] == "certification_check"]
        assert [c["pointer"] for c in checks] == [
            {"check": name, "result": "not verified: not run at settling"}
            for name in ("b1", "b2", "b3", "b4", "b5")
        ]
        assert {c["attached_by"] for c in checks} == {"s-e2e"}
        subs = [c["pointer"].get("sub_kind") for c in det["citations"]
                if c["kind"] == "preserved_output"]
        assert subs.count("prompt") == 4

    def test_a_g4_determination_carries_no_check(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        self._dispatch(protocol_dir, "g4", "bgp/t.ivy")
        _open("g4", {"session_id": "s-e2e"})
        self._fan_out(sandbox, "g4", ['VERDICT_SOUND(#401, "holds", "t:1")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        assert not [c for c in det["citations"] if c["kind"] == "certification_check"]

    def test_a_critic_with_no_resolved_model_is_left_out_and_named(self, sandbox):
        protocol_dir, _ = self._seed(sandbox)
        out = self._fan_out(
            sandbox, "g2", ['VERDICT_SOUND(#1, "ok", "a:1")'] * 3,
            models=["m-x", None, "m-x"],
        )
        (det,) = _records(protocol_dir, "determinations")
        assert det["ai_stamp"]["models"] == ["m-x"]
        assert "critic 2's model was not read" in out["systemMessage"]


class TestEachReturnIsKeptWhole:
    """A G1-G5 return keeps its verdict line, model and reply for the determination."""

    _G2 = "G2 modeling gate critic"
    _CRITIC = "panther-ivy-plugin:g-fidelity-critic"

    def _return(self, sandbox, text, **response_extra):
        response = _agent_result(text)
        response.update(response_extra)
        return TestEndToEndThroughTheHook()._run(
            sandbox, response, description=self._G2, subagent_type=self._CRITIC
        )

    def _entries(self, gate="g2"):
        return _tally_entries(gate)

    def test_the_entry_carries_line_model_agent_reply_and_prompt(self, sandbox):
        import hashlib

        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g2")
        _open("g2", {"session_id": "s-e2e"})
        reply = 'Checked the layer.\nVERDICT_UNSOUND(#212, "no guard", "x.ivy:9")\n'
        out = self._return(
            sandbox, reply, resolvedModel="claude-opus-5-5[1m]", agentId="a-77"
        )

        (entry,) = self._entries()
        assert entry["verdict"] == "UNSOUND"
        assert entry["line"] == 'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")'
        assert entry["model"] == "claude-opus-5-5[1m]"
        assert entry["agent_id"] == "a-77"
        digest = hashlib.sha256(reply.encode()).hexdigest()
        assert entry["reply"]["digest"] == digest
        assert entry["reply"]["sub_kind"] == "agent_reply"
        kept = protocol_dir / ".panther-ivy" / "preserved" / "agent_reply" / digest
        assert kept.read_bytes() == reply.encode()
        assert entry["prompt"] == {
            "digest": hashlib.sha256(b"<critic prompt>").hexdigest(),
            "size": len(b"<critic prompt>"),
            "sub_kind": "prompt",
        }

        line = out["systemMessage"]
        assert line.startswith(f"[ivy-gate] recorded 1 critic reply to {kept}")
        assert "G2 verdict 1 of 3 recorded (UNSOUND)" in line

    def test_a_return_with_no_resolved_model_keeps_none(self, sandbox):
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        self._return(sandbox, "VERDICT_SOUND")
        assert self._entries()[0]["model"] is None

    def test_with_no_owned_home_the_reply_is_not_preserved_and_says_why(self, sandbox):
        _open("g2", {"session_id": "s-e2e"})
        out = self._return(sandbox, 'VERDICT_SOUND(#1, "ok", "x.ivy:1")')

        (entry,) = self._entries()
        assert entry["verdict"] == "SOUND"
        assert entry["reply"].startswith("not preserved: ")
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "reply not preserved" in out["systemMessage"]

    def test_an_empty_reply_preserves_nothing(self, sandbox):
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        self._return(sandbox, "")
        (entry,) = self._entries()
        assert entry["verdict"] == "UNREADABLE"
        assert entry["line"] is None
        assert entry["reply"] == "not preserved: the reply is empty"

    def test_a_routing_gate_keeps_its_entry_and_preserves_nothing(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        out = TestEndToEndThroughTheHook()._run(
            sandbox, _agent_result('VERDICT_SOUND(#01, "ok", "plan")')
        )
        (entry,) = self._entries("g0")
        assert entry["verdict"] == "SOUND"
        assert entry["reply"] is None
        assert not (protocol_dir / ".panther-ivy" / "preserved").exists()
        assert out["systemMessage"].startswith("[ivy-noop]")


class TestFindingsAndReasons:
    def test_verdicts_of_reads_each_entry(self):
        entries = [_entry("SOUND"), _entry("UNREADABLE"), _entry("UNSOUND")]
        assert _mod().verdicts_of(entries) == ["SOUND", "UNREADABLE", "UNSOUND"]

    def test_distinct_findings_dedup_exactly_as_parsed(self):
        entries = [
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "a", "f.ivy:4")'),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "b", "f.ivy:4")'),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "c", "F.ivy:4")'),
            _entry("SOUND", 'VERDICT_SOUND(#300, "ok", "g.ivy:1")'),
        ]
        findings = _mod().distinct_findings(entries)
        assert [(f.pattern, f.scope, f.reason) for f in findings] == [
            ("#212", "f.ivy:4", "a"),
            ("#212", "F.ivy:4", "c"),
        ]

    def test_an_unsound_reply_without_a_pattern_and_scope_is_no_finding(self):
        entries = [
            _entry("UNSOUND", "VERDICT: UNSOUND"),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#02, "batch only")'),
            _entry("UNSOUND", None),
        ]
        assert _mod().distinct_findings(entries) == []

    def test_majority_reasons_in_return_order_with_not_given(self):
        entries = [
            _entry("UNSOUND", 'VERDICT_UNSOUND(#1, "first", "a:1")'),
            _entry("SOUND", 'VERDICT_SOUND(#2, "dissent", "a:2")'),
            _entry("UNSOUND", "VERDICT: UNSOUND"),
        ]
        assert _mod().majority_reasons(entries, "UNSOUND") == ["first", "not given"]
        assert _mod().majority_reasons(entries, "ABSTAIN") == []

    def test_an_unreadable_reply_is_an_abstain_with_no_reason(self):
        entries = [_entry("SOUND", 'VERDICT_SOUND(#1, "ok", "a:1")'), _entry("UNREADABLE")]
        assert _mod().majority_reasons(entries, "ABSTAIN") == ["not given"]
        assert _mod().majority_reasons(entries, "UNREADABLE") == []

    def test_the_determination_gates_are_g1_to_g5_and_each_is_named(self):
        mod = _mod()
        assert mod.DETERMINATION_GATES == frozenset({"g1", "g2", "g3", "g4", "g5"})
        assert mod.GATE_NAMES == {
            "g1": "exploration",
            "g2": "modeling",
            "g3": "test-spec",
            "g4": "verification",
            "g5": "trace-analysis",
        }
