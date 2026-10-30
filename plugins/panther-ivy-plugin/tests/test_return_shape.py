"""Tests for reading a plugin agent's reply back against contract §6.

The contract declared its return shapes and nothing checked a reply against
them, so a non-conforming return was indistinguishable from a conforming one
until the orchestrator later failed to chain a dispatch.

Three shapes across ten agent files, not the "two shapes, nine files" this
docstring claimed until 2026-09-10: §6.1 (specialist JSON), §6.2 (critic
`VERDICT_*`) and §6.3 (the blind read-back auditor's prose). The third inverts
the question the other two ask -- §6.3 asserts that forbidden fields are
**absent** rather than that required ones are present, because the auditor's
failure mode is acquiring a verdict, not omitting a field.
"""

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

_CONFORMING = {
    "claim": "Verified bgp_connection.ivy; 2 isolates PASS.",
    "evidence_paths": ["protocol-testing/bgp/bgp_stack/bgp_connection.ivy:45"],
    "gate_status": "SOUND",
    "next_dispatch_hint": None,
    "tool_invocations": 3,
}


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    sys.modules.pop("lib.return_shape", None)
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    for name in list(sys.modules):
        if name == "lib.workflow_state" or name.startswith("lib.workflow_state."):
            del sys.modules[name]


def _mod():
    return importlib.import_module("lib.return_shape")


class TestSpecialistReturn:
    def test_conforming_reply_has_no_violations(self):
        assert _mod().validate_specialist_return(json.dumps(_CONFORMING)) == []

    def test_json_inside_prose_is_accepted(self):
        """Agents narrate before answering; framing is not the contract."""
        text = f"Here is my report.\n\n{json.dumps(_CONFORMING)}\n\nLet me know."
        assert _mod().validate_specialist_return(text) == []

    def test_fenced_json_is_accepted(self):
        text = f"Result:\n\n```json\n{json.dumps(_CONFORMING)}\n```\n"
        assert _mod().validate_specialist_return(text) == []

    def test_prose_only_reply_is_a_violation(self):
        violations = _mod().validate_specialist_return(
            "I verified the file and everything passed."
        )
        assert len(violations) == 1
        assert "no JSON object" in violations[0]

    def test_missing_keys_are_named(self):
        payload = dict(_CONFORMING)
        del payload["next_dispatch_hint"]
        del payload["tool_invocations"]
        violations = _mod().validate_specialist_return(json.dumps(payload))
        assert any(
            "next_dispatch_hint" in v and "tool_invocations" in v for v in violations
        )

    def test_invented_gate_status_is_rejected(self):
        payload = dict(_CONFORMING, gate_status="PASS")
        violations = _mod().validate_specialist_return(json.dumps(payload))
        assert any("gate_status" in v for v in violations)

    def test_evidence_paths_cap_is_enforced(self):
        payload = dict(_CONFORMING, evidence_paths=[f"f{i}.ivy:1" for i in range(7)])
        violations = _mod().validate_specialist_return(json.dumps(payload))
        assert any("caps it at 6" in v for v in violations)

    def test_bool_is_not_an_integer_tool_count(self):
        """Bool subclasses int, so a naive isinstance check would pass True."""
        payload = dict(_CONFORMING, tool_invocations=True)
        violations = _mod().validate_specialist_return(json.dumps(payload))
        assert any("tool_invocations" in v for v in violations)

    def test_word_cap_is_enforced(self):
        payload = dict(_CONFORMING, claim="word " * 900)
        violations = _mod().validate_specialist_return(json.dumps(payload))
        assert any("caps it at 800" in v for v in violations)

    def test_empty_reply_is_not_a_violation(self):
        """184 of 503 archived SubagentStop records carry no message."""
        assert _mod().validate_specialist_return("") == []
        assert _mod().validate_specialist_return("   \n ") == []


class TestCriticReturn:
    @pytest.mark.parametrize("verdict", ["SOUND", "UNSOUND", "ABSTAIN"])
    def test_verdict_token_accepted(self, verdict):
        text = f'VERDICT_{verdict}(#02, "reason", "scope")\n\nReasoning:\n- evidence'
        assert _mod().validate_critic_return(text) == []

    def test_missing_verdict_is_a_violation(self):
        violations = _mod().validate_critic_return("The plan looks fine to me.")
        assert len(violations) == 1
        assert "VERDICT_" in violations[0]

    def test_empty_reply_is_not_a_violation(self):
        assert _mod().validate_critic_return("") == []


