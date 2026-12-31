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
import sys
import threading
import time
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
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    drop_modules("lib.return_shape", "lib.workflow_state")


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

    @pytest.mark.parametrize(
        "text", ["The stub is `action send(x:t) = {}`.", "Done.\n\n```json\n{}\n```"]
    )
    def test_an_empty_object_is_no_object(self, text):
        """An Ivy stub's body parses as one, and an object with no key says nothing."""
        (violation,) = _mod().validate_specialist_return(text)
        assert "no JSON object" in violation

    @pytest.mark.parametrize(
        "text",
        [
            f"{json.dumps(_CONFORMING)}\n\nThe stub is `action send(x:t) = {{}}`.",
            f"```\n{{}}\n```\n\n```json\n{json.dumps(_CONFORMING)}\n```",
        ],
        ids=["bare", "fenced"],
    )
    def test_an_empty_object_does_not_hide_the_reports_own(self, text):
        assert _mod().validate_specialist_return(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            f'{{"x": 1}}\n\n{json.dumps(_CONFORMING)}',
            f'```json\n{json.dumps(_CONFORMING)}\n```\n\n{{"x": 1}}',
        ],
        ids=["last-bare-object", "fenced-before-bare"],
    )
    def test_the_reports_own_object_is_the_one_read(self, text):
        assert _mod().validate_specialist_return(text) == []

    @pytest.mark.parametrize("before", ["{ is never closed. ", "} closes nothing. "])
    def test_a_stray_brace_does_not_hide_the_object_after_it(self, before):
        text = f"This {before}{json.dumps(_CONFORMING)}"
        assert _mod().validate_specialist_return(text) == []

    @pytest.mark.parametrize(
        "claim",
        ["{ opens it.", "} ends it.", 'A \\ and a " and a }.', "```{}``` and }```"],
        ids=["open", "close", "escapes", "fence"],
    )
    @pytest.mark.parametrize("fence", ["", "```"])
    def test_a_brace_in_a_text_of_the_report_is_no_brace(self, claim, fence):
        report = dict(_CONFORMING, claim=claim)
        text = f"{fence}{json.dumps(report)}{fence}"
        assert _mod().extract_json_object(text) == report

    @pytest.mark.parametrize(
        "value", [{"x": 1}, [{"x": 1}], {"x": {"y": {}}}, [[], [1.5e3, None], {}]]
    )
    @pytest.mark.parametrize("after", ["", "\n\nThe set is {a, b}."])
    def test_the_whole_object_is_read_not_one_inside_it(self, value, after):
        report = {**_CONFORMING, "extra": value, "more": 1}
        text = f"Done. {json.dumps(report, indent=1)}{after}"
        assert _mod().extract_json_object(text) == report

    def test_an_object_inside_one_that_does_not_parse_is_read(self):
        text = '{"claim": "x", "a": {"b": {"c": 1}}, "d": {"e": 2}, }'
        assert _mod().extract_json_object(text) == {"e": 2}

    def test_a_brace_and_a_quote_that_are_never_closed_hide_no_report(self):
        """The report's own first mark ends the text that the stray one opened."""
        text = f'The body opens with {{" and then: {json.dumps(_CONFORMING)}'
        assert _mod().extract_json_object(text) == _CONFORMING

    def test_a_fence_that_is_never_closed_hides_no_fenced_report(self):
        text = f'```json\n{{cut\n\n```json\n{json.dumps(_CONFORMING)}\n```\n{{"x": 1}}'
        assert _mod().extract_json_object(text) == _CONFORMING

    @pytest.mark.parametrize(
        "block",
        ["\n{}", '\n{"cut": ', "ivy\nx = {}", "json\n[1]", "\n2 isolates PASS", "\n"],
        ids=["empty", "cut-off", "ivy", "array", "output", "nothing"],
    )
    @pytest.mark.parametrize("fence", ["```json", "```"])
    def test_a_fence_that_closes_a_block_opens_none(self, block, fence):
        """Else the bare object between two blocks reads as a fenced one."""
        fenced = f"{fence}\n{json.dumps(_CONFORMING)}\n```"
        text = f'```{block}\n```\n\n{{"x": 1}}\n\n{fenced}\n\n{{"y": 2}}'
        assert _mod().extract_json_object(text) == _CONFORMING

    def test_a_fence_may_be_longer_than_three_marks(self):
        text = f'````json\n{json.dumps(_CONFORMING)}\n````\n\n{{"x": 1}}'
        assert _mod().extract_json_object(text) == _CONFORMING

    def test_blank_lines_may_stand_before_the_fence_that_closes(self):
        text = f'```json\n{json.dumps(_CONFORMING)}\n\n \n```\n\n{{"x": 1}}'
        assert _mod().extract_json_object(text) == _CONFORMING

    @pytest.mark.parametrize(
        "text",
        [
            '{"x": [0, -0, 1e5, -0.5E-3, 1.25e+2, 12]}',
            '{"x": [NaN, Infinity, -Infinity, true, false, null]}',
            '{\r\n\t"x" :\r\n [ 1 , [ ] , { } ] ,\r\n "y" : { "z" : 1 }\r\n}',
            '{"\\u00e9\\ud83d\\n\\/\\"": "\u00e9 \x7f \u2028"}',
            '{"x": "a\nb"}',
            '{"x": "a\tb"}',
            '{"x": "\\q"}',
            '{"x": "\\u00g0"}',
            '{"x": 01}',
            '{"x": 1.}',
            '{"x": .5}',
            '{"x": +1}',
            '{"x": -NaN}',
            '{"x": True}',
            '{"x": 1,}',
            '{"x": [1,]}',
            '{"x" 1}',
            '{"x": 1 "y": 2}',
            '{x: 1}',
            '{"x":\u00a01}',
            '{"x": [1}',
        ],
    )
    def test_an_object_is_read_exactly_when_json_reads_it(self, text):
        """The reader finds an object by a grammar of its own."""
        try:
            read = json.dumps(json.loads(text))
        except ValueError:
            read = "null"
        assert json.dumps(_mod().extract_json_object(text)) == read
        assert _mod().lacks_object(text) is (read == "null")

    def test_an_object_that_only_the_parser_refuses_was_sent(self):
        """Its number has more digits than ``int`` takes from a text."""
        text = '{"x": %s}' % ("1" * 5_000)
        with pytest.raises(ValueError):
            json.loads(text)
        assert _mod().extract_json_object(f'{{"y": 2}} {text}') == {"y": 2}
        assert not _mod().lacks_object(text)

    @pytest.mark.parametrize("fence", ["", "```"])
    def test_an_object_nested_too_deep_was_sent_and_does_not_parse(
        self, fence, monkeypatch
    ):
        """How deep that is depends on the Python version, so the error is raised here."""
        loads = json.loads

        def refuse_the_deep_one(text):
            if text.startswith('{"deep"'):
                raise RecursionError
            return loads(text)

        monkeypatch.setattr(json, "loads", refuse_the_deep_one)
        text = f'{fence}{{"deep": {{"x": 1}}}}{fence}'
        (violation,) = _mod().validate_specialist_return(text)
        assert "no JSON object" in violation
        assert not _mod().lacks_object(text)
        assert _mod().extract_json_object(f'{{"y": 2}} {text}') == {"y": 2}

    @pytest.mark.parametrize(
        ("text", "lacks"),
        [
            ('{the "claim" holds', True),
            ('{the "claim" : holds', False),
            ('{the "claim"\n: holds', False),
        ],
    )
    def test_a_contract_key_starts_an_object_only_before_a_colon(self, text, lacks):
        assert _mod().lacks_object(text) is lacks

    @pytest.mark.parametrize(
        "opened",
        [
            "{",
            '{ "x ',
            "{ }{",
            '{"x":',
            '{"x":[{},',
            "```{",
            "```json\n",
            "```ivy\n{",
            "```\n",
            '"',
            '{"',
            '{"{":":",",":":",',
            '{"\\"',
            "{\n\n\n",
        ],
    )
    def test_the_read_does_not_slow_down_with_the_square_of_the_report(self, opened):
        """The hooks that read a report have five seconds for everything."""
        started = time.monotonic()
        _mod().lacks_object(opened * (200_000 // len(opened)))
        assert time.monotonic() - started < 2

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

    def test_a_run_that_leaves_a_gate_owed_says_so(self):
        payload = dict(_CONFORMING, gate_status="OWED")
        assert _mod().validate_specialist_return(json.dumps(payload)) == []

    def test_a_gate_status_nested_deep_is_one_violation(self):
        """Python 3.15 parses this depth, and ``repr`` raises on it."""
        deep = '{"x":' * 100_000 + "1" + "}" * 100_000
        report = json.dumps({**_CONFORMING, "gate_status": 0})
        text = report.replace('"gate_status": 0', f'"gate_status": {deep}')
        assert len(_mod().validate_specialist_return(text)) == 1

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
        text = f'VERDICT_{verdict}(#02, "reason", "x:1")\n\nJUSTIFICATION:\n- evidence'
        assert _mod().validate_critic_return(text) == []

    @pytest.mark.parametrize(
        "text", ["Verdict: UNSOUND", "| G4 | VERDICT_SOUND |", "- [x] VERDICT_ABSTAIN"]
    )
    def test_every_form_the_tally_counts_is_accepted(self, text):
        assert _mod().validate_critic_return(text) == []

    def test_a_quoted_verdict_alone_is_a_violation(self):
        """The tally reads none in it, so the row must say why."""
        (violation,) = _mod().validate_critic_return('They said "VERDICT_SOUND".')
        assert "a quoted one does not count" in violation

    @pytest.mark.parametrize(
        "line",
        [
            'as the plan says." Mine is VERDICT_SOUND.',
            'it holds!" Mine is VERDICT_SOUND.',
            'does it hold?" Mine is VERDICT_SOUND.',
            'it holds [2]" Mine is VERDICT_SOUND.',
            'it holds for {a, b}" Mine is VERDICT_SOUND.',
            'The plan escapes \\" once. Mine is VERDICT_SOUND.',
            'Mine is \\"VERDICT_SOUND.',
        ],
        ids=[
            "full-stop",
            "exclamation-mark",
            "question-mark",
            "square-bracket",
            "brace",
            "escaped",
            "escaped-against-the-verdict",
        ],
    )
    def test_a_mark_that_opens_no_quotation_hides_no_verdict(self, line):
        """It ends a quotation from the line above, or a backslash stands before it."""
        assert _mod().validate_critic_return(line) == []

    @pytest.mark.parametrize(
        "line",
        [
            '"VERDICT_SOUND" ',
            "'VERDICT_SOUND ",
            "[ ] VERDICT_SOUND ",
            "| VERDICT_SOUND ",
        ],
        ids=["quoted", "unclosed", "boxes", "cells"],
    )
    def test_the_read_does_not_slow_down_with_the_square_of_a_line(self, line):
        """The hook that reads the reply has five seconds for everything."""
        text = "a " + line * 40_000 if line[0] != "|" else line * 40_000
        started = time.monotonic()
        _mod().given_verdicts(text)
        assert time.monotonic() - started < 2

    def test_missing_verdict_is_a_violation(self):
        violations = _mod().validate_critic_return("The plan looks fine to me.")
        assert len(violations) == 1
        assert "VERDICT_" in violations[0]

    def test_empty_reply_is_not_a_violation(self):
        assert _mod().validate_critic_return("") == []


class TestReturnShapeHook:
    def _run(self, tmp_path, payload):
        env = {
            "CLAUDE_PLUGIN_ROOT": str(_PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
            "TMPDIR": str(tmp_path),
        }
        proc = run_hook_script(_HOOK, payload, env=env, timeout=10, raw=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout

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
        assert "PostToolUse:SendMessage for a resumption" in msg
        assert "conforms" not in msg
        assert "[ivy-return]" not in msg
        journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        if journal.exists():
            entries = yaml.safe_load(journal.read_text()) or []
            written = [e for e in entries if e.get("type") in ("error", "gate_verdict")]
            assert written == []


def _errors(protocol_dir):
    """The ``error`` rows of the journal, none when no journal was written."""
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    entries = yaml.safe_load(journal.read_text()) if journal.exists() else None
    return [e for e in entries or [] if e.get("type") == "error"]


class TestAHandedBackReplyIsReadAtSubagentStop:
    """A subagent that ends with ``SubagentHandback`` stops with no message.

    Hook-review ticket 48: on 2026-10-29 every hand-back stop of session
    6aa9f49b carried an empty ``last_assistant_message`` (``message_length``
    0), so §6.1 and §6.3 read "" and called the reply conforming. The report
    is that call's ``input.message`` in the subagent's own transcript,
    ``<dirname(transcript_path)>/<session_id>/subagents/agent-<agent_id>.jsonl``.
    """

    def _transcript(self, tmp_path, report, *, into_parent=False):
        """Write a transcript ending in a hand-back; return the parent's path.

        The hand-back goes into the subagent's own file, or with *into_parent*
        into the parent session's. A *report* of None leaves the hand-back out.
        """
        parent = tmp_path / "projects" / "slug" / "s1.jsonl"
        own = parent.parent / "s1" / "subagents" / "agent-a1.jsonl"
        target = parent if into_parent else own
        target.parent.mkdir(parents=True, exist_ok=True)
        handback = {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "SubagentHandback",
            "input": {"message": report},
        }
        result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}
        rows = [
            {"type": "user", "message": {"role": "user", "content": "<prompt>"}},
            {
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "Working."}]},
            },
            {"type": "assistant", "message": {"content": [handback]}},
            {"type": "user", "message": {"content": [result]}},
            {"type": "attachment", "attachment": {"type": "hook_success"}},
        ]
        if report is None:
            del rows[2:4]
        target.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return str(parent)

    def _stop(
        self,
        tmp_path,
        agent_type,
        transcript_path,
        *,
        session_id="s1",
        message="",
        **fields,
    ):
        """Run the SubagentStop hook on a stop; return its line.

        The stop carries *message*, empty as on a hand-back stop unless given.
        A *session_id* of None leaves the field out of the payload; *fields*
        are added to it.
        """
        payload = {
            "session_id": session_id,
            "agent_id": "a1",
            "agent_type": agent_type,
            "transcript_path": transcript_path,
            "last_assistant_message": message,
            **fields,
        }
        if session_id is None:
            del payload["session_id"]
        out = TestReturnShapeHook()._run(tmp_path, payload)
        return json.loads(out)["systemMessage"]

    @pytest.mark.parametrize(
        ("agent_type", "report", "section"),
        [
            (
                "panther-ivy-plugin:ivy-refiner-agent",
                "Everything passed, no issues found.",
                "§6.1",
            ),
            (
                "panther-ivy-plugin:ivy-readback-auditor",
                f"{_CONFORMING['claim']} VERDICT_SOUND",
                "§6.3",
            ),
        ],
        ids=["specialist", "auditor"],
    )
    def test_a_non_conforming_hand_back_is_a_violation(
        self, tmp_path, agent_type, report, section
    ):
        """An empty-message stop is judged on the report it handed back."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        out = self._stop(tmp_path, agent_type, self._transcript(tmp_path, report))

        assert "[ivy-return]" in out
        assert f"violates contract {section}" in out
        journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        entries = yaml.safe_load(journal.read_text()) or []
        (error,) = [e for e in entries if e.get("type") == "error"]
        assert error["payload"]["contract_section"] == section

    def test_a_conforming_hand_back_conforms(self, tmp_path):
        """A §6.1 JSON hand-back is read and conforms.

        The same stop with that call gone from the transcript does not say so:
        "conforms" comes from the report, not from the empty message.
        """
        agent = "panther-ivy-plugin:ivy-refiner-agent"
        transcript = self._transcript(tmp_path, json.dumps(_CONFORMING))
        assert "reply conforms to §6.1" in self._stop(tmp_path, agent, transcript)

        self._transcript(tmp_path, None)
        assert "conforms" not in self._stop(tmp_path, agent, transcript)

    @pytest.mark.parametrize(
        ("agent", "section"),
        [("ivy-refiner-agent", "§6.1"), ("ivy-readback-auditor", "§6.3")],
    )
    def test_with_no_subagent_transcript_the_line_says_no_hand_back_was_found(
        self, tmp_path, agent, section
    ):
        """184 of 503 archived stops carry no message; that is no violation.

        It is no conforming reply either: the line names what was not found and
        the transcript that was tried.
        """
        parent = tmp_path / "projects" / "slug" / "s1.jsonl"
        out = self._stop(tmp_path, f"panther-ivy-plugin:{agent}", str(parent))
        own = parent.parent / "s1" / "subagents" / "agent-a1.jsonl"
        assert out == (
            f"[ivy-noop] {agent} reply not read against {section}: its stop carries "
            f"no message and no hand-back was found ({own}: FileNotFoundError)"
        )

    def test_an_auditors_rendering_conforms(self, tmp_path):
        """The auditor's hand-back is held to §6.3, which asks for no JSON."""
        out = self._stop(
            tmp_path,
            "panther-ivy-plugin:ivy-readback-auditor",
            self._transcript(tmp_path, _A_REAL_RENDERING),
        )
        assert "ivy-readback-auditor reply conforms to §6.3" in out

    def test_a_transcript_tail_with_no_hand_back_says_so(self, tmp_path):
        """A transcript that is read and holds no ``SubagentHandback`` call."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        out = self._stop(
            tmp_path,
            "panther-ivy-plugin:ivy-refiner-agent",
            self._transcript(tmp_path, None),
        )
        assert "no hand-back was found (no SubagentHandback call in the last" in out
        assert "agent-a1.jsonl" in out
        assert "conforms" not in out
        assert _errors(protocol_dir) == []

    def test_a_hand_back_that_holds_no_text_says_so(self, tmp_path):
        """The call was found, so the line does not say none was."""
        out = self._stop(
            tmp_path,
            "panther-ivy-plugin:ivy-refiner-agent",
            self._transcript(tmp_path, "  "),
        )
        assert "its hand-back holds no text" in out
        assert "conforms" not in out

    def test_with_no_session_id_the_parents_hand_back_is_not_read(self, tmp_path):
        """A stop naming no session id is not read from the parent's transcript.

        Without both ids ``transcript_file`` names ``transcript_path``, the
        parent session's file, and a hand-back there is not this subagent's.
        """
        parent = self._transcript(tmp_path, "Everything passed.", into_parent=True)
        out = self._stop(
            tmp_path,
            "panther-ivy-plugin:ivy-refiner-agent",
            parent,
            session_id=None,
        )
        assert "no hand-back was found (the stop names no agent or no session)" in out
        assert "[ivy-return]" not in out


class TestAStopTheRuntimeSendsBackIsReadAtTheNextOne:
    """An agent that stops on plain text can be sent back to hand its report over.

    The runtime then writes a row of its own into the agent's transcript, just
    before the stop's hooks start, and the agent stops a second time after its
    ``SubagentHandback`` call. The rows below are the shape those transcripts
    record.
    """

    _AGENT = "panther-ivy-plugin:ivy-refiner-agent"
    _PROSE = "Everything passed, no issues found."
    _DEMAND = (
        "[handback-send-enforce] Your report has not been delivered. Call "
        "SubagentHandback({message: <your full report>}) now; the call ends your run."
    )

    def _text(self, text):
        return {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": text}]},
        }

    def _demand(self, **over):
        content = {"role": "user", "content": self._DEMAND}
        return {"type": "user", "isMeta": True, "message": content, **over}

    def _hand_back(self, report):
        block = {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "SubagentHandback",
            "input": {"message": report},
        }
        return {"type": "assistant", "message": {"content": [block]}}

    def _append(self, tmp_path, *rows, folder=""):
        """Append *rows* to the subagent's transcript; return the parent's path.

        *folder* is where under ``subagents/`` the transcript lies.
        """
        parent = tmp_path / "projects" / "slug" / "s1.jsonl"
        own = parent.parent / "s1" / "subagents" / folder / "agent-a1.jsonl"
        own.parent.mkdir(parents=True, exist_ok=True)
        with own.open("a") as f:
            f.writelines(json.dumps(row) + "\n" for row in rows)
        return str(parent)

    def _stop(self, tmp_path, transcript, message="", **fields):
        return TestAHandedBackReplyIsReadAtSubagentStop()._stop(
            tmp_path, self._AGENT, transcript, message=message, **fields
        )

    def test_two_stops_of_one_return_journal_one_violation(self, tmp_path):
        """The first stop records nothing; the stop after the hand-back is read."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        rows = (self._text(self._PROSE), self._demand())
        transcript = self._append(tmp_path, *rows)

        first = self._stop(tmp_path, transcript, self._PROSE)
        assert first == (
            "[ivy-noop] ivy-refiner-agent reply not read against §6.1: it stopped "
            "on plain text and its hand-back is pending; the next stop is read"
        )
        assert _errors(protocol_dir) == []

        self._append(tmp_path, self._hand_back(self._PROSE))
        assert "violates contract §6.1" in self._stop(tmp_path, transcript)
        assert len(_errors(protocol_dir)) == 1

    def test_the_transcript_the_stop_names_is_the_one_read(self, tmp_path):
        """A workflow's agent keeps its transcript in the workflow's subfolder.

        A path built from the session and the agent misses it, so the text
        that is sent back would be journalled and its hand-back not found.
        """
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        folder = "workflows/wf_1"
        rows = (self._text(self._PROSE), self._demand())
        parent = self._append(tmp_path, *rows, folder=folder)
        own = Path(parent).parent / "s1" / "subagents" / folder / "agent-a1.jsonl"
        named = {"agent_transcript_path": str(own)}

        first = self._stop(tmp_path, parent, self._PROSE, **named)
        assert "its hand-back is pending" in first
        assert _errors(protocol_dir) == []

        self._append(tmp_path, self._hand_back(self._PROSE), folder=folder)
        second = self._stop(tmp_path, parent, **named)
        assert "violates contract §6.1" in second
        assert len(_errors(protocol_dir)) == 1

    def test_a_text_whose_transcript_cannot_be_read_is_read(self, tmp_path):
        """Nothing shows that another stop follows, so this one is judged."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        missing = str(tmp_path / "projects" / "slug" / "s1.jsonl")
        out = self._stop(tmp_path, missing, self._PROSE)

        assert "violates contract §6.1" in out
        assert len(_errors(protocol_dir)) == 1

    def test_the_last_hand_back_is_the_return(self, tmp_path):
        """A resumed specialist hands back again; the first report was read then."""
        transcript = self._append(
            tmp_path,
            self._hand_back(self._PROSE),
            self._text("Resumed."),
            self._hand_back(json.dumps(_CONFORMING)),
        )
        assert "reply conforms to §6.1" in self._stop(tmp_path, transcript)

    def test_white_space_around_the_text_does_not_hide_the_demand(self, tmp_path):
        """The stop's message is the row's text trimmed, or the other way round."""
        rows = (self._text(f"{self._PROSE}\n"), self._demand())
        transcript = self._append(tmp_path, *rows)
        for message in (self._PROSE, f"\n{self._PROSE}"):
            out = self._stop(tmp_path, transcript, message)
            assert "its hand-back is pending" in out

    def test_a_hand_back_that_conforms_leaves_no_violation(self, tmp_path):
        """The text of the first stop was not the return, so it is no violation."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        rows = (self._text(self._PROSE), self._demand())
        transcript = self._append(tmp_path, *rows)
        self._stop(tmp_path, transcript, self._PROSE)
        self._append(tmp_path, self._hand_back(json.dumps(_CONFORMING)))

        assert "reply conforms to §6.1" in self._stop(tmp_path, transcript)
        assert _errors(protocol_dir) == []

    def test_a_demand_written_after_the_hook_started_is_waited_for(self, tmp_path):
        """The runtime writes its row to disk about a tenth of a second late."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        transcript = self._append(tmp_path, self._text(self._PROSE))
        late = threading.Timer(0.5, self._append, (tmp_path, self._demand()))
        late.start()
        out = self._stop(tmp_path, transcript, self._PROSE)
        late.join()

        assert "its hand-back is pending" in out
        assert _errors(protocol_dir) == []

    def test_a_stop_the_runtime_lets_through_is_read(self, tmp_path):
        """No later stop reports a final text's violation, so this one does.

        Its hand-backs failed: the runtime's earlier demand stands above the
        last call, and it does not ask again.
        """
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        transcript = self._append(
            tmp_path,
            self._text("Done."),
            self._demand(),
            self._hand_back(self._PROSE),
            self._text(self._PROSE),
        )
        out = self._stop(tmp_path, transcript, self._PROSE)

        assert "violates contract §6.1" in out
        assert len(_errors(protocol_dir)) == 1

    def test_an_older_demand_does_not_defer_a_stop_whose_text_is_not_on_disk(
        self, tmp_path
    ):
        """The transcript can lag the stop: its last rows are the stop's before."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        rows = (self._text("Done."), self._demand())
        out = self._stop(tmp_path, self._append(tmp_path, *rows), self._PROSE)

        assert "violates contract §6.1" in out
        assert len(_errors(protocol_dir)) == 1

    def test_only_the_runtimes_own_row_is_a_demand(self, tmp_path):
        """The same words in a row the runtime did not write defer nothing."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        rows = (self._text(self._PROSE), self._demand(isMeta=False))
        out = self._stop(tmp_path, self._append(tmp_path, *rows), self._PROSE)

        assert "violates contract §6.1" in out
        assert len(_errors(protocol_dir)) == 1

    def test_a_row_that_only_quotes_a_demand_is_none(self, tmp_path):
        """The runtime's demand starts its row."""
        protocol_dir = TestReturnShapeHook()._seed_workflow(tmp_path)
        quoted = {"role": "user", "content": f"A hook said: {self._DEMAND}"}
        rows = (self._text(self._PROSE), self._demand(message=quoted))
        out = self._stop(tmp_path, self._append(tmp_path, *rows), self._PROSE)

        assert "violates contract §6.1" in out
        assert len(_errors(protocol_dir)) == 1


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
