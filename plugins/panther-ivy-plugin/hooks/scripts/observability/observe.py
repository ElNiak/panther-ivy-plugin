#!/usr/bin/env python3
"""Unified parametric observability hook for panther-ivy-plugin.

Replaces 11 individual obs_*.py scripts. Called with --event <EventType>
to handle any Claude Code lifecycle event.

Which tool calls it records. At PreToolUse and PostToolUse, the calls its
matcher in hooks.json names: MCP tools, Bash, Write, Edit, Agent and Skill.
The high-frequency read-only tools (Read, Grep, Glob) are left out so they do
not flood the log. A Skill row names a skill only when the model calls the
Skill tool. A skill or command the user types, of this plugin or any other,
reaches the hook on UserPromptExpansion, whose row keeps its name, its source
and its kind, never its arguments; the UserPromptSubmit row's preview still
keeps the first 100 characters of the typed line, arguments included. A typed
skill that runs as a fork fires no such event and leaves no row of its own. A
skill preloaded into an agent leaves no Skill row: the SubagentStart row names
the agent, whose file lists the skills it preloads. An AskUserQuestion call
is not recorded here, because the Question record keeps every question.
PostToolUseFailure is registered for every tool, so a failed call of any tool
gets a row.

Usage:
    scripts/start-python.sh hooks/scripts/observability/observe.py --event PreToolUse < hook_input.json
    scripts/start-python.sh hooks/scripts/observability/observe.py --event SessionEnd < hook_input.json
"""

import argparse
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# A stdlib-only leaf, imported apart from hook_utils so the switch-off check
# survives a broken hook_utils (the degraded mode below).
try:
    from lib.plugin_option import plugin_flag
except ImportError:

    def plugin_flag(key: str, env: str, default: bool) -> bool:
        """Degraded stand-in: with no ``lib/plugin_option.py`` the option cannot
        be read, so only the old variable's documented off value, ``0``, still
        switches the record off.
        """
        return default and os.environ.get(env, "") != "0"

# The manifest whose registrations carry the timeouts an unfinished run is
# judged against. Derived from THIS file, not from ``CLAUDE_PLUGIN_ROOT``: the
# acceptance probe runs a frozen copy of the plugin with a patched
# ``hooks.json``, and a copy must read its own registrations rather than the
# live tree's.
_MANIFEST = Path(__file__).resolve().parents[2] / "hooks.json"


def _split_tool_name_fallback(tool_name: str) -> "tuple[str, str]":
    """Degraded stand-in with the same semantics as the shared helper.

    This hook is registered on every lifecycle event, so it must still
    emit structured logs when ``lib.hook_utils`` cannot be imported --
    the whole point of the degraded mode ``_HAS_HOOK_UTILS`` gates below.

    Args:
        tool_name: Raw tool name from the hook payload.

    Returns:
        ``(server, tool)`` for an ``mcp__server__tool`` name, else
        ``("", tool_name)``.
    """
    if not isinstance(tool_name, str):
        return ("", "")
    parts = tool_name.split("__", 2)
    if len(parts) < 3 or parts[0] != "mcp" or not parts[1]:
        return ("", tool_name)
    return (parts[1], parts[2])


try:
    from lib.hook_utils import (
        MAX_CONSECUTIVE_MCP_FAILURES,
        bump_mcp_failures,
        emit_hook_output,
        emit_noop,
        has_emitted,
        launcher_workspace_root,
        model_notice,
        payload_agent,
        push_warning,
        reconcile,
        run_hook_main,
        session_root,
        split_tool_name,
        unwrap_tool_response,
        user_lines,
    )
    from lib.hook_utils.rendered_result import reply_header
    _HAS_HOOK_UTILS = True
except ImportError:
    _HAS_HOOK_UTILS = False
    split_tool_name = _split_tool_name_fallback

    def unwrap_tool_response(raw: object) -> str:
        """Degraded stand-in: the contract capture is skipped without hook_utils."""
        return raw if isinstance(raw, str) else ""

    def reply_header(text: str) -> dict | None:
        """Degraded stand-in: no reader, so no contract fields are recorded."""
        return None