class TestReturnShapeHook:
    def _run(self, tmp_path, payload):
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(_PLUGIN_ROOT)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
        env["TMPDIR"] = str(tmp_path)
        result = subprocess.run(
            [sys.executable, _HOOK],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    def _seed_workflow(self, tmp_path):
        protocol_dir = tmp_path / "protocol-testing"
        protocol_dir.mkdir(exist_ok=True)
        mod = importlib.import_module("lib.workflow_state")
        seed_active_workflow(str(protocol_dir), "refine", "compile")
        # The payloads say "s1": a writer files by the flag its session owns
        # (journal map ticket 16). This home is the protocol-testing root,
        # i.e. the plugin home, which the finder now sees.
        mod.stamp_workflow_session(str(protocol_dir), "s1")
        return protocol_dir

    def test_conforming_specialist_reply_is_a_noop(self, tmp_path):
        out = self._run(
            tmp_path,
            {
                "session_id": "s1",
                "agent_id": "a1",
                "agent_type": "panther-ivy-plugin:ivy-refiner-agent",
                "last_assistant_message": json.dumps(_CONFORMING),
            },
        )
        assert "conforms" in out

    def test_violation_is_reported_and_journalled(self, tmp_path):
        protocol_dir = self._seed_workflow(tmp_path)
        out = self._run(
            tmp_path,
            {
                "session_id": "s1",
                "agent_id": "a1",
                "agent_type": "panther-ivy-plugin:ivy-refiner-agent",
                "last_assistant_message": "Everything passed, no issues found.",
            },
        )
        assert "[ivy-return]" in out

        journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        entries = yaml.safe_load(journal.read_text())
        # The stored key is `type`. `event_type` is the MCP tool's *parameter*
        # name for the same thing, and reaching for it here silently matched
        # nothing while the entry was in fact written correctly.
        errors = [e for e in entries if e.get("type") == "error"]
        patterns = [e.get("payload", {}).get("pattern") for e in errors]
        assert "return_shape_violation" in patterns

        # The session id is an ENVELOPE key, not a payload field (journal map
        # tickets 02 -> 14). A hook writer fills it from its own payload, so
        # this row must carry the id this dispatch was given -- and must not
        # carry a second copy inside the payload, which is where the four
        # `gate_handlers.py` sites and the G4 writer used to put it. A pin,
        # not a fix: the writer already does both, and nothing read it back.
        entry = next(
            e for e in errors if e["payload"].get("pattern") == "return_shape_violation"
        )
        assert entry["session_id"] == "s1"
        assert "session_id" not in entry["payload"]

    def test_agent_without_a_contract_is_a_noop(self, tmp_path):
        """Explore and general-purpose declare no return shape.

        The stop carries the bare type; the entry its dispatch left, filed
        under the type itself, is what says the value is not a label.
        """
        registry = tmp_path / "observability" / "sessions" / "s1" / "agent-dispatch"
        registry.mkdir(parents=True)
        (registry / "Explore").write_text("Explore")

        out = self._run(
            tmp_path,
            {
                "session_id": "s1",
                "agent_id": "a1",
                "agent_type": "Explore",
                "last_assistant_message": "Found it in three files.",
            },
        )
        assert json.loads(out)["systemMessage"] == (
            "[ivy-noop] no return contract for non-plugin agent (Explore)"
        )

    def test_a_type_claude_code_ships_with_no_entry_is_not_called_non_plugin(
        self, tmp_path
    ):
        """With no entry the line names the value and says none exists."""
        message = self._stop(tmp_path, "Explore", "a0123456789abcdef")

        assert message == (
            "[ivy-noop] no return contract for agent_type='Explore' "
            "(no dispatch-registry entry)"
        )

    def test_a_named_specialists_reply_is_read_against_its_recorded_type(
        self, tmp_path
    ):
        """A stop carries a named dispatch's label; the type is in the registry.

        The payload is the shape the session event log records for the stop
        of a dispatch made under a name: the label in ``agent_type``, an agent
        id built on that label, and the type nowhere. The type is seeded where
        the dispatch hook files it, so the reply is read against the contract
        of the specialist that was dispatched.
        """
        registry = tmp_path / "observability" / "sessions" / "s1" / "agent-dispatch"
        registry.mkdir(parents=True)
        (registry / "verify-sweep").write_text("panther-ivy-plugin:ivy-refiner-agent")

        out = self._run(
            tmp_path,
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s1",
                "agent_id": "averify-sweep-0123456789abcdef",
                "agent_type": "verify-sweep",
                "stop_hook_active": False,
                "last_assistant_message": json.dumps(_CONFORMING),
            },
        )

        message = json.loads(out)["systemMessage"]
        assert "ivy-refiner-agent reply conforms to §6.1" in message

    def _stop(self, tmp_path, agent_type, agent_id):
        """Run the hook on a stop in the shape the session event log records."""
        out = self._run(
            tmp_path,
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s1",
                "agent_id": agent_id,
                "agent_type": agent_type,
                "stop_hook_active": False,
                "last_assistant_message": "ok",
            },
        )
        return json.loads(out)["systemMessage"]

    def test_the_noop_names_the_type_a_label_resolved_to(self, tmp_path):
        """A dispatch under a name stops under that name; the line gives both."""
        registry = tmp_path / "observability" / "sessions" / "s1" / "agent-dispatch"
        registry.mkdir(parents=True)
        (registry / "row-probe").write_text("claude-code-guide")

        message = self._stop(tmp_path, "row-probe", "arow-probe-0123456789abcdef")

        assert message == (
            "[ivy-noop] no return contract for non-plugin agent "
            "(claude-code-guide, dispatched as 'row-probe')"
        )

    def test_the_noop_does_not_call_a_type_found_under_its_own_name_a_label(
        self, tmp_path
    ):
        """A dispatch without a name is filed under its type, and stops under it.

        The entry gives back the value the stop carried, so nothing was
        dispatched "as" anything: the line names the type once.
        """
        registry = tmp_path / "observability" / "sessions" / "s1" / "agent-dispatch"
        registry.mkdir(parents=True)
        (registry / "claude-code-guide").write_text("claude-code-guide")

        message = self._stop(tmp_path, "claude-code-guide", "a0123456789abcdef")

        assert message == (
            "[ivy-noop] no return contract for non-plugin agent (claude-code-guide)"
        )

    def test_the_noop_names_another_plugins_type_with_no_entry(self, tmp_path):
        """A value that holds a colon is a type; the registry is not asked."""
        message = self._stop(
            tmp_path, "feature-dev:code-explorer", "a0123456789abcdef"
        )

        assert message == (
            "[ivy-noop] no return contract for non-plugin agent "
            "(feature-dev:code-explorer)"
        )

    def test_the_noop_names_a_workflow_tool_agent(self, tmp_path):
        message = self._stop(tmp_path, "workflow-subagent", "a0123456789abcdef")

        assert message == (
            "[ivy-noop] no return contract for non-plugin agent (workflow-subagent)"
        )

    def test_the_noop_says_a_value_has_no_registry_entry(self, tmp_path):
        """With no entry the hook knows the value and nothing about its agent.

        A stop under ``fork`` with an agent id, in a session whose registry
        holds nothing for that value: no dispatch filed it. The line says
        that, and does not call the value a name.
        """
        message = self._stop(tmp_path, "fork", "a0123456789abcdef")

        assert message == (
            "[ivy-noop] no return contract for agent_type='fork' "
            "(no dispatch-registry entry)"
        )

    def test_the_noop_says_a_stop_carried_no_type(self, tmp_path):
        message = self._stop(tmp_path, "", "a0123456789abcdef")

        assert message == "[ivy-noop] no return contract (no agent type carried)"

    @pytest.mark.parametrize(
        "message",
        [
            "The plan seems reasonable.",
            'VERDICT_SOUND(#01, "ok", "plan")',
            # The empty reply is the one that used to be reported as
            # "conforms to §6.2" and then stall the gate (ticket 27, fact 3).
            "",
        ],
    )
    def test_a_critic_reply_is_not_read_at_subagent_stop(self, tmp_path, message):
        """Ticket 27, R2: the critic count moved to PostToolUse:Agent.

        One hook reads a critic reply. At SubagentStop the critic branch is a
        noop that says where the count now happens -- never a conformance
        claim, never an ``[ivy-return]`` violation, never a tally.
        """
        protocol_dir = self._seed_workflow(tmp_path)
        out = self._run(
            tmp_path,
            {
                "session_id": "s1",
                "agent_id": "a1",
                "agent_type": "panther-ivy-plugin:g-plan-critic",
                "last_assistant_message": message,
            },
        )
        msg = json.loads(out)["systemMessage"]
        assert msg.startswith("[ivy-noop]")
        assert "PostToolUse:Agent" in msg
        assert "conforms" not in msg
        assert "[ivy-return]" not in msg
        journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        if journal.exists():
            entries = yaml.safe_load(journal.read_text()) or []
            written = [e for e in entries if e.get("type") in ("error", "gate_verdict")]
            assert written == []


