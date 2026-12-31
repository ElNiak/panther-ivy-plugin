"""A specialist's report with no JSON object is sent back once, and only once.

Two hooks do it and share one mark per agent, the side-state slot
``REPORT_ASKED``. ``pretooluse/report-object.py`` refuses the
``SubagentHandback`` call that would deliver the report.
``record/return-shape.py`` gives one more turn, at SubagentStop, to a
specialist that ended on plain text. Whatever is missing or odd in the hook's
input lets the report through. A mark that holds no text is no mark.

No payload of a ``SubagentHandback`` call was recorded when these cases were
written, so its shape here is inferred: ``agent_id`` and ``agent_type`` as the
other PreToolUse hooks read them of a subagent's call, and ``tool_input`` with
the ``message`` the call has in a subagent's transcript.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow
from tests._shared_helpers import (
    iter_hook_entries,
    load_hooks_json,
    script_path_from_command,
)

from lib.transcript_tail import HAND_BACK_TOOL  # noqa: E402

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
HAND_BACK_HOOK = SCRIPTS / "pretooluse" / "report-object.py"
STOP_HOOK = SCRIPTS / "record" / "return-shape.py"

SPECIALISTS = (
    "ivy-refiner-agent",
    "ivy-experimenter-agent",
    "ivy-builder-agent",
    "ivy-reviewer-agent",
    "ivy-triage-agent",
    "ivy-meta-agent",
)
KEYS = (
    "claim",
    "evidence_paths",
    "gate_status",
    "next_dispatch_hint",
    "tool_invocations",
)
REFINER = "panther-ivy-plugin:ivy-refiner-agent"
PROSE = "Everything passed, no issues found."
#: Prose that quotes an Ivy stub, whose empty body parses as a JSON object.
STUB = "Fixed it:\n\n```ivy\naction send(x:t) = {}\n```\n\nAll isolates pass."
OBJECT = json.dumps(
    {
        "claim": "Verified the isolate.",
        "evidence_paths": ["protocol-testing/x.ivy:1"],
        "gate_status": "SOUND",
        "next_dispatch_hint": None,
        "tool_invocations": 3,
    }
)


@pytest.fixture
def slot_folder(tmp_path: Path) -> Path:
    """Where the marks of session ``s1`` are kept."""
    return tmp_path / "obs" / "sessions" / "s1" / "report-asked"


@pytest.fixture
def run(run_hook, tmp_path: Path):
    """Run one of the two hooks on a payload, everything it writes in *tmp_path*."""

    def _run(script: Path, payload: dict) -> dict:
        env = {
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
            "TMPDIR": str(tmp_path),
        }
        return run_hook(script, payload, env=env, cwd=tmp_path)

    return _run


@pytest.fixture
def hand_back(run):
    """Call the hand-back hook on a report; a field given as None is left out."""

    def _hand_back(message: object = PROSE, **fields: object) -> dict:
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "agent_id": "a1",
            "agent_type": REFINER,
            "tool_name": "SubagentHandback",
            "tool_use_id": "toolu_1",
            "tool_input": {"message": message},
            **fields,
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        return run(HAND_BACK_HOOK, payload)

    return _hand_back


@pytest.fixture
def stop(run):
    """Call the stop hook on a first stop on plain text; None leaves a field out."""

    def _stop(message: str = PROSE, **fields: object) -> dict:
        payload = {
            "hook_event_name": "SubagentStop",
            "session_id": "s1",
            "agent_id": "a1",
            "agent_type": REFINER,
            "stop_hook_active": False,
            "last_assistant_message": message,
            **fields,
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        return run(STOP_HOOK, payload)

    return _stop


def _denial(envelope: dict) -> str | None:
    """The refusal's reason, or None when the call goes through."""
    out = envelope.get("hookSpecificOutput", {})
    return (
        out["permissionDecisionReason"]
        if out.get("permissionDecision") == "deny"
        else None
    )


def _continuation(envelope: dict) -> str | None:
    """The text that gives a stopped agent another turn, or None."""
    return envelope.get("hookSpecificOutput", {}).get("additionalContext")