# --- Emitting in both modes (hook-review ticket 28, site 2) -----------------
# Every exit of this script emits. In the ordinary mode that is
# ``emit_hook_output`` / ``emit_noop``; in degraded mode -- ``lib.hook_utils``
# did not import, which is exactly when a user most needs to hear about it --
# it is ``_emit_degraded`` below, built on the standard library alone.

_DEGRADED_WARNINGS: list[str] = []
_degraded_emitted = False


def _emit_degraded(message: str) -> None:
    """Print one ``systemMessage``-only envelope using the standard library.

    Same pattern as ``session/start/check-hook-paths.py::_emit_lib_failure``:
    this path runs precisely when ``emit_hook_output`` could not be imported,
    so the envelope is built by hand. It carries **no** ``hookSpecificOutput``
    -- the allowlist that decides whether an event may carry one lives in the
    module that failed to import, and a hand-built one is what
    ``tests/test_hook_output_discipline.py`` exists to forbid.

    Latched like ``io.py``'s ``_emitted``: at most one envelope per process,
    because two JSON lines on one stdout corrupt the hook protocol.

    Args:
        message: The status line. Buffered ``_DEGRADED_WARNINGS`` are composed
            in front of it in io.py's order, ``WARN: <cause> | <line>``.
    """
    global _degraded_emitted
    if _degraded_emitted:
        return
    if _DEGRADED_WARNINGS:
        warn_prefix = "WARN: " + "; ".join(_DEGRADED_WARNINGS)
        _DEGRADED_WARNINGS.clear()
        message = f"{warn_prefix} | {message}" if message else warn_prefix
    _degraded_emitted = True
    print(json.dumps({"systemMessage": message}))


def _safe_event(event: str) -> str:
    """An event name ``emit_hook_output`` will accept.

    ``emit_hook_output`` raises on an unknown event name -- a deliberate typo
    guard -- and this script's ``--event`` is whatever ``hooks.json``
    registered, so passing an unregistered one straight through turned the
    *report* of a bad registration into a crash. Falls back to ``PostToolUse``
    for the same reason ``_event_from_argv`` does.
    """
    return event if event in _KNOWN_EVENTS else "PostToolUse"


def _warn(message: str) -> None:
    """Route a warning into whatever envelope this run ends up emitting.

    With ``hook_utils``, ``push_warning`` buffers it and ``emit_hook_output``
    drains it; without, ``_emit_degraded`` does the same composition by hand.
    Either way the warning reaches the user, which stderr never did: the
    runtime shows a hook's stderr only on a non-zero exit, and this hook
    always exits 0.
    """
    if _HAS_HOOK_UTILS:
        push_warning(message)
    else:
        _DEGRADED_WARNINGS.append(message)


def _emit_status(
    event: str, message: str, additional_context: str | None = None
) -> None:
    """Emit ``message`` through hook_utils when it imported, else degraded.

    Args:
        event: The hook event to emit under.
        message: The status line the user sees.
        additional_context: Text for the model. Only the reconcile's notice
            uses it (hook-review ticket 38); degraded mode drops it, because
            the allowlist deciding whether an event may carry one lives in the
            module that failed to import.
    """
    if _HAS_HOOK_UTILS:
        emit_hook_output(
            _safe_event(event),
            system_message=message,
            additional_context=additional_context,
        )
    else:
        _emit_degraded(message)


def _emit_noop_line(event: str, reason: str) -> None:
    """Emit an ``[ivy-noop]`` line in whichever mode this process is in."""
    if _HAS_HOOK_UTILS:
        emit_noop(_safe_event(event), reason)
    else:
        _emit_degraded(f"[ivy-noop] {reason}")


class _ArgvError(Exception):
    """argparse rejected this hook's argv; carries argparse's own message."""


class _ReportingParser(argparse.ArgumentParser):
    """An ``ArgumentParser`` that reports through the hook protocol.

    ``ArgumentParser.error`` prints usage to stderr and calls ``sys.exit(2)``.
    Claude Code discards a hook's stdout on a non-zero exit, so a broken
    registration -- a missing or misspelled ``--event`` -- was invisible to
    the user, to the model, and (as an ``exit`` end row with no envelope) to
    the outcome record. Raising instead lets ``main`` emit ``[ivy-hook] ERROR``
    and exit 0, which is the only way the message survives.
    """

    def error(self, message: str):  # noqa: D102 - argparse's own contract
        raise _ArgvError(message)