# --- §6.3: the blind read-back auditor -------------------------------------
#
# The auditor renders what a predicate literally asserts, having never seen the
# requirement that predicate implements. So the check inverts: §6.1 and §6.2 ask
# whether the required parts are present, §6.3 asks whether forbidden ones crept
# in. The user's 2026-09-09 ruling was explicit that the test must assert their
# *absence* -- otherwise the next session adds a confidence field from habit and
# the auditor quietly becomes a fourth critic.

_A_REAL_RENDERING = (
    "Under the `require` construct, the assertion states that for every value "
    "of the universally quantified variable `X`, if `p(X)` holds then `q(X)` "
    "holds; the hypothesis is `p(X)` and the conclusion is `q(X)`. The "
    "quantifier ranges over every element of the sort, including the case "
    "where no `X` satisfies `p`, in which the assertion is vacuously true."
)


class TestAuditorReturnShape:
    def test_a_plain_rendering_conforms(self):
        mod = importlib.import_module("lib.return_shape")
        assert mod.validate_auditor_return(_A_REAL_RENDERING) == []

    def test_an_empty_reply_is_not_a_violation(self):
        """Matches §6.1/§6.2: absence is not failure."""
        mod = importlib.import_module("lib.return_shape")
        assert mod.validate_auditor_return("") == []
        assert mod.validate_auditor_return("   \n  ") == []

    def test_a_verdict_token_is_forbidden(self):
        mod = importlib.import_module("lib.return_shape")
        violations = mod.validate_auditor_return(
            _A_REAL_RENDERING + '\n\nVERDICT_SOUND(#01, "faithful", "x:1")'
        )
        assert any("VERDICT_*" in v for v in violations), violations

    @pytest.mark.parametrize(
        "tail",
        [
            "Confidence: high",
            "confidence = 0.8",
            "I report this with high confidence.",
            "Confidence score: medium",
        ],
    )
    def test_a_confidence_score_is_forbidden(self, tail):
        mod = importlib.import_module("lib.return_shape")
        violations = mod.validate_auditor_return(f"{_A_REAL_RENDERING}\n\n{tail}")
        assert any("confidence score" in v for v in violations), violations

    def test_prose_about_the_predicate_is_not_mistaken_for_a_score(self):
        """The pattern must not fire on the auditor's actual subject matter.

        A rendering describes logical structure, and a validator loose enough to
        match any occurrence of the word would fire on compliant replies -- which
        is how a report-only check turns into noise everyone learns to ignore.
        """
        mod = importlib.import_module("lib.return_shape")
        text = (
            "The predicate places no constraint on `c`, so nothing in it "
            "expresses any degree of certainty about that variable's value."
        )
        assert mod.validate_auditor_return(text) == []

    def test_gate_status_is_forbidden(self):
        mod = importlib.import_module("lib.return_shape")
        violations = mod.validate_auditor_return(
            _A_REAL_RENDERING + '\n\n{"gate_status": "SOUND"}'
        )
        assert any("gate_status" in v for v in violations), violations

    def test_all_three_forbidden_fields_are_reported_together(self):
        """One violation per forbidden field, not a bail-out on the first.

        A reader fixing an auditor's output should see everything wrong with it
        in one pass, the same way the §6.1 validator accumulates.
        """
        mod = importlib.import_module("lib.return_shape")
        violations = mod.validate_auditor_return(
            _A_REAL_RENDERING
            + '\n\nVERDICT_ABSTAIN\nConfidence: low\n{"gate_status": "ABSTAIN"}'
        )
        assert len(violations) == 3, violations

    def test_the_auditor_has_no_word_cap(self):
        """§6.1 caps at 800 words; §6.3 deliberately does not.

        The auditor's own prompt says to go longer when a predicate needs it --
        several conjuncts plus a quantifier range plus a construct note plus a
        vacuity note do not compress into five sentences. Applying §6.1's cap
        here would penalise exactly the thoroughness the shape asks for.
        """
        mod = importlib.import_module("lib.return_shape")
        long_rendering = " ".join(["word"] * 1500)
        assert mod.validate_auditor_return(long_rendering) == []


class TestAuditorIsRoutedToItsOwnBranch:
    """`classify()` must give the auditor its own kind, and the hook must use it.

    Without the `auditor` branch in `record/return-shape.py`, `identity.kind`
    falls to the `else` and emits "no return contract for auditor agent" -- the
    validator above would be correct, tested, and never invoked. That failure is
    silent, which is why it gets a test of its own rather than being assumed
    from the validator's own passing tests.
    """

    def test_classify_gives_the_auditor_its_own_kind(self):
        mod = importlib.import_module("lib.hook_utils")
        identity = mod.classify_type("panther-ivy-plugin:ivy-readback-auditor")
        assert identity.kind == "auditor", identity

    def test_the_auditor_is_never_classified_as_a_critic(self):
        """A critic classification would feed it into the gate tally.

        `_tally_critic_verdict` runs only on `kind == "critic"`. An auditor
        reaching it with a stray VERDICT_* token would be counted as a vote in
        whichever fan-out happened to be open -- corrupting a real gate's tally
        with a reply from an agent that takes no part in any vote.
        """
        mod = importlib.import_module("lib.hook_utils")
        identity = mod.classify_type("panther-ivy-plugin:ivy-readback-auditor")
        assert identity.kind != "critic"