def _violations(home: Path) -> list[dict]:
    journal = home / ".panther-ivy" / "workflow-journal.yaml"
    rows = yaml.safe_load(journal.read_text()) if journal.exists() else None
    return [row for row in rows or [] if row.get("type") == "error"]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A home whose active workflow session ``s1`` owns, so a violation is journalled."""
    directory = tmp_path / "protocol-testing"
    directory.mkdir()
    seed_active_workflow(directory, "refine", "compile")
    with (directory / ".panther-ivy" / "active-workflow").open("a") as flag:
        flag.write("session_id: s1\n")
    return directory


def test_the_check_is_registered_on_the_hand_back_call_alone():
    """Under another matcher it never runs, and every report passes unread."""
    script = HAND_BACK_HOOK.relative_to(PLUGIN_ROOT).as_posix()
    matchers = [
        (event, matcher)
        for event in load_hooks_json()["hooks"]
        for matcher, command in iter_hook_entries(load_hooks_json(), event)
        if script_path_from_command(command) == script
    ]
    assert matchers == [("PreToolUse", HAND_BACK_TOOL)]


class TestAHandBackWithNoObjectIsRefusedOnce:
    @pytest.mark.parametrize("agent", SPECIALISTS)
    def test_the_refusal_names_the_keys_and_asks_for_the_same_report(
        self, hand_back, agent
    ):
        reason = _denial(hand_back(agent_type=f"panther-ivy-plugin:{agent}"))
        assert reason is not None
        assert "no JSON object" in reason
        assert "Send the same report again, the same way" in reason
        assert "asked only once" in reason
        assert [key for key in KEYS if key not in reason] == []
        assert len(reason.split()) < 80

    def test_the_second_report_goes_through_and_is_noted(self, hand_back):
        assert _denial(hand_back()) is not None
        second = hand_back()
        assert _denial(second) is None
        assert second["systemMessage"].startswith("[ivy-return]")
        assert "let through: it was asked for one before" in second["systemMessage"]

    def test_an_agent_that_is_resumed_later_is_not_refused_again(
        self, hand_back, slot_folder
    ):
        """The mark stays when a report has gone through."""
        hand_back()
        for _ in range(3):
            assert _denial(hand_back()) is None
        assert [entry.name for entry in slot_folder.iterdir()] == ["a1"]

    def test_an_empty_ivy_body_is_no_object(self, hand_back):
        assert _denial(hand_back(STUB)) is not None

    def test_the_user_reads_what_was_refused_and_where_it_is_recorded(self, hand_back):
        line = hand_back()["systemMessage"]
        assert line.startswith("[ivy-return] refused ivy-refiner-agent's report")
        assert "recorded 1 ask to side-state slot REPORT_ASKED" in line

    def test_two_agents_of_one_type_are_each_refused_once(self, hand_back):
        assert _denial(hand_back(agent_id="a1")) is not None
        assert _denial(hand_back(agent_id="a2")) is not None
        assert _denial(hand_back(agent_id="a1")) is None
        assert _denial(hand_back(agent_id="a2")) is None

    def test_a_report_that_says_the_work_was_not_done_still_owes_its_object(
        self, hand_back
    ):
        reason = _denial(hand_back("I could not do the work: the server is down."))
        assert reason is not None
        assert "even when the work could not be done" in reason

    def test_a_named_specialist_is_known_by_its_recorded_type(
        self, hand_back, tmp_path
    ):
        """The payload of a named dispatch carries the label, not the type."""
        registry = tmp_path / "obs" / "sessions" / "s1" / "agent-dispatch"
        registry.mkdir(parents=True)
        (registry / "verify-sweep").write_text(REFINER)
        assert _denial(hand_back(agent_type="verify-sweep")) is not None


class TestAReportWithAnObjectGoesThrough:
    @pytest.mark.parametrize(
        "report",
        [
            f"Done.\n\n```json\n{OBJECT}\n```",
            '{"claim": "no other key"}',
            '{"answer": 42}',
            OBJECT[:-20],
            "{'claim': 'single quotes'}",
            "{\u201cclaim\u201d: \u201ccurly quotes\u201d}",
            '{"gate_status": "SOUND", "evidence_paths": ["a',
            '{"note": "x", "claim": "cut off',
        ],
        ids=[
            "whole",
            "partial",
            "wrong",
            "cut-off",
            "single-quotes",
            "curly-quotes",
            "cut-off-with-no-claim",
            "cut-off-after-another-key",
        ],
    )
    def test_it_is_not_refused_and_leaves_no_mark(self, hand_back, slot_folder, report):
        """A wrong or partial object is the stop's to report, as before."""
        assert _denial(hand_back(report)) is None
        assert not slot_folder.exists()

    def test_braces_in_prose_are_no_object(self, hand_back):
        report = 'The action {send(x)} keeps the "claim": it holds.'
        assert _denial(hand_back(report)) is not None