# The plugin's own MCP server. Its PostToolUse tool_response has never been
# captured, so every consumer of it was written against a guess; recording it
# here is what lets the next session freeze the real wire shape.
_IVY_TOOLS_SERVER_SUFFIX = "ivy-tools"
_TOOL_RESPONSE_CAP = 4096
# One ivy-tools parameter value, as recorded. Values are paths, modes, flags
# and the odd RFC excerpt; 200 characters keeps a row readable and loses
# nothing a parameter question needs.
_TOOL_INPUT_VALUE_CAP = 200
# The two blocks of an ivy-tools result the hook contract reads (ticket 07 of
# the hook-tool-contract map, 2026-09-10). Recorded whole and apart from the
# capped verbatim response: both are read from the reply header and kept parsed,
# so a reader of the record gets them as fields rather than as text to re-read.
# ``banner`` is the context banner's ``**Label**: value`` pairs, the workspace
# context the reply states.
_CONTRACT_FIELDS = ("outcome", "banner")
# ...but "recorded whole" was never sustainable, and these two were the only
# captures in this file with no ceiling at all. A JSONL row too large for a
# reader to load is a row that was not really recorded, so each block gets the
# same 4 KB budget the verbatim response has. An oversize block is replaced by
# its own size rather than dropped: "there was a banner here and it was 38 KB"
# is what a reader investigating the gap needs, and silence is not.
_CONTRACT_FIELD_CAP = 4096
_KNOWN_EVENTS = {
    "PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionStart",
    "SessionEnd", "Stop", "SubagentStart", "SubagentStop",
    "UserPromptSubmit", "UserPromptExpansion", "Notification",
    "PermissionRequest", "PreCompact",
}


def _summarize_tool_input(tool_name: str, tool_input: dict) -> dict:
    """Shorten a tool's input to what the event log keeps.

    A shortened input is not a harmless one: the first 200 characters of a Bash command and the
    whole path of a file can hold something private, and the log keeps them as they are.
    """
    if tool_name == "Bash":
        return {"command": tool_input.get("command", "")[:200]}
    if tool_name in ("Write", "Edit"):
        return {
            "file_path": tool_input.get("file_path", ""),
            "content_length": len(tool_input.get("content", tool_input.get("new_string", ""))),
        }
    if tool_name == "Read":
        return {"file_path": tool_input.get("file_path", "")}
    if tool_name == "WebFetch":
        return {
            "url": tool_input.get("url", "")[:200],
            "prompt_length": len(tool_input.get("prompt", "")),
        }
    if tool_name.startswith("mcp__"):
        server, tool = split_tool_name(tool_name)
        summary: dict = {"mcp_server": server, "mcp_tool": tool}
        if server.endswith(_IVY_TOOLS_SERVER_SUFFIX):
            summary["tool_input"] = _capture_tool_input(tool_input)
        return summary
    if tool_name == "Agent":
        # Which agent was dispatched, and under which label. The prompt and the
        # description are the model's own words and stay out of this record. A
        # field the call did not send is left out, so an absent label never
        # reads as an empty one.
        summary = {"keys": list(tool_input.keys())[:10]}
        for field in ("subagent_type", "name"):
            value = tool_input.get(field)
            if isinstance(value, str):
                summary[field] = value[:200]
        return summary
    if tool_name == "Skill":
        # Which skill the model called. The arguments are the caller's own
        # words and stay out of this record.
        summary = {"keys": list(tool_input.keys())[:10]}
        value = tool_input.get("skill")
        if isinstance(value, str):
            summary["skill"] = value[:200]
        return summary
    return {"keys": list(tool_input.keys())[:10]}


