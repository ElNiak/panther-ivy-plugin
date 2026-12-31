"""Unit tests for the injection ledger and the model-facing size suffix.

`systemMessage` reaches the user's terminal and never the model;
`additionalContext` reaches the model and never the user. Nothing joined them,
so a user could not see what a hook had put in front of the model. Ticket 08 of
the hook-to-tool-contract map closed that gap inside
`hook_utils.emit_hook_output`, which every hook already routes through.

These tests pin the three things a future change could quietly break:

1. the suffix, including the `[ivy-obs]` exemption;
2. the ledger row's schema, in particular `delivers_to` staying an **enum**
   rather than collapsing back to a boolean -- the enum is what preserves
   ticket 01's finding that `SubagentStop` reaches only the ended subagent;
3. both WARN branches, which have different causes and must not be conflated.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

HOOKS_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
sys.path.insert(0, str(HOOKS_SCRIPTS))

SESSION = "ledger-test-session"


@pytest.fixture
def emitter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The ``io`` submodule, with its ledger scoped to ``tmp_path``.

    The submodule rather than the package, because the emit latch and the
    delivery table are module-private and the package re-exports neither.

    Scoping the observability dir is not optional here: without it every test
    run would append rows to the live tree's session ledger.

    The session comes from a stashed PAYLOAD, as ``read_stdin`` leaves it in a
    real hook: a ledger row is keyed by the payload's session or not written
    (hook-review ticket 44). ``IVY_SESSION_ID`` names the same session so a
    case can blank the payload and see the ambient id refused.
    """
    monkeypatch.setenv("IVY_SESSION_ID", SESSION)
    monkeypatch.delenv("IVY_INJECTION_MIRROR", raising=False)
    monkeypatch.delenv("IVY_OBSERVABILITY_ENABLED", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", raising=False)
    from lib.hook_utils import io

    io._reset_emit_state()
    io.drain_warnings()
    io._last_stdin = {"session_id": SESSION}
    yield io
    io._reset_emit_state()
    io.drain_warnings()


def _rows(tmp_path: Path, session: str = SESSION) -> list[dict[str, Any]]:
    """Read this test's ledger.

    The directory comes from the environment, not from ``tmp_path`` directly:
    conftest's autouse ``_isolate_observability_dir`` owns that path, and
    hardcoding it here would silently diverge if that fixture moved it.
    """
    path = (
        Path(os.environ["IVY_OBSERVABILITY_DIR"])
        / "sessions"
        / session
        / "injections.jsonl"
    )
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _message(capsys: pytest.CaptureFixture[str]) -> str:
    return json.loads(capsys.readouterr().out.strip()).get("systemMessage", "")


# --- the suffix ---------------------------------------------------------


def test_delivered_injection_gets_a_size_suffix(
    emitter: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """A delivered injection names its cost on the hook's own status line."""
    emitter.emit_hook_output(
        "PreToolUse",
        system_message="[ivy-laws] iron laws delivered",
        additional_context="x" * 1638,
    )
    assert _message(capsys) == "[ivy-laws] iron laws delivered -> model 1.6 KB"


def test_small_injection_renders_bytes_not_kilobytes(
    emitter: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Under 1 KB the suffix reads in bytes, so small cards stay legible."""
    emitter.emit_hook_output(
        "PostToolUse",
        system_message="[ivy-lint] 2 findings",
        additional_context="x" * 340,
    )
    assert _message(capsys).endswith("-> model 340 B")


def test_emit_without_context_is_unchanged(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """An emit carrying no context is not an injection: no suffix, no row."""
    emitter.emit_hook_output("PostToolUse", system_message="[ivy-noop] nothing to do")
    assert _message(capsys) == "[ivy-noop] nothing to do"
    assert _rows(tmp_path) == []


def test_ivy_obs_is_exempt_from_the_suffix(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """`[ivy-obs]` fires on every event; a suffix there would flood scrollback.

    It is still ledgered -- the exemption is about the terminal line only.
    """
    emitter.emit_hook_output(
        "PostToolUse", system_message="[ivy-obs] logged", additional_context="x" * 50
    )
    assert _message(capsys) == "[ivy-obs] logged"
    assert len(_rows(tmp_path)) == 1


def test_uppercase_and_spaced_tags_are_recognised(emitter: Any, tmp_path: Path) -> None:
    """`[IVY-LINT]` and `[G2 modeling gate]` are live prefixes too.

    An `[ivy-*]`-only pattern would record `null` for both.
    """
    emitter.emit_hook_output(
        "PostToolUse", system_message="[IVY-LINT] findings", additional_context="a"
    )
    emitter._reset_emit_state()
    emitter._last_stdin = {"session_id": SESSION}  # the reset clears the stash
    emitter.emit_hook_output(
        "PostToolUse", system_message="[G2 modeling gate] dispatched", additional_context="b"
    )
    assert [r["tag"] for r in _rows(tmp_path)] == ["IVY-LINT", "G2 modeling gate"]


def test_mirror_echoes_the_injected_text_when_enabled(
    emitter: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the mirror on, the whole injected text is echoed, one `  | ` line each."""
    monkeypatch.setenv("IVY_INJECTION_MIRROR", "1")
    emitter.emit_hook_output(
        "PreToolUse",
        system_message="[ivy-laws] delivered",
        additional_context="IRON LAWS\nNO_FIX_WITHOUT_VERIFY",
    )
    message = _message(capsys)
    assert "  | IRON LAWS" in message
    assert "  | NO_FIX_WITHOUT_VERIFY" in message


@pytest.mark.parametrize(
    "env",
    [
        {"CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR": "true"},
        {"CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR": "true", "IVY_INJECTION_MIRROR": "0"},
        {"CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR": "false", "IVY_INJECTION_MIRROR": "yes"},
    ],
    ids=["option-alone", "option-on-env-off", "option-off-env-on"],
)
def test_the_mirror_turns_on_from_either_name(
    emitter: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
) -> None:
    """Statusline Repair ticket 15 site 3: the ``injection_mirror`` option reaches
    the mirror as ``CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR``, and an ON from
    either name wins (ticket 16 ruling 7).
    """
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    emitter.emit_hook_output(
        "PreToolUse",
        system_message="[ivy-laws] delivered",
        additional_context="IRON LAWS",
    )
    assert "  | IRON LAWS" in _message(capsys)


# --- the ledger row -----------------------------------------------------


def test_row_schema_on_a_delivered_injection(emitter: Any, tmp_path: Path) -> None:
    """The row carries exactly eleven fields; a rename or a drop breaks the renderer.

    A twelfth, ``tool_use_id``, is added on a tool event whose input carries one.
    """
    emitter.emit_hook_output(
        "PreToolUse",
        system_message="[ivy-laws] iron laws delivered",
        additional_context="IRON LAWS (bgp)\nsecond line",
    )
    (row,) = _rows(tmp_path)
    assert set(row) == {
        "ts", "session_id", "event", "hook", "tag",
        "bytes", "first_line", "emitted", "delivers_to",
        "agent_id", "agent_type",
    }
    assert row["event"] == "PreToolUse"
    assert row["tag"] == "ivy-laws"
    assert row["emitted"] is True
    assert row["delivers_to"] == "parent"
    assert row["first_line"] == "IRON LAWS (bgp)"
    assert row["session_id"] == SESSION


_SUBAGENT = {"agent_id": "a5f3c2e1d0b9a8c7d", "agent_type": "general-purpose"}


def test_a_subagents_row_names_its_agent(emitter: Any, tmp_path: Path) -> None:
    emitter._last_stdin = {"session_id": SESSION, **_SUBAGENT}
    emitter.emit_hook_output(
        "SubagentStart", system_message="[ivy-journal] card", additional_context="CARD"
    )
    (row,) = _rows(tmp_path)
    assert row["agent_id"] == "a5f3c2e1d0b9a8c7d"
    assert row["agent_type"] == "general-purpose"


def test_a_subagent_start_injection_is_delivered_to_the_started_subagent(
    emitter: Any, tmp_path: Path
) -> None:
    """The runtime hands SubagentStart's context to the subagent it starts.

    On the wire the card appears in the started subagent's transcript and
    never in the session's, so ``parent`` -- the model whose turn is running --
    would claim a delivery the runtime does not make. The payload's keys are
    those a SubagentStart carried on Claude Code 2.1.294, with neutral values.
    """
    from lib.hook_utils import io

    assert io._RUNTIME_DELIVERY["SubagentStart"] == "subagent"

    emitter._last_stdin = {
        "session_id": SESSION,
        "hook_event_name": "SubagentStart",
        "prompt_id": "prompt-0001",
        **_SUBAGENT,
    }
    emitter.emit_hook_output(
        "SubagentStart", system_message="[ivy-format] card", additional_context="CARD"
    )
    (row,) = _rows(tmp_path)
    assert row["emitted"] is True
    assert row["delivers_to"] == "subagent"


def test_a_row_whose_input_names_no_agent_holds_two_empty_strings(
    emitter: Any, tmp_path: Path
) -> None:
    emitter.emit_hook_output(
        "SessionStart", system_message="[ivy-workspace] x", additional_context="X"
    )
    (row,) = _rows(tmp_path)
    assert row["agent_id"] == ""
    assert row["agent_type"] == ""


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "PostToolUseFailure"])
def test_a_tool_events_row_keeps_its_call_id(
    emitter: Any, tmp_path: Path, event: str
) -> None:
    """The call id joins an injection to its tool call, and so to its agent's rows."""
    emitter._last_stdin = {
        "session_id": SESSION, "tool_name": "Bash", "tool_use_id": "toolu_01", **_SUBAGENT,
    }
    emitter.emit_hook_output(event, system_message="[ivy-laws] x", additional_context="X")
    (row,) = _rows(tmp_path)
    assert row["tool_use_id"] == "toolu_01"
    assert row["agent_id"] == "a5f3c2e1d0b9a8c7d"


def test_a_permission_request_row_names_its_agent_and_keeps_no_call_id(
    emitter: Any, tmp_path: Path
) -> None:
    """A ``PermissionRequest`` input carries no ``tool_use_id``."""
    emitter._last_stdin = {"session_id": SESSION, "tool_name": "Bash", **_SUBAGENT}
    emitter.emit_hook_output(
        "PermissionRequest", system_message="[ivy-laws] x", additional_context="X"
    )
    (row,) = _rows(tmp_path)
    assert "tool_use_id" not in row
    assert row["agent_type"] == "general-purpose"


def test_a_non_tool_events_row_keeps_no_call_id(emitter: Any, tmp_path: Path) -> None:
    emitter._last_stdin = {"session_id": SESSION, "tool_use_id": "toolu_01"}
    emitter.emit_hook_output(
        "UserPromptSubmit", system_message="[ivy-laws] x", additional_context="X"
    )
    (row,) = _rows(tmp_path)
    assert "tool_use_id" not in row


def test_the_longest_shapes_stay_under_1_kb_as_the_store_writes_them(
    emitter: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row with every field at its longest stays under 1 KB as the store writes it.

    The store checks no row size; the caps on each field are what keep a
    ledger row small to read. A named agent's type is its label, up to 64
    characters, and its id is ``a``, the label, a hyphen and 16 hex digits. The
    hook path is longer than any script under ``hooks/scripts``, and the call id
    is capped at 64.
    """
    session = "11111111-1111-4111-8111-111111111111"
    label = "l" * 64
    monkeypatch.setattr(
        sys, "argv", [str(HOOKS_SCRIPTS / "posttooluse" / ("h" * 52 + ".py"))]
    )
    emitter._last_stdin = {
        "session_id": session,
        "tool_use_id": "t" * 100,
        "agent_id": f"a{label}-0123456789abcdef",
        "agent_type": label,
    }
    emitter.emit_hook_output(
        "PostToolUse",
        system_message="[ivy-workspace-scope] x",
        additional_context="y" * 5000,
    )
    path = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / session / "injections.jsonl"
    (line,) = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(line)
    assert len(row["tool_use_id"]) == 64
    assert len(line.encode("utf-8")) < 1024, len(line.encode("utf-8"))


def test_first_line_is_truncated_to_keep_rows_small(
    emitter: Any, tmp_path: Path
) -> None:
    """Rows stay small to read: ``first_line`` is cut at 120 characters, and the text is measured, not kept."""
    emitter.emit_hook_output(
        "PreToolUse", system_message="[ivy-laws] x", additional_context="y" * 5000
    )
    (row,) = _rows(tmp_path)
    assert len(row["first_line"]) == 120
    assert row["bytes"] == 5000


# --- the two drop branches ----------------------------------------------


def test_allowlist_drop_records_the_runtime_target_not_a_boolean(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The case is a `SubagentStop` whose payload names no agent.

    A boolean here would read "the runtime could have delivered this", which is
    true but misleading: the delivery is a continuation to the **ended
    subagent**, so the orchestrator the directive addresses receives nothing
    either way. The enum is what keeps ticket 01's finding legible.
    """
    emitter.emit_hook_output(
        "SubagentStop",
        system_message="[ivy-dispatch] agent_dispatch_complete appended",
        additional_context="z" * 412,
    )
    message = _message(capsys)
    assert message.startswith("WARN: additionalContext dropped by io.py's allowlist")
    assert "continuation-subagent" in message
    assert message.endswith("-> model DROPPED (SubagentStop)")

    (row,) = _rows(tmp_path)
    assert row["emitted"] is False
    assert row["delivers_to"] == "continuation-subagent"


def test_rejected_event_is_named_a_dead_channel_not_an_allowlist_drop(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """`PostCompact` is outside the runtime's union entirely.

    Blaming io.py's allowlist here would send a reader to fix the wrong thing;
    post-compaction re-injection rides SessionStart with matcher `compact`.
    """
    emitter.emit_hook_output(
        "PostCompact",
        system_message="[ivy-card] state card",
        additional_context="q" * 100,
    )
    message = _message(capsys)
    assert "which the runtime rejects - dead channel" in message
    assert "allowlist" not in message

    (row,) = _rows(tmp_path)
    assert row["emitted"] is False
    assert row["delivers_to"] == "none"


def test_delivery_table_is_wider_than_the_emit_allowlist(emitter: Any) -> None:
    """The two tables are different things and must not be merged.

    `_RUNTIME_DELIVERY` measures the runtime; `_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`
    is this plugin's own emit policy. If a future change makes them equal, the
    ledger stops being able to distinguish "we dropped it" from "it would not
    have arrived anyway".
    """
    from lib.hook_utils import io

    assert set(io._RUNTIME_DELIVERY) > set(io._EVENTS_WITH_HOOK_SPECIFIC_OUTPUT)
    assert io._RUNTIME_DELIVERY["Stop"] == "continuation-main"
    assert io._RUNTIME_DELIVERY["SubagentStop"] == "continuation-subagent"
    assert "PostCompact" not in io._RUNTIME_DELIVERY


def test_stop_stays_off_the_emit_allowlist(emitter: Any) -> None:
    """No hook may send the model context on Stop.

    The runtime delivers Stop context by re-opening the main model's turn.
    That turn ends in another Stop, so every Stop hook runs again, and a hook
    that does not honour ``stop_hook_active`` keeps re-firing. The test above
    still passes with Stop on the allowlist, so it cannot stand in for this one.
    """
    from lib.hook_utils import io

    assert "Stop" not in io._EVENTS_WITH_HOOK_SPECIFIC_OUTPUT, (
        "Stop is on the emit allowlist. Context emitted on Stop re-opens the "
        "main model's turn; that turn ends in another Stop and runs every Stop "
        "hook again, and a hook that does not honour stop_hook_active loops "
        "(nine re-fires were measured). Take Stop out of "
        "_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT in hooks/scripts/lib/hook_utils/io.py."
    )


_FIRST_STOP = {"session_id": SESSION, "agent_id": "a1", "stop_hook_active": False}


def test_context_at_a_subagents_first_stop_goes_out(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """It gives the subagent another turn, and the line and the row say it went."""
    emitter._last_stdin = dict(_FIRST_STOP)
    emitter.emit_hook_output(
        "SubagentStop", system_message="[ivy-return] asked", additional_context="again"
    )
    envelope = json.loads(capsys.readouterr().out)
    assert envelope == {
        "hookSpecificOutput": {
            "hookEventName": "SubagentStop",
            "additionalContext": "again",
        },
        "systemMessage": "[ivy-return] asked -> model 5 B",
    }
    (row,) = _rows(tmp_path)
    assert row["emitted"] is True
    assert row["delivers_to"] == "continuation-subagent"


@pytest.mark.parametrize(
    "change",
    [{"stop_hook_active": True}, {"stop_hook_active": None}, {"agent_id": ""}],
    ids=["a-later-stop", "a-stop-that-does-not-say", "no-agent-named"],
)
def test_context_at_any_other_stop_is_dropped(
    emitter: Any, capsys: pytest.CaptureFixture[str], change: dict
) -> None:
    """The guard is in the emitter, so no stop hook can keep an agent running."""
    emitter._last_stdin = {**_FIRST_STOP, **change}
    emitter.emit_hook_output(
        "SubagentStop", system_message="[ivy-return] asked", additional_context="again"
    )
    envelope = json.loads(capsys.readouterr().out)
    assert "hookSpecificOutput" not in envelope
    assert envelope["systemMessage"].endswith("-> model DROPPED (SubagentStop)")


def test_the_main_threads_stop_never_carries_context(
    emitter: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Not even when its payload has the shape that lets a subagent's stop."""
    emitter._last_stdin = dict(_FIRST_STOP)
    emitter.emit_hook_output(
        "Stop", system_message="[ivy-return] asked", additional_context="again"
    )
    assert "hookSpecificOutput" not in json.loads(capsys.readouterr().out)


def test_a_stop_that_carries_no_context_keeps_the_plain_envelope(
    emitter: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every other stop line is as it was: how an empty block is read is not known."""
    emitter._last_stdin = dict(_FIRST_STOP)
    emitter.emit_hook_output("SubagentStop", system_message="[ivy-noop] x")
    assert json.loads(capsys.readouterr().out) == {"systemMessage": "[ivy-noop] x"}


@pytest.mark.parametrize("event", ["PermissionRequest", "PreCompact", "SessionEnd"])
def test_an_event_measured_delivering_nothing_has_an_explicit_none(
    emitter: Any, event: str
) -> None:
    """A measured "nowhere" is written down, so it differs from "never looked".

    All three are registered in ``hooks.json``, and on the wire the runtime
    refuses the ``additionalContext`` envelope on each. The reader's default
    is also ``none``, so only the table's own entry tells the measurement
    apart from an event nobody has looked at.
    """
    from lib.hook_utils import io

    assert event in io._RUNTIME_DELIVERY
    assert io._RUNTIME_DELIVERY[event] == "none"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("IVY_OBSERVABILITY_ENABLED", "0"),
        ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
    ],
)
def test_ledger_honours_the_observability_kill_switch(
    emitter: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """The ledger is unconditional except for the observability kill switch.

    Either name throws it (Statusline Repair ticket 15 site 2c).
    """
    monkeypatch.setenv(name, value)
    emitter.emit_hook_output(
        "PreToolUse", system_message="[ivy-laws] x", additional_context="y" * 10
    )
    assert _rows(tmp_path) == []


# --- whose session a row is filed under (hook-review ticket 44) -----------


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"session_id": ""}, {"session_id": "unknown"}],
    ids=["never-read", "absent", "empty", "literal-unknown"],
)
def test_an_ambient_session_gets_no_row_and_the_line_says_so(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path, payload: Any
) -> None:
    """No session in the payload, ``IVY_SESSION_ID`` in the environment.

    The row used to land in the environment's session -- one this run may not
    belong to, which is how a sessionless test run filed rows in a live
    session's ledger. The outcome record (d5ff975) and ``hook-events.jsonl``
    (44bab8f) already follow the rule; the ledger now does too, and says so on
    the line it was about to annotate.
    """
    emitter._last_stdin = payload
    emitter.emit_hook_output(
        "PreToolUse", system_message="[ivy-laws] x", additional_context="y" * 10
    )
    message = _message(capsys)
    assert _rows(tmp_path) == []
    assert message.startswith(
        "WARN: [ivy-hook] injection ledger row not written: the hook input names "
        "no session"
    ), message
    assert message.endswith("[ivy-laws] x -> model 10 B"), message


def test_a_payload_session_is_ledgered_under_its_own_id_not_the_ambient_one(
    emitter: Any, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    emitter._last_stdin = {"session_id": "ledger-payload-session"}
    emitter.emit_hook_output(
        "PreToolUse", system_message="[ivy-laws] x", additional_context="y" * 10
    )
    (row,) = _rows(tmp_path, "ledger-payload-session")
    assert row["session_id"] == "ledger-payload-session"
    assert _rows(tmp_path) == []
    assert "injection ledger row not written" not in _message(capsys)