class TestWhateverIsMissingOrOddLetsTheReportThrough:
    @pytest.mark.parametrize(
        "agent",
        [
            "panther-ivy-plugin:g-plan-critic",
            "panther-ivy-plugin:g-fidelity-critic",
            "panther-ivy-plugin:g-knowledge-critic",
            "panther-ivy-plugin:ivy-readback-auditor",
            "panther-ivy-plugin:ivy-retired-agent",
            "general-purpose",
            "other-plugin:writer",
        ],
    )
    def test_any_other_agent(self, hand_back, slot_folder, agent):
        envelope = hand_back(agent_type=agent)
        assert _denial(envelope) is None
        assert envelope["systemMessage"].startswith("[ivy-noop]")
        assert not slot_folder.exists()

    @pytest.mark.parametrize(
        ("fields", "why"),
        [
            ({"agent_id": None}, "names no agent"),
            ({"agent_id": ""}, "names no agent"),
            ({"agent_id": 7}, "names no agent"),
            (
                {"agent_type": None},
                "an agent of no given type is not a known specialist",
            ),
            ({"session_id": None}, "could not be recorded"),
            ({"tool_input": None}, "holds no text"),
            ({"tool_input": "text"}, "holds no text"),
            ({"tool_input": {}}, "holds no text"),
            ({"tool_input": {"message": ["a", "list"]}}, "holds no text"),
            ({"tool_input": {"message": "  \n"}}, "holds no text"),
            ({"tool_name": "SendMessage"}, "not a SubagentHandback call"),
        ],
        ids=str,
    )
    def test_an_odd_payload(self, hand_back, fields, why):
        """The line says why, so none of these passes by a crash."""
        envelope = hand_back(**fields)
        assert _denial(envelope) is None
        assert why in envelope["systemMessage"]

    def test_a_mark_that_cannot_be_saved(self, hand_back, slot_folder):
        """The slot's folder is a file, so no mark can be written in it."""
        slot_folder.parent.mkdir(parents=True)
        slot_folder.write_text("")
        for _ in range(2):
            envelope = hand_back()
            assert _denial(envelope) is None
            assert "could not be recorded" in envelope["systemMessage"]

    def test_a_mark_that_holds_another_text(self, hand_back, slot_folder):
        """Any text is a mark: only that there is one is read."""
        slot_folder.mkdir(parents=True)
        (slot_folder / "a1").write_text("garbage")
        assert _denial(hand_back()) is None


@pytest.mark.parametrize(
    "held", [b"", b" \n\t", b"\xff\xfe\x00"], ids=["empty", "white-space", "no-text"]
)
class TestAMarkThatHoldsNoTextReadsAsNone:
    """The agent is asked once more, which writes the mark again."""

    @pytest.fixture(autouse=True)
    def _mark(self, slot_folder, held):
        slot_folder.mkdir(parents=True)
        (slot_folder / "a1").write_bytes(held)

    def test_at_the_hand_back(self, hand_back, slot_folder):
        assert _denial(hand_back()) is not None
        assert (slot_folder / "a1").read_text() == "PreToolUse"
        assert _denial(hand_back()) is None

    def test_at_the_stop(self, stop, home, slot_folder):
        """The stop after it is still read, so the violation is recorded."""
        assert _continuation(stop()) is not None
        assert (slot_folder / "a1").read_text() == "SubagentStop"
        assert _continuation(stop(stop_hook_active=True)) is None
        assert len(_violations(home)) == 1