def _capture_tool_input(tool_input: dict) -> dict:
    """Record an ivy-tools call's parameters, keys and values, each value capped.

    Until 2026-09-10 an ivy-tools call was logged as its server and tool name
    only, so no parameter question -- which keys the model sends, whether a
    legacy ``target=`` still appears, whether ``timeout`` is supplied -- could
    be answered from the plugin's own log; every such premise had to be
    measured from the engine's debug log, which exists only when
    ``IVY_LSP_DEBUG_LOG`` is set.

    Args:
        tool_input: The call's ``tool_input`` mapping.

    Returns:
        ``{key: value}`` with strings truncated to ``_TOOL_INPUT_VALUE_CAP``,
        scalars kept, and anything else serialised then truncated.
    """
    captured: dict = {}
    for key, value in tool_input.items():
        if isinstance(value, (bool, int, float)) or value is None:
            captured[key] = value
        elif isinstance(value, str):
            captured[key] = value[:_TOOL_INPUT_VALUE_CAP]
        else:
            try:
                captured[key] = json.dumps(value, default=str)[:_TOOL_INPUT_VALUE_CAP]
            except (TypeError, ValueError):
                captured[key] = repr(value)[:_TOOL_INPUT_VALUE_CAP]
    return captured


def _capped_block(block: dict) -> dict:
    """Return ``block`` as recorded, or a stand-in naming its size.

    Args:
        block: One contract block from an ivy-tools result.

    Returns:
        ``block`` when it serialises to at most :data:`_CONTRACT_FIELD_CAP`
        bytes, otherwise ``{"_truncated": True, "bytes": <n>}``.
    """
    try:
        serialised = json.dumps(block, default=str)
    except (TypeError, ValueError):
        return {"_truncated": True, "bytes": 0}
    if len(serialised) <= _CONTRACT_FIELD_CAP:
        return block
    return {"_truncated": True, "bytes": len(serialised)}


def _capture_contract_fields(raw: object) -> dict:
    """Pull ``outcome`` and ``banner`` out of an ivy-tools result's reply header, each capped.

    The result arrives as markdown opening with its reply header, wrapped in a
    content-block list; the header's reader returns the outcome envelope and
    the context banner's ``**Label**: value`` pairs. ``banner`` is what the
    reply states of the workspace context; the engine's context dict itself
    does not reach Claude Code.

    The two blocks are capped **independently**, at
    :data:`_CONTRACT_FIELD_CAP` each, so one oversized ``banner`` cannot
    cost the reader the ``outcome`` beside it.

    Args:
        raw: The ``tool_response`` value from PostToolUse stdin.

    Returns:
        The blocks present, each either whole or replaced by
        ``{"_truncated": True, "bytes": N}``; empty when the response opens
        with no reply header (a plain error string, a harness message).
    """
    payload = reply_header(unwrap_tool_response(raw))
    if not isinstance(payload, dict):
        return {}
    return {
        k: _capped_block(payload[k])
        for k in _CONTRACT_FIELDS
        if isinstance(payload.get(k), dict)
    }


def _capture_tool_response(raw: object) -> dict:
    """Record an ivy-tools PostToolUse result verbatim, capped.

    Deliberately does NOT unwrap: the point is to freeze whatever shape the
    runtime delivers so a fixture can be cut from a real payload. Serialised
    rather than embedded so a non-JSON-safe value cannot break the JSONL row.

    Args:
        raw: The ``tool_response`` value from PostToolUse stdin.

    Returns:
        ``{"tool_response": <JSON text, capped>, "tool_response_truncated":
        <bool>}``, or an empty dict when the value cannot be serialised at
        all (observability must never fail a hook).
    """
    try:
        serialised = json.dumps(raw, default=str)
    except (TypeError, ValueError):
        return {}
    return {
        "tool_response": serialised[:_TOOL_RESPONSE_CAP],
        "tool_response_truncated": len(serialised) > _TOOL_RESPONSE_CAP,
    }


def _handed_back_report(path: object) -> str | None:
    """The report a subagent handed back, for a stop that carries no message.

    Only such a stop reads the transcript, and one bounded read of its end, so
    the other events this hook runs on pay nothing for it.

    Args:
        path: The payload's ``agent_transcript_path``, the subagent's own file.

    Returns:
        The report, or None when the payload names no file, the file cannot be
        read, or its end holds no hand-back.
    """
    if not isinstance(path, str) or not path:
        return None
    from lib.transcript_tail import last_hand_back

    try:
        return last_hand_back(Path(path))
    except OSError as exc:
        _warn(f"[ivy-obs] hand-back not read ({path}: {type(exc).__name__})")
        return None


