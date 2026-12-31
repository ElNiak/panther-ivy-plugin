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
import re
import sys
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow
from tests._hook_run import run_hook_script
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_HOOK_SCRIPTS_DIR = str(_PLUGIN_ROOT / "hooks" / "scripts")
_HOOK = str(_PLUGIN_ROOT / "hooks" / "scripts" / "record" / "return-shape.py")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    drop_modules("lib.gate_tally", "lib.workflow_state")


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
    dispatch row, found by the search (the description names no id here). The
    round's three calls are recorded at once, as ``toolu_1`` to ``toolu_3``.
    """
    from lib.gate_tally import BINDABLE_GATES, opened_tally
    from lib.side_state import GATE_TALLY, side_state
    from lib.workflow_state.owed_gates import bind_dispatch

    opening = opened_tally(None, None)
    if gate in BINDABLE_GATES:
        bound = bind_dispatch(gate, payload.get("session_id"))
        opening = opened_tally(bound, None) if isinstance(bound, dict) else opened_tally(None, bound)
    opening["dispatched"] = {f"toolu_{n}": None for n in (1, 2, 3)}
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
            ("G0 critic 1", "g0"),
            ("G0b plan-fidelity critic", "g0b"),
            ("G6 knowledge critic", "g6"),
            ("g2 modeling critic", "g2"),
            ("review coverage on bgp", None),
            ("", None),
        ],
    )
    def test_extraction(self, description, expected):
        assert _mod().gate_from_description(description) == expected


class TestCriticNumberFromDescription:
    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("G4 critic 2 (dispatch 3f9a1c2b7d4e)", 2),
            ("G0 critic 3", 3),
            ("G5 trace critic 3 bgp update", 3),
            ("g2 Critic #1", 1),
            ("G0 critic round 2", None),
            ("G4 critic (dispatch 3f9a1c2b7d4e)", None),
            ("G0 plan-critic vote 2/3", None),
            ("", None),
        ],
    )
    def test_extraction(self, description, expected):
        assert _mod().critic_number_from_description(description) == expected


def test_the_g0_example_names_the_gate_and_numbers_its_critics():
    """The orchestrator copies these calls; the tally reads both from them."""
    shown = (_PLUGIN_ROOT / "skills/ivy/references/parallel-dispatch.md").read_text()
    calls = re.findall(r'g-plan-critic", description="([^"]*)"', shown)
    assert [_mod().gate_from_description(call) for call in calls] == ["g0"] * 3
    assert [_mod().critic_number_from_description(call) for call in calls] == [1, 2, 3]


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


#: What an ``Agent`` result's ``content`` holds when the subagent handed its
#: report back (hook-review ticket 48), verbatim but for the agent id.
_HANDBACK_POINTER = (
    'This agent\'s report was delivered to you as a message from "a1" '
    "(its SubagentHandback call). Read it there; it is not repeated here."
)


def _agent_result(text=None, *, status="completed", content=None, handback=None):
    """Build the ``tool_response`` shape measured on the wire.

    ``content`` is a LIST of blocks, not a string; the reply is the joined text
    of the ``type == "text"`` blocks (ticket 42, Step 0.1).

    *handback* builds the shape of a subagent that ended by calling
    ``SubagentHandback`` (hook-review ticket 48, measured 2026-10-29 on nine
    critic results): ``handback: "send"``, the whole report in
    ``handbackReport.text``, and only the harness's pointer in ``content``.
    """
    if content is None:
        if handback is not None and text is None:
            text = _HANDBACK_POINTER
        content = [{"type": "text", "text": text}] if text is not None else []
    response = {
        "status": status,
        "content": content,
        "agentId": "a1",
        "agentType": "panther-ivy-plugin:g-plan-critic",
        "totalDurationMs": 1000,
    }
    if handback is not None:
        response["handback"] = "send"
        response["handbackReport"] = {"text": handback}
    return response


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
        env = {
            "CLAUDE_PLUGIN_ROOT": str(_PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
        }
        # The next critic of the round that has not voted yet.
        gate = _mod().gate_from_description(description)
        voted = len(_tally_entries(gate)) if gate else 0
        payload = {
            "session_id": "s-e2e",
            "hook_event_name": event,
            "tool_name": "Agent",
            "tool_use_id": f"toolu_{voted + 1}",
            "tool_input": {
                "description": description,
                "subagent_type": subagent_type,
                "prompt": "<critic prompt>",
            },
        }
        if tool_response is not None:
            payload["tool_response"] = tool_response
        payload.update(extra or {})
        proc = run_hook_script(
            _HOOK, payload, argv=["--event", event], env=env, timeout=10, raw=True
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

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

    @pytest.mark.parametrize(
        ("call", "named"),
        [
            ({}, "general-purpose"),
            ({"subagent_type": None}, "general-purpose"),
            ({"subagent_type": "  "}, "general-purpose"),
            ({"subagent_type": "Explore"}, "Explore"),
            ({"subagent_type": "panther-ivy-plugin:gone"}, "panther-ivy-plugin:gone"),
        ],
        ids=["no-type", "null-type", "blank-type", "named", "off-the-roster"],
    )
    @pytest.mark.parametrize(
        ("description", "clause"),
        [("survey the layer", ", no gate in description"), ("G2 survey", "")],
        ids=["no-gate", "gate"],
    )
    def test_the_noop_names_the_agent_the_call_starts(
        self, sandbox, call, named, description, clause
    ):
        """A call with no type starts the default agent, so the line names that one."""
        out = self._run(
            sandbox,
            _agent_result("done"),
            extra={"tool_input": {"description": description, "prompt": "p", **call}},
        )
        assert out["systemMessage"] == (
            f"[ivy-noop] not a gate critic return ({named}{clause})"
        )

    def test_no_workflow_still_closes_the_gate_and_says_so(self, sandbox):
        _open("g0", {"session_id": "s-e2e"})
        for _ in range(2):
            self._run(sandbox, _agent_result("VERDICT_SOUND"))
        third = self._run(sandbox, _agent_result("VERDICT_SOUND"))
        assert "not journalled (no active workflow)" in third["systemMessage"]
        assert third["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-gate] G0 SOUND"
        )


class TestAHandedBackReportIsTheReply:
    """A critic that ends with ``SubagentHandback`` is read from its report.

    Hook-review ticket 48. The ``Agent`` result then carries ``handback:
    "send"`` and the whole report in ``handbackReport.text``, while
    ``content`` holds only a pointer to it. Reading ``content`` alone
    tallied every critic of three live G0 fan-outs ``UNREADABLE``, while their
    reports split UNSOUND/UNSOUND/SOUND, SOUND/SOUND/UNSOUND and UNSOUND x3.
    """

    def _run(self, sandbox, response, description="G2 modeling gate critic"):
        return TestEndToEndThroughTheHook()._run(
            sandbox, response, description=description
        )

    def test_the_report_is_tallied_and_kept_not_the_pointer(self, sandbox):
        """Case (a): a pointer in ``content`` and a SOUND report give SOUND."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g2")
        _open("g2", {"session_id": "s-e2e"})
        report = (
            'VERDICT_SOUND(#00, "runs as written", "plan")\n\n'
            "JUSTIFICATION:\n- every citation holds\n"
        )
        out = self._run(sandbox, _agent_result(handback=report))

        assert "G2 verdict 1 of 3 recorded (SOUND)" in out["systemMessage"]
        (entry,) = _tally_entries("g2")
        assert entry["verdict"] == "SOUND"
        assert entry["line"] == 'VERDICT_SOUND(#00, "runs as written", "plan")'
        # The report is what a determination cites, never the pointer.
        digest = hashlib.sha256(report.encode()).hexdigest()
        assert entry["reply"]["digest"] == digest

    def test_a_verdict_in_content_never_outranks_the_reports(self, sandbox):
        """Both places hold a verdict and they differ: the report is the reply."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g2")
        _open("g2", {"session_id": "s-e2e"})
        report = 'VERDICT_UNSOUND(#01, "no guard", "x.ivy:9")'
        response = _agent_result(
            'VERDICT_SOUND(#00, "ok", "x.ivy:1")', handback=report
        )
        out = self._run(sandbox, response)

        assert "G2 verdict 1 of 3 recorded (UNSOUND)" in out["systemMessage"]
        (entry,) = _tally_entries("g2")
        assert entry["verdict"] == "UNSOUND"
        assert entry["line"] == report

    def test_a_live_g0_fan_out_closes_on_the_reports_split(self, sandbox):
        """The first live fan-out's split; the second report opens in prose."""
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        reports = [
            'VERDICT_UNSOUND(#01, "Task 1 writes the manifest by hand", "plan")',
            'The plan is unsound on one gap.\n\nVERDICT_UNSOUND(#01, "no SUBSCRIBE")',
            "VERDICT_SOUND\n\nI found no gap that would make the plan fail.",
        ]
        outs = [
            self._run(sandbox, _agent_result(handback=r), description="G0 plan critic")
            for r in reports
        ]
        assert outs[2]["systemMessage"].startswith("[ivy-gate] G0 UNSOUND by 2-of-3")
        (verdict,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]
        assert verdict["payload"]["tally"] == "UNSOUND/UNSOUND/SOUND"

    def test_with_no_handback_key_the_reply_is_read_from_content(self, sandbox):
        """Case (b): a result naming no hand-back is read as before."""
        _seed_workflow(sandbox)
        _open("g2", {"session_id": "s-e2e"})
        response = _agent_result('VERDICT_UNSOUND(#01, "bad", "l.ivy:1")')
        assert "handback" not in response
        assert "handbackReport" not in response
        out = self._run(sandbox, response)
        assert "G2 verdict 1 of 3 recorded (UNSOUND)" in out["systemMessage"]

    def test_an_empty_hand_back_is_unreadable_and_says_so(self, sandbox):
        """Case (c): the pointer is no fallback; the reason names the hand-back."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g3")
        _open("g3", {"session_id": "s-e2e"})
        out = self._run(sandbox, _agent_result(handback=""), description="G3 critic")

        line = out["systemMessage"]
        assert "G3 verdict 1 of 3 recorded (UNREADABLE)" in line
        assert [e["verdict"] for e in _tally_entries("g3")] == ["UNREADABLE"]
        (error,) = [e for e in _journal(protocol_dir) if e["type"] == "error"]
        (reason,) = error["payload"]["violations"]
        assert "hand-back report is empty" in reason
        assert "hand-back report is empty" in line


class TestWhichVerdictOfAReportCounts:
    """A report can hold several verdict tokens; one reading gives vote and line.

    Only a verdict that starts a line or a table cell is read, or the first
    token no quotation holds when none does. When those disagree the strictest
    counts, and the line kept is one that gives it and names its finding, when
    there is one, because the finding is parsed from it.
    """

    _SOUND = 'VERDICT_SOUND(#00, "holds", "x.ivy:1")'
    _UNSOUND = 'VERDICT_UNSOUND(#07, "no guard", "x.ivy:9")'
    _ABSTAIN = 'VERDICT_ABSTAIN(#02, "thin", "x.ivy:3")'

    def _tally(self, sandbox, report):
        _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        TestEndToEndThroughTheHook()._run(sandbox, _agent_result(handback=report))
        (entry,) = _tally_entries("g0")
        return entry

    @pytest.mark.parametrize(
        ("report", "verdict", "line", "disagreement"),
        [
            (f"Round 1 said {_SOUND}.\n\n{_UNSOUND}", "UNSOUND", _UNSOUND, None),
            (f"{_SOUND}\n\nRound 1 gave {_UNSOUND}.", "SOUND", _SOUND, None),
            (f"{_SOUND}\n{_UNSOUND}", "UNSOUND", _UNSOUND, ["UNSOUND", "SOUND"]),
            (f"{_UNSOUND}\n{_SOUND}", "UNSOUND", _UNSOUND, ["UNSOUND", "SOUND"]),
            (f"{_SOUND}\n{_ABSTAIN}", "ABSTAIN", _ABSTAIN, ["ABSTAIN", "SOUND"]),
            (
                f"{_ABSTAIN}\n{_SOUND}\n{_UNSOUND}",
                "UNSOUND",
                _UNSOUND,
                ["UNSOUND", "ABSTAIN", "SOUND"],
            ),
            (
                f"{_SOUND}\n  - **{_UNSOUND}**",
                "UNSOUND",
                f"- **{_UNSOUND}**",
                ["UNSOUND", "SOUND"],
            ),
            (
                f"{_SOUND}\n+ {_UNSOUND}",
                "UNSOUND",
                f"+ {_UNSOUND}",
                ["UNSOUND", "SOUND"],
            ),
            (f"> {_UNSOUND}\n\n{_SOUND}", "SOUND", _SOUND, None),
            (f"{_UNSOUND}\nVERDICT: UNSOUND", "UNSOUND", _UNSOUND, None),
            ("* **VERDICT: ABSTAIN**", "ABSTAIN", "* **VERDICT: ABSTAIN**", None),
            (
                f"My verdict: {_SOUND}, not {_UNSOUND}",
                "SOUND",
                f"My verdict: {_SOUND}, not {_UNSOUND}",
                None,
            ),
        ],
        ids=[
            "quoted-first",
            "quoted-after",
            "unsound-over-sound",
            "whatever-the-order",
            "abstain-over-sound",
            "unsound-over-both",
            "bold-bullet-starts-a-line",
            "plus-bullet-starts-a-line",
            "block-quote-does-not",
            "agreeing-keeps-the-first-line",
            "the-colon-form-is-read-in-bold",
            "none-starts-a-line",
        ],
    )
    def test_the_vote_and_the_line_come_from_one_reading(
        self, sandbox, report, verdict, line, disagreement
    ):
        entry = self._tally(sandbox, report)
        assert entry["verdict"] == verdict
        assert entry["line"] == line
        assert entry["disagreement"] == disagreement

    @pytest.mark.parametrize(
        "form",
        [
            "## {}",
            "`{}`",
            "```\n{}\n```",
            "1. {}",
            "1) {}",
            "\u2022 {}",
            "_{}_",
            "- __{}__",
            "Verdict: {}",
            "**Verdict:** {}",
            "**Verdict**: `{}`",
            "### VERDICT: {}",
            "Final verdict: {}",
            "**Final verdict:** {}",
            "**Final** verdict: `{}`",
            "__FINAL VERDICT__: {}",
            "| G4 | {} | high |",
            "  | **Verdict** | **{}** |",
            "| Final verdict: {} |",
            "(1) {}",
            "- (2) **{}**",
            "- [x] {}",
            "* [X] `{}`",
        ],
    )
    def test_no_quoted_verdict_outvotes_one_in_these_forms(self, sandbox, form):
        """The critic's own UNSOUND is marked up; a quoted SOUND starts a line."""
        own = form.format(self._UNSOUND)
        entry = self._tally(sandbox, f"{own}\n\nEarlier rounds:\n- {self._SOUND}")

        assert entry["verdict"] == "UNSOUND"
        assert entry["disagreement"] == ["UNSOUND", "SOUND"]
        # The GAP ticket's pattern and place are parsed from the kept line.
        parsed = _mod().parse_verdict_line(entry["line"])
        assert (parsed.pattern, parsed.scope) == ("#07", "x.ivy:9")

    def test_a_verdict_in_a_code_block_is_the_critics_own(self, sandbox):
        report = f"```\n{self._UNSOUND}\n```\n\nRound 1:\n{self._SOUND}"
        assert self._tally(sandbox, report)["verdict"] == "UNSOUND"

    @pytest.mark.parametrize(
        "own",
        [
            "**VERDICT:** UNSOUND",
            "**VERDICT**: UNSOUND, on one gap.",
            "Final VERDICT: UNSOUND, on one gap.",
            "Verdict: UNSOUND",
            "**Verdict:** Unsound.",
            "**Verdict: UNSOUND.**",
            "## Final verdict: unsound",
            "- _Final verdict_: `UNSOUND`",
            "Verdict: UNSOUND \t",
            "**Verdict:** UNSOUND\r",
        ],
    )
    def test_no_quoted_verdict_outvotes_one_in_ordinary_letters(self, sandbox, own):
        """These lines name no pattern and no place, so no ticket is parsed."""
        entry = self._tally(sandbox, f"{own}\n\nEarlier rounds:\n- {self._SOUND}")
        assert (entry["verdict"], entry["line"]) == ("UNSOUND", own.strip())
        assert entry["disagreement"] == ["UNSOUND", "SOUND"]

    @pytest.mark.parametrize(
        "other",
        [
            "Verdict: UNSOUND in round 1, since repaired.",
            "The earlier verdict: UNSOUND",
            "Verdict (round 1): UNSOUND",
            "| Verdict: UNSOUND |",
            "Final verdict on the plan: UNSOUND",
            f'"{_UNSOUND}"',
            f"\u201c{_UNSOUND}\u201d was round 1.",
            f'| "{_UNSOUND}" |',
            f"> {_UNSOUND}",
            f"> | {_UNSOUND} |",
            f"> - [x] {_UNSOUND}",
            f"- > {_UNSOUND}",
            "> Verdict: UNSOUND",
            '"Verdict: UNSOUND"',
            f"Round 1 said 'gap found: {_UNSOUND}'.",
            f"\u00ab{_UNSOUND}\u00bb was round 1.",
            f"- [ ] {_UNSOUND}",
            f"cell | {_UNSOUND}",
            f"| not a cell \\| {_UNSOUND} |",
        ],
    )
    def test_these_lines_are_not_the_critics_verdict(self, sandbox, other):
        """Prose about a verdict, a quotation, or an option left unticked."""
        entry = self._tally(sandbox, f"{other}\n\n{self._SOUND}")
        assert (entry["verdict"], entry["line"]) == ("SOUND", self._SOUND)
        assert entry["disagreement"] is None

    def test_each_cell_of_a_row_is_read_and_the_line_starts_at_the_counted_one(
        self, sandbox
    ):
        """The finding is parsed from the first token of the kept line."""
        entry = self._tally(sandbox, f"| 1 | {self._SOUND} | 2 | {self._UNSOUND} |")
        assert entry["verdict"] == "UNSOUND"
        assert entry["disagreement"] == ["UNSOUND", "SOUND"]
        assert _mod().parse_verdict_line(entry["line"]).pattern == "#07"

    @pytest.mark.parametrize(
        "quoted",
        [
            f"> {_SOUND}",
            f'Round 1 said "{_SOUND}".',
            f"Round 1 said \u201cno gap: {_SOUND}\u201d.",
            "Answer 'VERDICT_SOUND' when nothing fires.",
            "Answer '**VERDICT_SOUND** when nothing fires.",
            "round 1 said 'no gap, VERDICT_SOUND'",
            f"Round 1 said 'the peer's guard holds: {_SOUND}'.",
            f"Round 1 said '_no gap_: {_SOUND}'_.",
            f"Round 1 said \u2018no gap: {_SOUND}\u2019.",
            f"Round 1 said \u2018the peer\u2019s guard holds: {_SOUND}\u2019.",
            f"Round 1 said \u00ab no gap: {_SOUND} \u00bb.",
            f'Round 1 said "no \\" gap: {_SOUND}".',
            "Round 1 said \"the 'idle' guard holds, VERDICT_SOUND\".",
            'It printed="VERDICT_SOUND"; it read"VERDICT_SOUND" back.',
            "It printed='VERDICT_SOUND'; it read'VERDICT_SOUND' back.",
            f'Round 1 said "no gap: {_SOUND}, and then',
            f"Round 1 said \u201cno gap: {_SOUND}, and then",
        ],
    )
    def test_a_quoted_verdict_alone_is_no_vote(self, sandbox, quoted):
        """A pass must not come from words the critic only quoted."""
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        report = f"I read the plan.\n\n{quoted}"
        TestEndToEndThroughTheHook()._run(sandbox, _agent_result(handback=report))
        (entry,) = _tally_entries("g0")
        assert (entry["verdict"], entry["line"]) == ("UNREADABLE", None)
        (error,) = [e for e in _journal(protocol_dir) if e["type"] == "error"]
        assert "a quoted one does not count" in error["payload"]["violations"][0]

    @pytest.mark.parametrize(
        "before",
        [
            f'Round 1 said "{_SOUND}"; I say ',
            f"Round 1 said \u201c{_SOUND}\u201d; I say ",
            f"Round 1 said 'no gap: {_SOUND}'. Mine: ",
            f"Round 1 said \u2018{_SOUND}\u2019; I say ",
            f"Round 1 said \u00ab{_SOUND}\u00bb. Mine: ",
            "The peers' guard isn't there, so ",
            "The peers\u2019 guard isn\u2019t there, so ",
            "'Tis plain that no guard is there, so ",
            'The rule at 5" wide: ',
            'The clause "a \\" b" holds, so ',
            "- [ ] VERDICT_SOUND\n- [ ] VERDICT_ABSTAIN\nI pick ",
            "Options: [ ] VERDICT_SOUND [x] ",
        ],
        ids=[
            "double",
            "curly-double",
            "single",
            "curly-single",
            "guillemets",
            "apostrophes",
            "curly-apostrophes",
            "a-leading-apostrophe",
            "an-inch-mark",
            "an-escaped-quote",
            "unticked-boxes",
            "a-ticked-box-after-an-unticked-one",
        ],
    )
    def test_the_first_token_no_quotation_holds_is_read_when_none_starts_a_line(
        self, sandbox, before
    ):
        entry = self._tally(sandbox, f"I read it.\n{before}{self._UNSOUND}.")
        assert (entry["verdict"], entry["disagreement"]) == ("UNSOUND", None)
        assert _mod().parse_verdict_line(entry["line"]).pattern == "#07"

    def test_an_unticked_box_counts_when_the_report_gives_no_other_verdict(
        self, sandbox
    ):
        assert self._tally(sandbox, f"- [ ] {self._UNSOUND}")["verdict"] == "UNSOUND"

    @pytest.mark.parametrize(
        "elsewhere",
        [
            f'Round 1 said "{_UNSOUND}".',
            f"> {_UNSOUND}",
            f"- [ ] {_UNSOUND}",
            "So VERDICT_UNSOUND it is.",
        ],
        ids=["quoted", "block-quote", "unticked", "names-none"],
    )
    def test_the_heading_is_kept_when_nothing_of_the_critics_names_a_finding(
        self, sandbox, elsewhere
    ):
        entry = self._tally(sandbox, f"## Verdict: UNSOUND\n\n{elsewhere}")
        assert (entry["verdict"], entry["line"]) == ("UNSOUND", "## Verdict: UNSOUND")

    def test_a_pattern_on_the_critics_own_line_is_kept_before_any_in_prose(
        self, sandbox
    ):
        """The knowledge critic's finding names a pattern and no place."""
        own = 'VERDICT_UNSOUND(#0X, "not general")'
        entry = self._tally(sandbox, f"Round 1 gave {self._UNSOUND}.\n\n{own}")
        assert entry["line"] == own

    @pytest.mark.parametrize("report", [f"_{_UNSOUND}_", "_VERDICT: UNSOUND_"])
    def test_an_underscored_verdict_alone_is_a_vote(self, sandbox, report):
        """Read as UNREADABLE it would be an abstention, which can pass a gate."""
        assert self._tally(sandbox, report)["verdict"] == "UNSOUND"

    def test_a_longer_name_that_starts_like_a_verdict_is_none(self, sandbox):
        report = (
            f"VERDICT_UNSOUND_COUNT is 0.\nMY_VERDICT_UNSOUND is unset.\n{self._SOUND}"
        )
        entry = self._tally(sandbox, report)
        assert (entry["verdict"], entry["disagreement"]) == ("SOUND", None)

    def test_a_tally_an_older_hook_opened_still_closes(self, sandbox):
        """Its entries hold no ``disagreement``; the fan-out was live then."""
        from lib.gate_tally import with_entries
        from lib.side_state import GATE_TALLY, side_state

        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        old = {"verdict": "SOUND", "line": self._SOUND, "model": None}
        side_state({"session_id": "s-e2e"}).update(
            GATE_TALLY, lambda tally: with_entries(tally, [old, old]), key="g0"
        )
        TestEndToEndThroughTheHook()._run(sandbox, _agent_result(self._SOUND))

        (row,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]
        assert row["payload"]["tally"] == "SOUND/SOUND/SOUND"

    def test_the_gate_verdict_row_names_the_critic_that_disagreed(self, sandbox):
        """The vote counts the strictest, and its row says what was set aside."""
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        for report in (self._SOUND, f"{self._SOUND}\n{self._UNSOUND}", self._SOUND):
            TestEndToEndThroughTheHook()._run(sandbox, _agent_result(handback=report))

        (row,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]
        assert row["payload"]["tally"] == "SOUND/UNSOUND/SOUND"
        assert row["payload"]["disagreements"] == [
            "critic 2 (agent a1) gave UNSOUND and SOUND; UNSOUND counted"
        ]

    def test_with_no_disagreement_the_row_has_no_such_field(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        _open("g0", {"session_id": "s-e2e"})
        for _ in range(3):
            TestEndToEndThroughTheHook()._run(sandbox, _agent_result(self._SOUND))

        (row,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_verdict"]
        assert "disagreements" not in row["payload"]


class TestG0GateDispatched:
    """G0 had no `gate_dispatched` writer anywhere until record/agent-dispatch.py.

    posttooluse/gates/ writes g0b/g2/g3/g5 and record/workflow-error.py writes
    g4. G1 and G6 had no writer either: the orchestrator was told to write both
    and never once did, until record/phase-gates.py and
    record/turn-end.py became their writers (hook-review ticket 33). This
    docstring said "the orchestrator writes g6" until ticket 44. Without a
    writer the plan-gate, the one deciding whether an approved plan may
    execute, was invisible in the journal.
    """

    def _dispatch(self, tmp_path, description):
        hook = str(_PLUGIN_ROOT / "hooks" / "scripts" / "record" / "agent-dispatch.py")
        run_hook_script(
            hook,
            {
                "session_id": "s-g0",
                "tool_name": "Agent",
                "tool_use_id": f"toolu_{description}",
                "tool_input": {
                    "subagent_type": "panther-ivy-plugin:g-plan-critic",
                    "description": description,
                    "prompt": "<verbatim critic prompt>",
                },
            },
            argv=["--event", "PreToolUse"],
            env={
                "CLAUDE_PLUGIN_ROOT": str(_PLUGIN_ROOT),
                "IVY_WORKSPACE_ROOT": str(tmp_path),
            },
            timeout=10,
        )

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
        self._dispatch(sandbox, "G0 critic 1")

        dispatched = [
            e for e in self._entries(protocol_dir) if e.get("type") == "gate_dispatched"
        ]
        assert len(dispatched) == 1
        assert dispatched[0]["payload"]["gate"] == "g0"
        assert dispatched[0]["payload"]["artifact"] == "/plans/the-plan.md"

    def test_only_the_first_of_the_three_critics_journals_it(self, sandbox):
        """All three Agent calls hit this path; the entry must appear once."""
        protocol_dir = self._seed(sandbox)
        for n in (1, 2, 3):
            self._dispatch(sandbox, f"G0 critic {n}")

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
            c.endswith(f'record/return-shape.py" --event {event}') for c in commands
        ), commands


class TestTheTailDependsOnTheGate:
    """A deferred gate that did not vote SOUND holds its protocol.

    Whether the work a gate audited models the protocol faithfully is a
    modelling call, so for the gates the orchestrator drains (G0b, G1 to G5)
    every outcome that is not SOUND ends the same way: the loop reads the
    dissent, says what it means for the model, and asks the user accept or
    fix. No second round of critics. G0 and G6 keep their re-dispatch. G7 and
    G8 are drained too, and each send triage out again.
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

    @pytest.mark.parametrize("gate", ["g7", "g8"])
    @pytest.mark.parametrize("verdicts", _NOT_SOUND)
    def test_a_triage_gate_sends_triage_out_again(self, gate, verdicts):
        action = _mod().aggregate(verdicts, gate=gate)[1]
        assert "dispatch triage again" in action
        assert "held" not in action and "accept or fix" not in action

    @pytest.mark.parametrize(
        ("gate", "verdict", "said"),
        [
            ("g7", "UNSOUND", "do not ask the restart question"),
            ("g7", "ABSTAIN", "diagnose with broader log capture"),
            ("g8", "UNSOUND", "at its Reflection Gate"),
            ("g8", "ABSTAIN", "run its recovery check three times"),
        ],
    )
    def test_each_triage_vote_has_its_own_next_step(self, gate, verdict, said):
        mod = _mod()
        assert said in mod.aggregate([verdict] * 3, gate=gate)[1]
        assert [key for key, text in mod.TRIAGE_ACTIONS.items() if said in text] == [(gate, verdict)]

    @pytest.mark.parametrize("gate", ["g0", "g6", None])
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
            # Emphasis around the token hides neither it nor its fields.
            (
                '_VERDICT_UNSOUND(#07, "no guard", "x.ivy:9")_',
                ("UNSOUND", "#07", "no guard", "x.ivy:9"),
            ),
            (
                '**VERDICT:** UNSOUND(#07, "no guard", "x.ivy:9")',
                ("UNSOUND", "#07", "no guard", "x.ivy:9"),
            ),
        ],
    )
    def test_fields(self, line, parsed):
        assert tuple(_mod().parse_verdict_line(line)) == parsed

    @pytest.mark.parametrize(
        "pattern", ["#G7-NN", "#G8-03", "#contract-divergence", "#0b1/#0b5"]
    )
    def test_a_pattern_of_joined_parts_is_kept_as_written(self, pattern):
        line = f'VERDICT_UNSOUND({pattern}, "no guard", "x.ivy:9")'
        parsed = _mod().parse_verdict_line(line)
        assert tuple(parsed) == ("UNSOUND", pattern, "no guard", "x.ivy:9")

    @pytest.mark.parametrize(
        "text",
        [
            "#200-249",
            "#G7-",
            "#G7--01",
            "#0b1/0b5",
            "#0b1/#0b5/#0b6",
            "#G7-01/#G7-02",
            "#contract_divergence",
            "#NEW-not-in-#200-299-slice",
        ],
    )
    def test_a_range_or_a_loose_join_is_no_pattern(self, text):
        line = f'VERDICT_UNSOUND({text}, "no guard", "x.ivy:9")'
        assert tuple(_mod().parse_verdict_line(line)) == ("UNSOUND", None, None, None)

    @pytest.mark.parametrize(
        "line",
        ["", "the plan looks fine", None, "Verdict: UNSOUND", "MY_VERDICT_SOUND"],
    )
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
        # The judged file is named from the Workspace root (the sandbox), never as dispatched.
        assert det["question"] == "Is layer.ivy sound under G2 (modeling)?"
        assert [a["text"] for a in det["alternatives"]] == ["SOUND", "UNSOUND", "ABSTAIN"]
        assert [a["argument"] for a in det["alternatives"]] == [
            "conforms; no gap", "no critic voted it", "thin",
        ]
        assert not any("recommended" in a for a in det["alternatives"])
        assert det["answer"] == "SOUND"
        assert det["rationale"] == "conforms; no gap"
        assert det["subject"] == {"kind": "file_symbol", "value": "layer.ivy", "file": "layer.ivy"}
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

    def test_a_finding_whose_pattern_has_a_hyphen_opens_its_ticket(self, sandbox):
        protocol_dir, _ = self._seed(sandbox)
        line = 'VERDICT_UNSOUND(#contract-divergence, "no such layer", "x.ivy:9")'
        self._fan_out(sandbox, "g2", [line] * 3)
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"] == (
            "[GAP: #contract-divergence] no such layer at x.ivy:9 (G2 UNSOUND)"
        )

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
        assert ticket["text"].startswith("Is layer.ivy sound under G2 (modeling)?")
        assert ticket["subject"] == {"kind": "file_symbol", "value": "layer.ivy", "file": "layer.ivy"}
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
        assert det["subject"]["value"] == "layer.ivy"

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

    def test_an_absolute_judged_file_is_named_from_the_root_in_all_four_sites(self, sandbox):
        protocol_dir = _seed_workflow(sandbox)
        judged = sandbox / "protocol-testing" / "bgp" / "bgp_stack" / "bgp_connection.ivy"
        judged.parent.mkdir(parents=True)
        judged.write_text("#lang ivy1.7\n")
        self._dispatch(protocol_dir, "g2", str(judged))
        _open("g2", {"session_id": "s-e2e"})
        self._fan_out(sandbox, "g2", ['VERDICT_SOUND(#1, "ok", "a:1")'] * 3)

        rel = "protocol-testing/bgp/bgp_stack/bgp_connection.ivy"
        (det,) = _records(protocol_dir, "determinations")
        assert det["subject"] == {"kind": "file_symbol", "value": rel, "file": rel}
        assert det["question"] == f"Is {rel} sound under G2 (modeling)?"
        (decision,) = [e for e in _journal(protocol_dir) if e["type"] == "decision"]
        assert decision["payload"]["summary"].startswith(f"G2 SOUND on {rel} ")
        (dispatched,) = [e for e in _journal(protocol_dir) if e["type"] == "gate_dispatched"]
        assert dispatched["payload"]["artifact"] == str(judged), "the critics' row stays absolute"

    def test_a_judged_run_outside_the_root_stays_absolute(self, sandbox, tmp_path_factory):
        protocol_dir = _seed_workflow(sandbox)
        run_dir = tmp_path_factory.mktemp("outputs") / "run-1"
        run_dir.mkdir()
        self._dispatch(protocol_dir, "g5", str(run_dir))
        _open("g5", {"session_id": "s-e2e"})
        self._fan_out(sandbox, "g5", ['VERDICT_SOUND(#1, "ok", "a:1")'] * 3)
        (det,) = _records(protocol_dir, "determinations")
        assert det["subject"] == {"kind": "file_symbol", "value": str(run_dir), "file": str(run_dir)}

    def test_a_gap_tickets_file_is_placed_and_its_value_keeps_the_line(self, sandbox):
        protocol_dir, _ = self._seed(sandbox, "g3")
        cited = sandbox / "protocol-testing" / "bgp" / "bgp_stack" / "x.ivy"
        cited.parent.mkdir(parents=True)
        cited.write_text("#lang ivy1.7\n")
        self._fan_out(sandbox, "g3", ['VERDICT_UNSOUND(#212, "no guard", "bgp/bgp_stack/x.ivy:42")'] * 3)
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["subject"] == {
            "kind": "file_symbol",
            "value": "protocol-testing/bgp/bgp_stack/x.ivy:42",
            "file": "protocol-testing/bgp/bgp_stack/x.ivy",
        }
        assert ticket["text"] == "[GAP: #212] no guard at bgp/bgp_stack/x.ivy:42 (G3 UNSOUND)"

    def _cited_in_three_forms(self, sandbox):
        cited = sandbox / "protocol-testing" / "bgp" / "x.ivy"
        cited.parent.mkdir(parents=True, exist_ok=True)
        cited.write_text("#lang ivy1.7\n")
        return "bgp/x.ivy", "protocol-testing/bgp/x.ivy", str(cited)

    @pytest.mark.parametrize("first", [0, 1, 2], ids=["protocol", "root", "absolute"])
    def test_one_defect_cited_in_three_path_forms_opens_one_ticket(self, sandbox, first):
        """The ticket keeps the first critic's words, its place as that critic wrote it."""
        protocol_dir, _ = self._seed(sandbox, "g3")
        forms = self._cited_in_three_forms(sandbox)
        forms = forms[first:] + forms[:first]
        out = self._fan_out(sandbox, "g3", [
            f'VERDICT_UNSOUND(#212, "reason {n}", "{form}:42")'
            for n, form in enumerate(forms, start=1)
        ])
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"] == f"[GAP: #212] reason 1 at {forms[0]}:42 (G3 UNSOUND)"
        assert ticket["subject"]["value"] == "protocol-testing/bgp/x.ivy:42"
        assert "1 GAP ticket(s)" in out["hookSpecificOutput"]["additionalContext"]
        (det,) = _records(protocol_dir, "determinations")
        assert det["rationale"] == "reason 1; reason 2; reason 3"

    def test_two_lines_or_two_patterns_of_one_file_still_open_two_tickets(self, sandbox):
        protocol_dir, _ = self._seed(sandbox, "g3")
        short, rooted, absolute = self._cited_in_three_forms(sandbox)
        self._fan_out(sandbox, "g3", [
            f'VERDICT_UNSOUND(#212, "a", "{short}:42")',
            f'VERDICT_UNSOUND(#212, "b", "{rooted}:43")',
            f'VERDICT_UNSOUND(#300, "c", "{absolute}:42")',
        ])
        tickets = _records(protocol_dir, "tickets")
        place = "protocol-testing/bgp/x.ivy"
        assert sorted((t["text"].split("]")[0], t["subject"]["value"]) for t in tickets) == [
            ("[GAP: #212", f"{place}:42"),
            ("[GAP: #212", f"{place}:43"),
            ("[GAP: #300", f"{place}:42"),
        ]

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
        assert "critic 2 (agent a-2)'s model was not read" in out["systemMessage"]


#: Three G4 replies in the shapes critics return them: the citations stand after
#: the justification, or before the verdict. Each is (number, agent, reply).
_G4_REPLIES = (
    (
        2,
        "a3333333333333333",
        "VERDICT_SOUND\n"
        "JUSTIFICATION: The file has no `assume` and no `isolate`. Every stub says "
        "what it stands in for.\n\n"
        'CITATION_PASS(the stubs touch no error state, q.ivy:57, "relation isup")\n\n'
        "FINDINGS:\n- #403 | WARNING | confidence: medium | fsm.ivy:338 | open\n",
    ),
    (
        3,
        "a2222222222222222",
        "VERDICT_SOUND\n"
        "JUSTIFICATION: Both conjectures are discharged at init and preserved by all "
        "four exported actions.\n\n"
        "FINDINGS:\n- #407 | INFO | confidence: low | out.txt:12 | audit not run\n",
    ),
    (
        1,
        "a1111111111111111",
        'CITATION_PASS(the invariant is the one checked, n.ivy:123, "invariant")\n\n'
        "VERDICT_SOUND\n"
        "JUSTIFICATION: The only assumptions are the requires on exported actions.\n\n"
        "FINDINGS:\n- #206 | INFO | confidence: low | e.ivy:73 | abstraction only\n",
    ),
)


class TestADeterminationSaysWhoVotedAndWhy:
    """A gate determination names its critics, their own reasons and who answered.

    The three replies come back in another order than they were dispatched in, so
    a label by return order would name the wrong critic.
    """

    _CRITIC = "panther-ivy-plugin:g-fidelity-critic"
    _SONNET = "claude-sonnet-5-5"
    _FABLE = "claude-fable-5-1"
    _OLD = 'VERDICT_UNSOUND(#07, "old gap", "o.ivy:1")'
    _OWN = 'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")'
    _TICKET = "[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"
    _WHY = "JUSTIFICATION: Mine."
    _THEIRS = "JUSTIFICATION: Theirs."

    def _transcript(self, sandbox, agent, *iterations):
        """Write one critic's own transcript beside the session's, and name both."""
        parent = sandbox / "projects" / "s-e2e.jsonl"
        own = parent.parent / "s-e2e" / "subagents" / f"agent-{agent}.jsonl"
        own.parent.mkdir(parents=True, exist_ok=True)
        rows = [
            # Offered, never consulted: an attachment and a field, no answer.
            {
                "type": "attachment",
                "attachment": {"type": "advisor_tool", "model": self._FABLE},
            },
            {
                "type": "assistant",
                "advisorModel": self._FABLE,
                "message": {
                    "model": self._SONNET,
                    "content": [{"type": "text", "text": "reading"}],
                    "usage": {"iterations": [{"type": "message"}, *iterations]},
                },
            },
            {"type": "user", "message": {"role": "user", "content": "go on"}},
            {"type": "assistant", "message": {"model": self._SONNET, "content": []}},
        ]
        own.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return str(parent)

    def _fan_out(self, sandbox, gate, replies, transcript=None, describe=None):
        """Return each ``(number, agent, reply)`` in turn; give the last output."""
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, gate, "bgp/q.ivy")
        _open(gate, {"session_id": "s-e2e"})
        describe = describe or (lambda n: f"{gate.upper()} critic {n}")
        for number, agent, reply in replies:
            response = _agent_result(handback=reply)
            response.update(agentId=agent, resolvedModel=self._SONNET)
            out = TestEndToEndThroughTheHook()._run(
                sandbox,
                response,
                description=describe(number),
                subagent_type=self._CRITIC,
                extra={"transcript_path": transcript} if transcript else None,
            )
        return protocol_dir, out["systemMessage"]

    def _determination(self, protocol_dir):
        (det,) = _records(protocol_dir, "determinations")
        return det

    def test_each_citation_names_the_critic_by_its_number_and_agent(self, sandbox):
        protocol_dir, _ = self._fan_out(sandbox, "g4", _G4_REPLIES)
        notes = [c.get("note") for c in self._determination(protocol_dir)["citations"]]
        assert [n for n in notes if n.endswith(" reply")] == [
            "critic 2 (agent a3333333333333333) SOUND reply",
            "critic 3 (agent a2222222222222222) SOUND reply",
            "critic 1 (agent a1111111111111111) SOUND reply",
        ]
        assert "critic 1 (agent a1111111111111111) SOUND dispatch prompt" in notes

    def test_a_description_with_no_number_falls_back_to_the_return_order(self, sandbox):
        """"critic round 2" counts rounds, not critics."""
        protocol_dir, _ = self._fan_out(
            sandbox, "g4", _G4_REPLIES, describe=lambda n: "G4 critic round 2"
        )
        notes = [c.get("note") for c in self._determination(protocol_dir)["citations"]]
        assert [n[:18] for n in notes if n.endswith(" reply")] == [
            "critic 1 (agent a3", "critic 2 (agent a2", "critic 3 (agent a1",
        ]

    def test_the_rationale_is_the_critics_labelled_text(self, sandbox):
        """Not the citations and not the findings that follow it."""
        protocol_dir, _ = self._fan_out(sandbox, "g4", _G4_REPLIES)
        det = self._determination(protocol_dir)
        assert det["rationale"] == (
            "The file has no `assume` and no `isolate`. Every stub says what it "
            "stands in for.; Both conjectures are discharged at init and preserved by "
            "all four exported actions.; The only assumptions are the requires on "
            "exported actions."
        )
        assert det["alternatives"][0]["argument"] == det["rationale"]

    def test_an_unsounds_inline_reason_still_names_its_gap_ticket(self, sandbox):
        reply = (
            'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")\n'
            "JUSTIFICATION: The require at line 9 lets a closed peer send.\n"
        )
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        assert self._determination(protocol_dir)["rationale"].startswith(
            "The require at line 9 lets a closed peer send.; "
        )
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"] == "[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"

    @pytest.mark.parametrize(
        "head",
        [
            "## Verdict: UNSOUND",
            "**Final verdict: UNSOUND**",
            "Final verdict: VERDICT_UNSOUND",
            "| G3 | VERDICT_UNSOUND |",
            "### VERDICT: UNSOUND",
            'VERDICT_UNSOUND(#212, "no guard")',
        ],
        ids=["heading", "final", "final-token", "row", "token-heading", "no-place"],
    )
    def test_no_verdict_above_the_full_line_hides_the_gap_ticket(self, sandbox, head):
        """The finding is read from the line that names it, wherever it stands."""
        reply = (
            f"{head}\n\nJUSTIFICATION: A closed peer can send.\n\n"
            'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")\n'
        )
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"] == "[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"
        # The reason stands above the kept line, and it is not lost either.
        assert self._determination(protocol_dir)["rationale"].startswith(
            "A closed peer can send.; "
        )

    @pytest.mark.parametrize(
        "head",
        [
            "## Verdict: UNSOUND",
            "| G3 | VERDICT_UNSOUND |",
            '## Verdict: UNSOUND\n\nIn short, VERDICT_UNSOUND(#212, "no guard").',
        ],
        ids=["heading", "row", "a-token-with-no-place-between"],
    )
    def test_nor_does_one_above_a_full_verdict_in_mid_sentence(self, sandbox, head):
        reply = f'{head}\n\nI return VERDICT_UNSOUND(#212, "no guard", "x.ivy:9").'
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"] == "[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"

    @pytest.mark.parametrize(
        ("own", "tickets"),
        [
            ('VERDICT_UNSOUND(#212, "no guard")', []),
            (
                'VERDICT_UNSOUND(#212, "no guard", "x.ivy:9")',
                ["[GAP: #212] no guard at x.ivy:9 (G3 UNSOUND)"],
            ),
        ],
        ids=["no-place", "full"],
    )
    @pytest.mark.parametrize(
        "earlier",
        [
            '- VERDICT_UNSOUND(#07, "old gap", "o.ivy:1")',
            '| 1 | VERDICT_UNSOUND(#07, "old gap", "o.ivy:1") |',
        ],
        ids=["list-item", "table-row"],
    )
    def test_an_earlier_rounds_finding_does_not_replace_the_critics_own(
        self, sandbox, own, tickets, earlier
    ):
        reply = f"{own}\n\nRound 1 was:\n{earlier}"
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        assert [t["text"] for t in _records(protocol_dir, "tickets")] == tickets
        rationale = self._determination(protocol_dir)["rationale"]
        assert rationale.startswith("no guard") and "old gap" not in rationale

    @pytest.mark.parametrize(
        ("reply", "tickets", "rationale"),
        [
            (f"| 1 | {_OLD} |\n\n{_OWN}", [_TICKET], "no guard"),
            (f"| 1 | {_OLD} |\n\nVERDICT_UNSOUND\n{_WHY}", [], "Mine."),
            (f"VERDICT_UNSOUND\n\n{_WHY}\n\nRound 1 gave {_OLD}.", [], "Mine."),
            (
                'VERDICT_UNSOUND(#212, "no guard")\n\nRound 1 was:\n'
                '- VERDICT_UNSOUND(#212, "old gap", "o.ivy:1")',
                [],
                "no guard",
            ),
            (f"VERDICT_UNSOUND\n\n{_WHY}\n\n- {_OWN}\n{_THEIRS}", [_TICKET], "Mine."),
        ],
        ids=[
            "a-table-above",
            "a-table-above-a-bare-token",
            "a-sentence-below-a-bare-token",
            "the-same-pattern-for-another-reason",
            "the-first-lines-reason-is-taken",
        ],
    )
    def test_the_finding_and_the_reason_are_the_critics_own(
        self, sandbox, reply, tickets, rationale
    ):
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        assert [t["text"] for t in _records(protocol_dir, "tickets")] == tickets
        assert self._determination(protocol_dir)["rationale"].startswith(rationale)

    @pytest.mark.parametrize(
        "head",
        [
            "Final verdict: VERDICT_UNSOUND, see #212 below",
            "**VERDICT:** UNSOUND (see the full line below)",
            "- [x] VERDICT_UNSOUND (one gap)\n- [ ] VERDICT_SOUND",
        ],
        ids=["a-pattern-in-words", "in-parentheses", "a-ticked-box"],
    )
    def test_a_remark_after_the_verdict_does_not_hide_the_finding(self, sandbox, head):
        replies = [(n, f"a{n}", f"{head}\n\n{self._OWN}") for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        assert [t["text"] for t in _records(protocol_dir, "tickets")] == [self._TICKET]
        assert self._determination(protocol_dir)["rationale"].startswith("no guard")

    @pytest.mark.parametrize("earlier", [f"- {_OLD}", f"Round 1 gave {_OLD}."])
    @pytest.mark.parametrize(
        "own",
        [
            'VERDICT_UNSOUND (#212, "no guard", "x.ivy:9")',
            '**VERDICT_UNSOUND**(#212, "no guard", "x.ivy:9")',
            'VERDICT_UNSOUND(#212, "no "idle" guard", "x.ivy:9")',
            "VERDICT_UNSOUND: #212, no guard at x.ivy:9",
            'VERDICT_UNSOUND(\n#212, "no guard", "x.ivy:9")',
        ],
        ids=["space", "bold", "inner-quotes", "no-parenthesis", "wrapped"],
    )
    def test_a_finding_that_cannot_be_read_is_not_replaced(self, sandbox, own, earlier):
        """No ticket is safer than one for a gap an earlier round found."""
        replies = [(n, f"a{n}", f"{own}\n\n{earlier}") for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        assert not _records(protocol_dir, "tickets")
        assert "old gap" not in self._determination(protocol_dir)["rationale"]

    @pytest.mark.parametrize(
        ("value", "label"), [("SOUND", "JUSTIFICATION"), ("ABSTAIN", "REASON")]
    )
    def test_a_bare_verdict_keeps_its_own_reason_beside_an_earlier_rounds(
        self, sandbox, value, label
    ):
        entry = TestWhichVerdictOfAReportCounts()._tally(
            sandbox,
            f"VERDICT_{value}\n{label}: Mine.\n\n"
            f'Round 1 gave VERDICT_{value}(#00, "old", "o.ivy:1").\n{label}: Theirs.',
        )
        assert (entry["line"], entry["reason"]) == (f"VERDICT_{value}", "Mine.")

    def test_a_heading_does_not_hide_the_reason_of_a_sound_in_mid_sentence(
        self, sandbox
    ):
        reply = (
            "## Verdict: SOUND\n\n"
            'I return VERDICT_SOUND(#00, "nothing fires", "x.ivy:1").'
        )
        replies = [(n, f"a{n}", reply) for n in (1, 2, 3)]
        protocol_dir, _ = self._fan_out(sandbox, "g3", replies)
        rationale = self._determination(protocol_dir)["rationale"]
        assert rationale.startswith("nothing fires")

    def test_an_abstains_question_names_each_critic_and_its_reason(self, sandbox):
        replies = [
            (3, "ac", "VERDICT_ABSTAIN\nREASON: The run directory is not there."),
            (1, "aa", "VERDICT_SOUND\nJUSTIFICATION: Nothing fires."),
            (2, "ab", "VERDICT_ABSTAIN"),
        ]
        protocol_dir, _ = self._fan_out(sandbox, "g4", replies)
        (ticket,) = _records(protocol_dir, "tickets")
        assert ticket["text"].endswith(
            "critic 3 (agent ac) ABSTAIN: The run directory is not there.; "
            "critic 1 (agent aa) SOUND: Nothing fires.; "
            "critic 2 (agent ab) ABSTAIN: not given"
        )

    def test_an_advisor_that_answered_a_critic_is_among_the_models(self, sandbox):
        answered = {"type": "advisor_message", "model": self._FABLE}
        transcript = self._transcript(sandbox, "a3333333333333333")
        self._transcript(sandbox, "a2222222222222222", answered)
        self._transcript(sandbox, "a1111111111111111")
        protocol_dir, line = self._fan_out(sandbox, "g4", _G4_REPLIES, transcript)
        stamp = self._determination(protocol_dir)["ai_stamp"]
        assert stamp["models"] == [self._SONNET, self._FABLE]
        assert "transcript was not read" not in line

    def test_an_advisor_that_was_only_offered_is_not(self, sandbox):
        for _, agent, _reply in _G4_REPLIES:
            transcript = self._transcript(sandbox, agent)
        protocol_dir, _ = self._fan_out(sandbox, "g4", _G4_REPLIES, transcript)
        stamp = self._determination(protocol_dir)["ai_stamp"]
        assert stamp["models"] == [self._SONNET]

    def test_a_critics_transcript_that_cannot_be_read_is_a_gap_on_the_line(
        self, sandbox
    ):
        transcript = self._transcript(sandbox, "a3333333333333333")
        self._transcript(sandbox, "a2222222222222222")
        protocol_dir, line = self._fan_out(sandbox, "g4", _G4_REPLIES, transcript)
        gap = "critic 1 (agent a1111111111111111)'s transcript was not read"
        assert f"{gap} (FileNotFoundError)" in line
        assert line.count("transcript was not read") == 1
        assert self._determination(protocol_dir)["ai_stamp"]["models"] == [self._SONNET]

    def test_a_critic_whose_result_names_no_agent_is_a_gap_too(self, sandbox):
        """With no agent id the path would be the parent session's transcript."""
        answered = {"type": "advisor_message", "model": self._FABLE}
        transcript = self._transcript(sandbox, "of-the-session", answered)
        folder = Path(transcript).parent / "s-e2e" / "subagents"
        (folder / "agent-of-the-session.jsonl").rename(transcript)
        for _, agent, _reply in _G4_REPLIES[:2]:
            self._transcript(sandbox, agent)
        replies = [*_G4_REPLIES[:2], (1, None, _G4_REPLIES[2][2])]
        protocol_dir, line = self._fan_out(sandbox, "g4", replies, transcript)
        assert "critic 1's transcript was not read (no agent id" in line
        assert self._determination(protocol_dir)["ai_stamp"]["models"] == [self._SONNET]

    def test_a_transcript_longer_than_the_read_is_a_gap_on_the_line(self, sandbox):
        """The advisor stands before what the read holds, so it may be missing."""
        ai_stamp = importlib.import_module("lib.ai_stamp")
        answered = {"type": "advisor_message", "model": self._FABLE}
        for _, agent, _reply in _G4_REPLIES:
            transcript = self._transcript(sandbox, agent)
        self._transcript(sandbox, "a2222222222222222", answered)
        folder = Path(transcript).parent / "s-e2e" / "subagents"
        with (folder / "agent-a2222222222222222.jsonl").open("a") as own:
            own.write(json.dumps({"pad": "x" * ai_stamp.TAIL_CAP_BYTES}) + "\n")
        protocol_dir, line = self._fan_out(sandbox, "g4", _G4_REPLIES, transcript)
        assert line.count("transcript was read only at its end") == 1
        assert (
            "critic 3 (agent a2222222222222222)'s transcript was read only at its end"
        ) in line
        assert self._determination(protocol_dir)["ai_stamp"]["models"] == [self._SONNET]

    def test_an_advisor_is_kept_when_its_critics_own_model_is_not_known(self, sandbox):
        answered = {"type": "advisor_message", "model": self._FABLE}
        transcript = self._transcript(sandbox, "a1", answered)
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g4", "bgp/q.ivy")
        _open("g4", {"session_id": "s-e2e"})
        for n in (1, 2, 3):
            out = TestEndToEndThroughTheHook()._run(
                sandbox,
                _agent_result(handback="VERDICT_SOUND"),
                description=f"G4 critic {n}",
                subagent_type=self._CRITIC,
                extra={"transcript_path": transcript},
            )
        assert "critic 3 (agent a1)'s model was not read" in out["systemMessage"]
        assert self._determination(protocol_dir)["ai_stamp"]["models"] == [self._FABLE]

    def test_without_a_session_id_no_transcript_is_taken_for_a_critics(self, sandbox):
        """The path would be the parent session's transcript, with its own advisor."""
        answered = {"type": "advisor_message", "model": self._FABLE}
        transcript = self._transcript(sandbox, "of-the-session", answered)
        folder = Path(transcript).parent / "s-e2e" / "subagents"
        (folder / "agent-of-the-session.jsonl").rename(transcript)
        protocol_dir = _seed_workflow(sandbox)
        _dispatched(protocol_dir, "g4", "bgp/q.ivy")
        owed_gates = importlib.import_module("lib.workflow_state.owed_gates")
        gate_records = importlib.import_module("lib.workflow_state.gate_records")
        entry = _entry("SOUND", "VERDICT_SOUND", model=self._SONNET, agent_id="a1")
        line = gate_records.write_gate_records(
            {"transcript_path": transcript},
            "g4",
            [entry] * 3,
            "SOUND",
            verdict_event_id="0" * 12,
            verdict_payload={"gate": "g4"},
            dispatch=owed_gates.bind_dispatch("g4", "s-e2e"),
        )
        assert "critic 1 (agent a1)'s transcript was not read (no agent id or" in line
        assert self._determination(protocol_dir)["ai_stamp"]["models"] == [self._SONNET]


class TestTheReasonBelongsToTheCountedVerdict:
    """The kept reason is the labelled text after the verdict that counts."""

    def _entry(self, sandbox, report):
        _open("g0", {"session_id": "s-e2e"})
        TestEndToEndThroughTheHook()._run(sandbox, _agent_result(handback=report))
        (entry,) = _tally_entries("g0")
        return entry

    @pytest.mark.parametrize(
        ("report", "reason"),
        [
            ("VERDICT_SOUND\n**JUSTIFICATION:** It holds.", "It holds."),
            ("VERDICT_SOUND\n\n**JUSTIFICATION**: It holds.", "It holds."),
            ("VERDICT_SOUND\n\n## JUSTIFICATION:\n\nIt holds.", "It holds."),
            (
                "VERDICT_SOUND\n\nJUSTIFICATION:\n- one\n- two\n\n"
                "Recommendation (only on UNSOUND):\n- none",
                "- one - two",
            ),
            ("VERDICT_SOUND\nJUSTIFICATION: It\nholds.\nFINDINGS:\n- #1", "It holds."),
            (
                "VERDICT_SOUND\nJUSTIFICATION: It\nholds.\n"
                "**CITATION_PASS**(it holds, x.ivy:9, \"it\")",
                "It holds.",
            ),
            (
                "VERDICT_SOUND\nJUSTIFICATION: It\n"
                "CITATION_PASS lines hold, so nothing fires.",
                "It CITATION_PASS lines hold, so nothing fires.",
            ),
            ("VERDICT_SOUND\nJUSTIFICATION: It holds.\nVERDICT_SOUND", "It holds."),
            ("```\nVERDICT_SOUND\nJUSTIFICATION: It holds.\n```", "It holds."),
            (
                "```text\nVERDICT_SOUND\nJUSTIFICATION: It\nholds.\n```\nI read it.",
                "It holds.",
            ),
            ("~~~\nVERDICT_SOUND\nJUSTIFICATION: So.\n  ~~~~ \nMore.", "So."),
            ("VERDICT_SOUND\nJUSTIFICATION: So:\n```ivy\nrequire x;\n```", "So:"),
            ("VERDICT_SOUND\nJUSTIFICATION:\n```\nIt holds.\n```\nMore.", "It holds."),
            ("VERDICT_ABSTAIN\nREASON: No file.", "No file."),
            # The label the corrected template prints, on an ABSTAIN.
            ("VERDICT_ABSTAIN\nJUSTIFICATION: No file.", "No file."),
            (
                "VERDICT_ABSTAIN\nJUSTIFICATION: Half read.\nREASON: No file.",
                "No file.",
            ),
            ("VERDICT_UNSOUND\nREASON: One.\n\nREASON: Two.", "One."),
            ("JUSTIFICATION: Before it.\n\nVERDICT_SOUND", None),
            ("VERDICT_SOUND\nReasoning:\n- it holds", None),
            ("VERDICT_SOUND\n> JUSTIFICATION: An earlier round's.", None),
            ("VERDICT_SOUND\nJUSTIFICATION:\n\nFINDINGS:\n- #1", None),
            (
                "VERDICT_UNSOUND\nJUSTIFICATION: Mine.\n\nRound 1 said:\n"
                "VERDICT_SOUND\nJUSTIFICATION: Theirs.",
                "Mine.",
            ),
            (
                "VERDICT_UNSOUND\n\nRound 1 said:\n"
                "VERDICT_SOUND\nJUSTIFICATION: Theirs.",
                None,
            ),
            (
                "VERDICT_UNSOUND, in short.\n\n"
                "VERDICT_UNSOUND\nJUSTIFICATION: Mine.",
                "Mine.",
            ),
            (
                "## Verdict: UNSOUND\n\nRound 1 said:\n"
                "VERDICT_SOUND\nJUSTIFICATION: Theirs.\n\n"
                'VERDICT_UNSOUND(#07, "no guard", "x.ivy:9")\nJUSTIFICATION: Mine.',
                "Mine.",
            ),
        ],
        ids=[
            "bold-label",
            "bold-word",
            "heading-label-alone",
            "evidence-list",
            "stops-at-the-findings",
            "stops-at-a-citation",
            "a-wrapped-line-is-no-citation",
            "stops-at-a-repeated-verdict",
            "stops-at-the-closing-fence",
            "takes-no-prose-after-the-fence",
            "stops-at-a-fence-of-tildes",
            "stops-at-an-opening-fence",
            "a-fenced-reason-under-the-label",
            "abstain",
            "abstain-under-the-other-label",
            "abstain-prefers-its-own-label",
            "the-first-of-the-other-label",
            "a-label-before-the-verdict-is-not-read",
            "another-label-is-not-read",
            "a-block-quote-is-not-read",
            "an-empty-label",
            "stops-at-a-verdict-that-disagrees",
            "never-takes-another-verdicts-reason",
            "an-agreeing-repeat-does-not-stop-it",
            "the-one-after-the-kept-line-comes-first",
        ],
    )
    def test_the_kept_reason(self, sandbox, report, reason):
        assert self._entry(sandbox, report)["reason"] == reason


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


def _as_cited(scope):
    """A place no file was found for: its subject keeps it as the critic wrote it."""
    return {"value": scope}


class TestFindingsAndReasons:
    def test_verdicts_of_reads_each_entry(self):
        entries = [_entry("SOUND"), _entry("UNREADABLE"), _entry("UNSOUND")]
        assert _mod().verdicts_of(entries) == ["SOUND", "UNREADABLE", "UNSOUND"]

    def test_distinct_findings_dedup_by_pattern_and_placed_scope(self):
        entries = [
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "a", "f.ivy:4")'),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "b", "f.ivy:4")'),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#212, "c", "F.ivy:4")'),
            _entry("SOUND", 'VERDICT_SOUND(#300, "ok", "g.ivy:1")'),
        ]
        findings = _mod().distinct_findings(entries, _as_cited)
        assert [(f.pattern, f.scope, f.reason) for f in findings] == [
            ("#212", "f.ivy:4", "a"),
            ("#212", "F.ivy:4", "c"),
        ]
        placed = _mod().distinct_findings(entries, lambda scope: _as_cited(scope.lower()))
        assert [tuple(f) for f in placed] == [
            ("#212", "f.ivy:4", "a", {"value": "f.ivy:4"})
        ]

    def test_an_unsound_reply_without_a_pattern_and_scope_is_no_finding(self):
        entries = [
            _entry("UNSOUND", "VERDICT: UNSOUND"),
            _entry("UNSOUND", 'VERDICT_UNSOUND(#02, "batch only")'),
            _entry("UNSOUND", None),
        ]
        assert _mod().distinct_findings(entries, _as_cited) == []

    def test_majority_reasons_in_return_order_with_not_given(self):
        entries = [
            _entry("UNSOUND", 'VERDICT_UNSOUND(#1, "first", "a:1")'),
            _entry("SOUND", 'VERDICT_SOUND(#2, "dissent", "a:2")'),
            _entry("UNSOUND", "VERDICT: UNSOUND"),
        ]
        assert _mod().majority_reasons(entries, "UNSOUND") == ["first", "not given"]
        assert _mod().majority_reasons(entries, "ABSTAIN") == []

    def test_the_labelled_reason_comes_before_the_inline_one(self):
        line = 'VERDICT_UNSOUND(#1, "inline", "a:1")'
        entries = [
            _entry("UNSOUND", line, reason="The paragraph."),
            _entry("UNSOUND", line, reason=None),
        ]
        reasons = _mod().majority_reasons(entries, "UNSOUND")
        assert reasons == ["The paragraph.", "inline"]
        findings = _mod().distinct_findings(entries, _as_cited)
        assert [f.reason for f in findings] == ["inline"]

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