class TestASpecialistThatEndsOnPlainTextGetsOneTurn:
    def test_the_first_stop_asks_and_journals_nothing(self, stop, home):
        """The report is not final, so the stop after it is the one that is read."""
        envelope = stop()
        text = _continuation(envelope)
        assert "no JSON object" in text
        assert [key for key in KEYS if key not in text] == []
        assert envelope["hookSpecificOutput"]["hookEventName"] == "SubagentStop"
        assert envelope["systemMessage"].startswith(
            "[ivy-return] ivy-refiner-agent stopped on a report with no JSON object"
        )
        assert _violations(home) == []

    def test_an_empty_ivy_body_is_no_object(self, stop, home):
        assert _continuation(stop(STUB)) is not None
        assert _violations(home) == []

    def test_the_next_stop_is_read_and_never_asks_again(self, stop, home):
        stop()
        second = stop(stop_hook_active=True)
        assert _continuation(second) is None
        assert "return_shape_violation" in second["systemMessage"]
        assert len(_violations(home)) == 1

    @pytest.mark.parametrize("active", [True, None, "false"])
    def test_a_stop_that_is_not_plainly_the_first_is_read(
        self, stop, home, slot_folder, active
    ):
        """No mark was left, so only ``stop_hook_active`` holds this one back."""
        assert _continuation(stop(stop_hook_active=active)) is None
        assert len(_violations(home)) == 1
        assert not slot_folder.exists()

    def test_a_first_stop_of_an_agent_asked_before_is_read(self, stop, home):
        """The mark alone holds, whatever ``stop_hook_active`` says."""
        assert _continuation(stop()) is not None
        assert _continuation(stop()) is None
        assert len(_violations(home)) == 1

    @pytest.mark.parametrize(
        "message",
        ['{"claim": "no other key"}', OBJECT[:-20]],
        ids=["partial", "cut-off"],
    )
    def test_any_other_violation_is_reported_as_before(self, stop, home, message):
        assert _continuation(stop(message)) is None
        assert len(_violations(home)) == 1

    @pytest.mark.parametrize(
        "status", [{"G4": "SOUND"}, {}, ["SOUND"], [{"G4": "SOUND"}], None, 1]
    )
    def test_a_gate_status_that_is_no_string_is_one_violation(self, stop, home, status):
        report = json.dumps({**json.loads(OBJECT), "gate_status": status})
        envelope = stop(report)
        assert _continuation(envelope) is None
        assert "[ivy-return]" in envelope["systemMessage"]
        (row,) = _violations(home)
        kind = type(status).__name__
        assert f"gate_status must be a string, got {kind}" in json.dumps(row)

    @pytest.mark.parametrize(
        ("agent", "message"),
        [
            ("g-plan-critic", PROSE),
            ("ivy-readback-auditor", f"{PROSE} VERDICT_SOUND"),
        ],
    )
    def test_a_critic_and_the_auditor_get_none(self, stop, slot_folder, agent, message):
        envelope = stop(message, agent_type=f"panther-ivy-plugin:{agent}")
        assert "hookSpecificOutput" not in envelope
        assert not slot_folder.exists()

    def test_no_mark_no_turn(self, stop, home, slot_folder):
        slot_folder.parent.mkdir(parents=True)
        slot_folder.write_text("")
        assert _continuation(stop()) is None
        assert len(_violations(home)) == 1


class TestTheRuntimesOwnDemandComesFirst:
    def test_a_stop_the_runtime_sends_back_is_not_asked_too(
        self, stop, slot_folder, tmp_path
    ):
        """That agent is sent back to hand over, and is asked there if it must be."""
        text = {"type": "text", "text": PROSE}
        demand = "[handback-send-enforce] Your report has not been delivered."
        rows = [
            {"type": "assistant", "message": {"content": [text]}},
            {"type": "user", "isMeta": True, "message": {"content": demand}},
        ]
        transcript = tmp_path / "agent-a1.jsonl"
        transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
        envelope = stop(agent_transcript_path=str(transcript))
        assert _continuation(envelope) is None
        assert "its hand-back is pending" in envelope["systemMessage"]
        assert not slot_folder.exists()


class TestTheTwoHooksShareOneMark:
    def test_an_agent_refused_at_its_hand_back_is_not_continued(
        self, hand_back, stop, home
    ):
        assert _denial(hand_back()) is not None
        assert _continuation(stop()) is None
        assert len(_violations(home)) == 1

    def test_the_mark_keeps_the_event_it_was_first_asked_at(
        self, hand_back, stop, home, slot_folder
    ):
        assert _denial(hand_back()) is not None
        assert _continuation(stop()) is None
        assert (slot_folder / "a1").read_text() == "PreToolUse"

    def test_a_report_nested_too_deep_is_not_asked_about_but_is_noted(
        self, hand_back, stop, home
    ):
        report = "```" + '{"claim":' * 200_000 + "1" + "}" * 200_000 + "```"
        assert "[ivy-noop]" in hand_back(report)["systemMessage"]
        assert _continuation(stop(report)) is None
        assert len(_violations(home)) == 1

    def test_an_agent_continued_at_its_stop_is_not_refused(self, hand_back, stop):
        assert _continuation(stop()) is not None
        assert _denial(hand_back()) is None

    def test_a_stop_after_a_hand_back_is_not_continued(self, stop, home, tmp_path):
        """That agent's run is over: no text would reach it, or its caller."""
        transcript = tmp_path / "agent-a1.jsonl"
        call = {
            "type": "tool_use",
            "name": "SubagentHandback",
            "input": {"message": PROSE},
        }
        row = {"type": "assistant", "message": {"content": [call]}}
        transcript.write_text(json.dumps(row) + "\n")
        envelope = stop("", agent_transcript_path=str(transcript))
        assert _continuation(envelope) is None
        assert len(_violations(home)) == 1