def _build_payload(event_type: str, data: dict) -> dict:
    """Build event-specific payload from hook input data."""
    tool_name = data.get("tool_name", "")

    if event_type == "PreToolUse":
        tool_input = data.get("tool_input", {})
        return {
            "tool_name": tool_name,
            "tool_use_id": data.get("tool_use_id", ""),
            "tool_summary": _summarize_tool_input(tool_name, tool_input if isinstance(tool_input, dict) else {}),
        }

    if event_type == "PostToolUse":
        server, tool = split_tool_name(tool_name)
        is_mcp = bool(server)
        payload = {
            "tool_name": tool_name,
            "tool_use_id": data.get("tool_use_id", ""),
            "is_mcp_tool": is_mcp,
        }
        if is_mcp:
            payload["mcp_server"] = server
            payload["mcp_tool_name"] = tool
        if server.endswith(_IVY_TOOLS_SERVER_SUFFIX):
            tool_input = data.get("tool_input")
            if isinstance(tool_input, dict):
                payload["tool_input"] = _capture_tool_input(tool_input)
            payload.update(_capture_tool_response(data.get("tool_response")))
            payload.update(_capture_contract_fields(data.get("tool_response")))
        return payload

    if event_type == "PostToolUseFailure":
        error = data.get("error", "")
        tool_input = data.get("tool_input", {}) or {}
        return {
            "tool_name": tool_name,
            "tool_use_id": data.get("tool_use_id", ""),
            "error": str(error)[:500],
            "is_interrupt": data.get("is_interrupt", False),
            "tool_summary": _summarize_tool_input(
                tool_name,
                tool_input if isinstance(tool_input, dict) else {},
            ),
        }

    if event_type == "SessionStart":
        return {
            "source": data.get("source", ""),
            "model": data.get("model", ""),
            "permission_mode": data.get("permission_mode", ""),
            "workspace_root": (
                str(launcher_workspace_root() or "") if _HAS_HOOK_UTILS else ""
            ),
        }

    if event_type == "SessionEnd":
        payload = {"reason": data.get("reason", "")}
        if _HAS_HOOK_UTILS:
            # Where this run's root walk started: the session's project
            # directory, which a SessionEnd run declares, or the working
            # directory when the session names none.
            payload["root_source"] = session_root()[1]
        payload.update(_session_end_tool_summary(data.get("session_id", "")))
        return payload

    if event_type == "Stop":
        message = data.get("last_assistant_message", "")
        return {
            "stop_hook_active": data.get("stop_hook_active", False),
            "message_length": len(message) if isinstance(message, str) else 0,
        }

    if event_type == "SubagentStart":
        # The agent the event is about is the row's agent, added in main().
        return {}

    if event_type == "SubagentStop":
        message = data.get("last_assistant_message", "")
        payload = {
            "stop_hook_active": data.get("stop_hook_active", False),
            "message_length": len(message) if isinstance(message, str) else 0,
        }
        if not payload["message_length"]:
            report = _handed_back_report(data.get("agent_transcript_path"))
            if report is not None:
                payload["message_length"] = len(report)
                payload["handed_back"] = True
        return payload

    if event_type == "UserPromptSubmit":
        prompt = data.get("prompt", "")
        return {
            "prompt_length": len(prompt) if isinstance(prompt, str) else 0,
            "prompt_preview": prompt[:100] if isinstance(prompt, str) else "",
        }

    if event_type == "UserPromptExpansion":
        # Which skill or command was typed, and where it comes from. The
        # arguments and the prompt are the user's own words and stay out of
        # this record. A field the input did not carry as text is left out.
        payload = {}
        for field in ("command_name", "command_source", "expansion_type"):
            value = data.get(field)
            if isinstance(value, str):
                payload[field] = value[:200]
        return payload

    if event_type == "Notification":
        message = data.get("message", "")
        return {
            "notification_type": data.get("notification_type", ""),
            "title": data.get("title", ""),
            "message_length": len(message) if isinstance(message, str) else 0,
        }

    if event_type == "PermissionRequest":
        suggestions = data.get("permission_suggestions", [])
        return {
            "tool_name": data.get("tool_name", ""),
            "suggestion_count": len(suggestions) if isinstance(suggestions, list) else 0,
        }

    if event_type == "PreCompact":
        return {
            "trigger": data.get("trigger", ""),
            "has_custom_instructions": bool(data.get("custom_instructions")),
        }

    return {}


def _session_end_tool_summary(session_id: str) -> dict:
    """Read back hook-events.jsonl to produce a tool usage summary for SessionEnd.

    An empty ``session_id`` reports nothing rather than falling through to the
    store's ambient chain, which resolves from ``IVY_SESSION_ID`` or the
    workspace session file and can therefore name a *concurrent* session. This
    summary is reported as fact about the session that is ending, so the wrong
    session's tool counts are worse than none.

    Args:
        session_id: The ``session_id`` the SessionEnd payload carried.

    **Every generation is read, not just the live file.** ``HOOK_EVENTS``
    rotates at 5 MB into ``hook-events.jsonl.1`` … ``.<backups>``, so a
    summary that read only the current file described the session's tail and
    called it the session -- and the busier the session, the less of it was
    counted. The generations are walked oldest first, current file last, which
    is the order they were written in.

    An unreadable generation is skipped rather than fatal: a partial count is
    closer to the truth than none, and the alternative is one bad file erasing
    a whole session's summary.

    Returns:
        ``{"tool_summary": {...}, "total_tool_calls": N}``, or ``{}`` when the
        session is unnamed, no events file exists, or no tool was called.
    """
    if not session_id:
        return {}
    if not _HAS_HOOK_UTILS:
        return {}
    from lib.side_state import HOOK_EVENTS, side_state

    events_file = side_state({"session_id": session_id}).path(HOOK_EVENTS)
    if events_file is None:
        return {}
    backups = HOOK_EVENTS.rotate[1] if HOOK_EVENTS.rotate else 0
    generations = [
        events_file.with_name(f"{events_file.name}.{i}")
        for i in range(backups, 0, -1)
    ]
    generations.append(events_file)

    tool_counts = collections.Counter()
    for path in generations:
        try:
            text = path.read_text()
        except OSError:
            continue
        for line in text.splitlines():
            try:
                evt = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(evt, dict) and evt.get("event_type") == "PreToolUse":
                tool_name = (evt.get("payload") or {}).get("tool_name", "?")
                tool_counts[tool_name] += 1
    if not tool_counts:
        return {}
    return {
        "tool_summary": dict(tool_counts.most_common(10)),
        "total_tool_calls": sum(tool_counts.values()),
    }


def _handle_mcp_health_circuit_breaker(
    tool_name: str,
    hook_input: dict | None = None,
    compose=None,
    notice: str | None = None,
) -> None:
    """Increment the MCP health failure counter for ivy tools and warn when threshold is reached.

    Args:
        tool_name: Name of the tool whose call just failed.
        hook_input: Parsed stdin payload from the spawning ``observe.py``
            invocation. Threaded through to ``bump_mcp_failures`` so the
            circuit-breaker counter writes to the *current* session's slot
            instead of the workspace-shared file (which can hold a sibling
            session's id under concurrent Claude Code sessions).
        compose: ``main``'s composer, folding any unfinished-run lines in front
            of a status line. This is the ONE emit in ``main`` that can happen
            before the tail, so the reconcile's output has to ride it or ride
            nothing — a second ``print`` here is the two-envelopes defect
            ``tests/test_single_envelope.py`` exists to catch.
        notice: The reconcile's model notice, appended below the recovery
            advisory rather than replacing it: a dying server and a hook whose
            gate never ran are two separate things the model needs.
    """
    if "ivy" not in tool_name.lower():
        return

    if not _HAS_HOOK_UTILS:
        return

    try:
        state = {"consecutive_failures": bump_mcp_failures(hook_input)}

        if state["consecutive_failures"] >= MAX_CONSECUTIVE_MCP_FAILURES:
            status = (
                f"[ivy-health] {state['consecutive_failures']} consecutive "
                "MCP tool failures — server may be crashed"
            )
            advisory = (
                f"[ivy-health] WARNING: {state['consecutive_failures']} "
                "consecutive MCP tool failures. The MCP server may be "
                "crashed. Ask the user to run /mcp to reconnect. "
                "If that fails, run the triage workflow to diagnose."
            )
            emit_hook_output(
                "PostToolUseFailure",
                system_message=compose(status) if compose else status,
                additional_context="\n\n".join(x for x in (advisory, notice) if x),
            )
    except Exception as exc:
        # The run goes on to its own line, which this warning rides, so a failed
        # count or a lost crash warning is said rather than swallowed. A failure
        # inside the emit itself, once it has begun, leaves no line ahead: the
        # warning is then counted on the outcome record's end row alone, since a
        # second envelope on this stream is the defect the single-envelope tests
        # exist to catch.
        push_warning(
            "[ivy-obs] _handle_mcp_health_circuit_breaker: "
            f"the MCP failure check did not finish ({type(exc).__name__}: {exc}); "
            "this failure may be uncounted and a server-may-be-crashed warning lost"
        )


def _reconcile_unfinished(data: dict, event: str) -> "tuple[list[str], str | None]":
    """Notice this session's killed hook runs, and say so on this envelope.

    A hook cannot report its own timeout, so the report comes from the next
    observer run: it writes the ``overdue`` row and hands back the lines the
    user must see and the paragraph the model should have (hook-review ticket
    38, from ticket 12's rulings).

    Degraded mode reconciles nothing and says nothing about it — ``lib`` is the
    import that failed, so there is no reconcile to attempt and no absence to
    report.

    Args:
        data: The parsed stdin payload.
        event: This run's hook event.

    Returns:
        ``(lines, notice)`` — unfilterable user lines, and the model notice or
        None.
    """
    if not _HAS_HOOK_UTILS:
        return [], None
    try:
        result = reconcile(data, manifest=_MANIFEST)
    except BaseException as exc:  # noqa: BLE001 - observability never fails a hook
        return [f"[ivy-hook] reconcile skipped: {type(exc).__name__}: {exc}"[:200]], None
    lines = user_lines(result.found)
    if result.skipped:
        lines.append(f"[ivy-hook] {result.skipped}")
    # ``pending`` carries the runs an earlier, ineligible event found (Stop,
    # SessionEnd): this event may be the first that can tell the model.
    return lines, model_notice([*result.found, *result.pending], data, event)


def main():
    parser = _ReportingParser()
    parser.add_argument("--event", required=True)
    try:
        args = parser.parse_args()
    except _ArgvError as exc:
        # Exit 0 with the message on stdout, not argparse's exit 2: see
        # _ReportingParser. The event is whatever _event_from_argv could
        # salvage, which is the fallback when --event is the broken part.
        _emit_status(_event_from_argv(), f"[ivy-hook] ERROR observe: {exc}")
        return 0

    if args.event not in _KNOWN_EVENTS:
        # Warned before the disabled check below, so the line survives on
        # every path out of this function. It used to print to stderr only,
        # which the runtime shows nobody on a hook that exits 0 -- so an event
        # this script does not understand was reported to no one.
        _warn(
            f"[ivy-obs] unknown event type: {args.event}; "
            f"emitting under {_safe_event(args.event)}"
        )

    if not plugin_flag("observability_enabled", "IVY_OBSERVABILITY_ENABLED", True):
        _emit_noop_line(
            args.event,
            "observability disabled (IVY_OBSERVABILITY_ENABLED or the "
            "observability_enabled option is off)",
        )
        return 0

    from lib.log_event import log_event
    from lib.hook_utils import read_stdin

    data = read_stdin()
    session_id = data.get("session_id", "")
    tool_name = data.get("tool_name", "")

    # Every run reconciles: any event of the session is a chance to notice a
    # killed hook, and what it finds rides whatever envelope this run emits.
    lines, notice = _reconcile_unfinished(data, args.event)

    def compose(status: str) -> str:
        """Put the unfinished-run lines in front of whatever this run says.

        One envelope carries everything this process has to say, so the lines
        are folded into it rather than printed beside it.
        """
        return "; ".join([*lines, status]) if lines else status

    payload = _build_payload(args.event, data)

    # Every row names the agent its event's input names: the id and the type as
    # carried, each empty when the input carries none. Added here, where every
    # event's row passes, rather than event by event.
    payload.update(payload_agent(data))

    # Every other field here is read by name, so a field the runtime never sends is
    # indistinguishable from one it sends empty -- the archive can then only report
    # what this hook chose to look for, never what arrived. Recording the raw key set
    # is the only way to answer "does this event carry X?" without hand-feeding the
    # hook a payload, which is the failure mode behind every systemic hook defect
    # found so far.
    if os.environ.get("IVY_OBSERVABILITY_RAW_KEYS"):
        payload["input_keys"] = sorted(k for k in data if isinstance(k, str))

    # `log_event` returns the file it wrote, or None -- an unattributable run
    # (hook-review ticket 44) or a failed write, each with its own warning on
    # this envelope. The line below says which happened instead of claiming a
    # row that was never written.
    logged = log_event(args.event, session_id, payload)

    if args.event == "PostToolUseFailure":
        _handle_mcp_health_circuit_breaker(
            tool_name, hook_input=data, compose=compose, notice=notice
        )

    if not (_HAS_HOOK_UTILS and has_emitted()):
        # The circuit breaker above emits `[ivy-health]` once the MCP server has
        # failed MAX_CONSECUTIVE_MCP_FAILURES times, and that envelope carries
        # the recovery advisory in additionalContext. Emitting this logging
        # confirmation as well put two envelopes on one stdout stream, precisely
        # when the server was dying. The health warning is the one worth keeping
        # -- which is why it is handed `compose` and `notice` above rather than
        # being followed by a second emit of them here.
        verb = "logged" if logged is not None else "not logged"
        _emit_status(
            args.event,
            compose(f"[ivy-obs] {args.event} {verb} for {tool_name or 'lifecycle'}"),
            additional_context=notice,
        )
    return 0


def _event_from_argv() -> str:
    """Resolve the registered event for the crash guard, before argparse runs.

    The guard installs around ``main()``, so it cannot wait for argparse to
    parse ``--event``. Scanned rather than parsed, and validated against
    ``_KNOWN_EVENTS`` so a malformed argv cannot hand ``emit_hook_output`` a bad
    event name from inside the guard. ``PostToolUse`` is the fallback because it
    is by far this script's most frequent registration and is one of the events
    that accepts a hookSpecificOutput envelope.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _KNOWN_EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _KNOWN_EVENTS:
            return arg[8:]
    return "PostToolUse"


if __name__ == "__main__":
    # Degraded mode must survive: when lib.hook_utils could not be imported
    # there is no guard to install, so this branch installs its own.
    #
    # The second half of that comment used to read "and main() still logs to
    # JSONL". **It does not, and never has** (measured 2026-09-21, hook-review
    # ticket 28): `main()` reaches `from lib.log_event import log_event`, and
    # `lib/log_event.py` imports `lib.hook_utils` at module level -- the very
    # import that failed to get here -- so degraded mode raises `ImportError`
    # before a single row is written. What degraded mode can still do is emit,
    # which is what the guard below is for and what the enabled path is now
    # worth: it reports the broken library instead of dying silently.
    if _HAS_HOOK_UTILS:
        run_hook_main(_event_from_argv, main)
    else:
        # The degraded branch is its own crash guard, in `run_hook_main`'s
        # shape: report on stdout and exit 0, because the runtime discards a
        # hook's output on a non-zero exit and a dead hook would otherwise
        # look exactly like one that never fired. `lib.hook_utils` is the
        # import that already failed here, so `sys.exit(0)` is deliberate --
        # this path cannot reach the shared guard.
        try:
            main()
        except BaseException as exc:  # noqa: BLE001 - last line of defence
            _emit_degraded(
                f"[ivy-hook] ERROR observe (degraded): "
                f"{type(exc).__name__}: {exc}"[:200]
            )
            sys.stderr.write(
                f"[ivy-hook] ERROR observe (degraded): "
                f"{type(exc).__name__}: {exc}\n"
            )
            sys.exit(0)
