"""The wire probe's judge: what a Probe record says about the plugin.

One call, :func:`judge`, reads a Probe record (the run directory a recording left), the session's
transcripts under Claude Code's projects folder and, for a case run in a live directory, the
files its checks name there. It writes ``verdict.json`` into the record and returns the verdict,
the exit code and the lines that report it.

The exit codes are the command line's: 0 PASS, 1 FAIL (the plugin loaded and the run did not do
what its case expects: an expectation unmet, or a recording error), 2 VOID (the run says nothing
about the plugin), 3 INCONCLUSIVE (the turn cap or the clock ended it).

The record is read in one order, the same for every saved record, from what it holds: a record
that cannot be read, then a failed pre-launch check, then the VOID causes (the plugin did not
load, a rate limit, a session that was not ready, the operator's interrupt, a recording that did
not finish), then a recording error, a failed seed and the clock, and only then the delivery and
the checks.

The names of a case file's grammar that the checks read (``TURN_ITEM_KEYS``, ``turn_items``,
``run_wide_items``) live in ``_case_format``, which a case's loading imports too.
"""

from __future__ import annotations

import glob
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._case_format import (
    INTERRUPTED_BY_THE_OPERATOR,
    STATE_ROW,
    TERMINAL_LINE,
    TURN_ITEM_KEYS,
    WAS_LINE,
    WAS_ROW,
    recording_error_text,
    run_wide_items,
    turn_items,
)

EXIT_PASS, EXIT_FAIL, EXIT_VOID, EXIT_INCONCLUSIVE = 0, 1, 2, 3

#: The ``run.json`` keys the judge cannot read a record without.
_NEEDED_KEYS = ("session_id", "tokens", "expect", "plugin_name", "cwd")

_HOOK_LINE = re.compile(r'"Hook ([A-Za-z]+):?([^ ]*) \(([A-Za-z]+)\) (\w+)')
_REJECT_WORDS = re.compile(
    r"validation failed|failed to run|not allowed|rejected|invalid", re.I
)


@dataclass(frozen=True)
class ProbeVerdict:
    """What :func:`judge` found.

    Attributes:
        verdict: ``PASS``, ``VOID``, ``INCONCLUSIVE``, or ``FAIL`` with its reason in parentheses.
        exit_code: The exit code the command line ends with.
        lines: The lines that report it, in the order the command line prints them.
    """

    verdict: str
    exit_code: int
    lines: tuple[str, ...]


def _transcripts(cwd: str, sid: str, projects: Path) -> tuple[Path | None, list[Path]]:
    escaped = re.sub(r"[/.]", "-", cwd)
    parent = projects / escaped / f"{sid}.jsonl"
    if not parent.exists():
        hits = glob.glob(str(projects / "*" / f"{sid}.jsonl"))
        parent = Path(hits[0]) if hits else None
    subagents: list[Path] = []
    if parent is not None:
        subagents = sorted(
            Path(p) for p in glob.glob(str(parent.parent / sid / "subagents" / "*.jsonl"))
        )
    return parent, subagents


#: The ``rate_limit_event`` statuses under which a request still goes through. Every healthy
#: stream holds such rows, so the event's presence says nothing; any status outside these two is
#: one this harness has never seen let a request through.
_RATE_LIMIT_PASSES = ("allowed", "allowed_warning")


def _scan_stream(stream: Path, name: str) -> dict:
    info: dict = {"plugin_loaded": False, "result_subtype": None, "num_turns": None, "rate_limited": []}
    if not stream.exists():
        return info
    for number, line in enumerate(stream.open(errors="replace"), 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            plugins = event.get("plugins") or []
            names = [p.get("name") if isinstance(p, dict) else str(p) for p in plugins]
            info["plugins"] = names
            info["plugin_loaded"] = name in names
            tools = event.get("tools") or []
            info["has_lsp_tool"] = "LSP" in tools
            info["mcp_servers"] = event.get("mcp_servers")
            info["permission_mode"] = event.get("permissionMode")
        elif event.get("type") == "result":
            info["result_subtype"] = event.get("subtype")
            info["num_turns"] = event.get("num_turns")
            info["result_text"] = (event.get("result") or "")[:400]
        elif event.get("type") == "rate_limit_event":
            limit = event.get("rate_limit_info")
            status = limit.get("status") if isinstance(limit, dict) else None
            if status not in _RATE_LIMIT_PASSES:
                info["rate_limited"].append((number, status))
    return info


def _void_causes(out: Path, stream: dict, expect: dict) -> list[str]:
    """Return why a run says nothing about the plugin, one line per cause.

    Two causes, beyond a plugin that did not load:

    * a rate limit -- a ``rate_limit_event`` whose status is outside
      :data:`_RATE_LIMIT_PASSES`, whatever the case expects;
    * readiness -- ``expect.ready`` names ``servers`` that must be ``connected`` in the stream's
      ``init`` event (by their own name, or the full ``plugin:<plugin>:<server>`` one) and
      ``lines``, regexes that must each match a line of the run's ``debug.txt``. That file logs a
      hook's output as JSON, so a double quote in a start line is stored as ``\\"`` there.

    Args:
        out: The run directory.
        stream: What :func:`_scan_stream` read.
        expect: The case's ``expect`` block.

    Returns:
        The causes, in the order above; empty when the run can be scored.
    """
    causes = [
        f"rate limit: status {status!r} at stream.jsonl:{number}"
        for number, status in stream.get("rate_limited") or []
    ]
    ready = expect.get("ready") or {}
    listed = [s for s in stream.get("mcp_servers") or [] if isinstance(s, dict)]
    for server in ready.get("servers") or []:
        statuses = [
            s.get("status")
            for s in listed
            if s.get("name") == server or str(s.get("name")).endswith(":" + server)
        ]
        if not statuses:
            causes.append(f"not ready: MCP server {server!r} is not listed in init")
        elif "connected" not in statuses:
            causes.append(f"not ready: MCP server {server!r} is {statuses[0]!r} in init, not 'connected'")
    unmatched = list(ready.get("lines") or [])
    if unmatched:
        debug = out / "debug.txt"
        if not debug.exists():
            return causes + ["not ready: debug.txt not found, so no start line can be read"]
        for line in debug.open(errors="replace"):
            unmatched = [pattern for pattern in unmatched if not re.search(pattern, line)]
            if not unmatched:
                break
        causes += [f"not ready: no line of debug.txt matches /{pattern}/" for pattern in unmatched]
    return causes


def _ending_causes(out: Path, meta: dict, error: dict | None) -> list[str]:
    """Return why the way the recording ended says nothing about the plugin, one line per cause.

    The operator interrupted it, or it never finished: a session was launched (the record holds an
    event stream) and ``run.json`` has no ``ended_at``. A recording that is killed outright leaves
    exactly that, and its cause is unknown.

    Args:
        out: The run directory.
        meta: Its ``run.json``.
        error: Its ``recording_error``, or ``None``.

    Returns:
        The causes; empty when the recording ended as one the judge can read.
    """
    if error is not None and error.get("kind") == INTERRUPTED_BY_THE_OPERATOR:
        return ["recording interrupted by the operator"]
    launched = (out / "stream.jsonl").exists() or (out / "seed-stream.jsonl").exists()
    if launched and "ended_at" not in meta:
        return ["the recording did not finish"]
    return []


def _count_results(stream: Path) -> int:
    """Return how many ``result`` events, one per answered turn, an event stream holds."""
    if not stream.exists():
        return 0
    count = 0
    for line in stream.open(errors="replace"):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            count += 1
    return count


def _clock(out: Path, meta: dict) -> tuple[str, int, str] | None:
    """Return what the clock made of a run that ended: its verdict, exit code and reason.

    A one-shot run killed at its wall clock (``returncode`` -1) and a sent message with no result
    are INCONCLUSIVE: the clock ended the work before it finished. So is a session that would not
    exit (``returncode`` null) when the record cannot show that every sent message got its result.
    When it can, the session not exiting is the run's own failure. A message has its result when
    the main stream holds as many ``result`` events as ``messages`` lists.

    Args:
        out: The run directory.
        meta: Its ``run.json``.

    Returns:
        ``(verdict, exit code, reason)``, or ``None`` when the clock has nothing to say.
    """
    if "returncode" not in meta:
        return None
    returncode = meta["returncode"]
    sent = meta.get("messages")
    answered = _count_results(out / "stream.jsonl")
    if returncode == -1:
        return "INCONCLUSIVE", EXIT_INCONCLUSIVE, "the session was killed at its wall clock (returncode -1)"
    if isinstance(sent, list) and answered < len(sent):
        named = meta.get("no_result")
        if isinstance(named, dict):
            why = f"message {named.get('message')} ({named.get('line')!r}) got no result"
        else:
            why = f"{answered} of {len(sent)} sent message(s) got a result"
        return "INCONCLUSIVE", EXIT_INCONCLUSIVE, why
    if returncode is None:
        if not isinstance(sent, list):
            why = "the session did not exit, and the record cannot show that every sent message got its result"
            return "INCONCLUSIVE", EXIT_INCONCLUSIVE, why
        why = "every sent message got its result, and the session did not exit within 60 s of its last message"
        return "FAIL (the session did not exit within 60 s of its last message)", EXIT_FAIL, why
    return None


def _scan_debug(debug: Path, tokens: list[str], expect: dict) -> dict:
    found: dict = {"emissions": [], "rejections": []}
    if not debug.exists():
        return found
    event = expect.get("event")
    hook = expect.get("hook")
    for number, line in enumerate(debug.open(errors="replace"), 1):
        if "Hook " not in line and not _REJECT_WORDS.search(line):
            continue
        match = _HOOK_LINE.search(line)
        relevant = any(t in line for t in tokens)
        if hook and hook in line:
            relevant = True
        if match and event and match.group(3) == event and (hook is None or hook in line):
            relevant = relevant or "success" in line
        if not relevant:
            continue
        cite = f"debug.txt:{number}"
        if _REJECT_WORDS.search(line) and (event is None or event in line):
            found["rejections"].append((cite, line.strip()[:220]))
        elif match:
            found["emissions"].append((cite, match.group(0), any(t in line for t in tokens)))
    return found


def _scan_transcript(path: Path, tokens: list[str], expect: dict) -> list[dict]:
    rows: list[dict] = []
    event = expect.get("event")
    for number, line in enumerate(path.open(errors="replace"), 1):
        has_token = any(t in line for t in tokens)
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            if has_token:
                rows.append({"line": number, "kind": "unparsable", "token": True})
            continue
        attachment = record.get("attachment") or {}
        kind = attachment.get("type")
        if kind == "hook_additional_context" and has_token:
            rows.append(
                {
                    "line": number,
                    "kind": "DELIVERY",
                    "hook_name": attachment.get("hookName"),
                    "token": True,
                }
            )
        elif kind == "hook_success" and (
            has_token or (event and attachment.get("hookEvent") == event)
        ):
            rows.append(
                {
                    "line": number,
                    "kind": "emission(hook_success)",
                    "hook_name": attachment.get("hookName"),
                    "exit": attachment.get("exitCode"),
                    "token": has_token,
                }
            )
        elif kind == "diagnostics":
            rows.append({"line": number, "kind": "DELIVERY(diagnostics)", "token": has_token})
        elif has_token:
            message = record.get("message") if isinstance(record.get("message"), dict) else {}
            role = message.get("role")
            if role == "assistant":
                rows.append({"line": number, "kind": "model quoted the token", "token": True})
            elif role == "user":
                rows.append({"line": number, "kind": "user-turn (leak?)", "token": True})
            else:
                rows.append({"line": number, "kind": f"type={record.get('type')}", "token": True})
        if record.get("type") == "assistant":
            content = (record.get("message") or {}).get("content") or []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    if block.get("name") == "Read":
                        rows.append({"line": number, "kind": "Read call", "token": False})
    return rows


_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.S)
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_PEER_ROW_PREFIX = "Another Claude session sent a message"


def _is_sent(content: str, message: str) -> bool:
    """True when a user row's ``content`` is ``message`` as the CLI records it.

    A prose message is recorded as itself. A typed line is recorded in the ``<command-name>`` /
    ``<command-args>`` form, under the command's full name, so ``/demo status`` matches
    ``/some-plugin:demo`` with the arguments ``status``.
    """
    if content == message:
        return True
    name = _COMMAND_NAME.search(content)
    if name is None or not message.startswith("/"):
        return False
    typed, _, typed_args = message[1:].partition(" ")
    args = _COMMAND_ARGS.search(content)
    return name.group(1).lstrip("/").rsplit(":", 1)[-1] == typed.rsplit(":", 1)[-1] and (
        args.group(1).strip() if args else ""
    ) == typed_args.strip()


def _excerpt(text: str) -> str:
    return " ".join(text.split())[:160]


def _case_turns(transcript: Path, messages: list[str], seed: str | None = None) -> dict:
    """Split a parent transcript into the turns of the case's own messages.

    A turn starts at the user row of one of ``messages``, matched in order, and ends at the next
    user row that starts a turn of anyone's. A count of ``result`` events cannot stand in for
    this: a peer session's message takes a turn of its own, and a reply to it would otherwise be
    read as the case's.

    Rows the CLI writes for itself start no turn: a skill body or a tool result (list content),
    a local command's caveat and output, a compaction summary, a classifier notice.

    Args:
        transcript: The parent session's transcript.
        messages: The lines the run sent, as its ``run.json`` recorded them.
        seed: The seed prompt of a two-phase case, which the harness also sent.

    Returns:
        ``turns`` maps a message's number (from 1) to its ``line`` and its ``blocks``: what the
        session said (``text``) and called (``tool_use``, with ``name`` and ``input``), in order,
        each with its transcript line. A ``thinking`` block is not something the session said.
        ``missing`` lists the messages no row was found for. ``not_sent`` lists input the case did
        not send, each with its ``line``, a ``text`` excerpt and its ``form``: ``own turn`` (a
        peer's message that took a turn), ``inside a turn`` (one queued and absorbed while a turn
        ran) or ``unrecognised``.
    """
    turns: dict[int, dict] = {}
    not_sent: list[dict] = []
    queued: list[tuple[int, str]] = []
    took_a_turn: list[str] = []
    current: dict | None = None
    upcoming = 0
    seed_pending = seed is not None
    for number, line in enumerate(transcript.open(errors="replace"), 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if kind == "queue-operation":
            content = record.get("content")
            if (
                record.get("operation") == "enqueue"
                and isinstance(content, str)
                and content != seed
                and content not in messages
            ):
                queued.append((number, content))
            continue
        message = record.get("message") if isinstance(record.get("message"), dict) else {}
        content = message.get("content")
        if kind == "user" and isinstance(content, str):
            origin = record.get("origin") if isinstance(record.get("origin"), dict) else {}
            from_peer = (
                record.get("turnOrigin") == "peer"
                or origin.get("kind") == "peer"
                or content.startswith(_PEER_ROW_PREFIX)
            )
            if not from_peer and (
                record.get("isMeta")
                or record.get("isCompactSummary")
                or content.startswith("<local-command-")
            ):
                continue
            current = None
            if from_peer:
                took_a_turn.append(content)
                not_sent.append({"line": number, "form": "own turn", "text": _excerpt(content)})
                continue
            if seed_pending and content == seed:
                seed_pending = False
                continue
            match = next(
                (i for i in range(upcoming, len(messages)) if _is_sent(content, messages[i])), None
            )
            if match is None:
                took_a_turn.append(content)
                not_sent.append({"line": number, "form": "unrecognised", "text": _excerpt(content)})
                continue
            upcoming = match + 1
            current = turns[match + 1] = {"line": number, "blocks": [], "hooks": [], "results": []}
            continue
        if current is None or record.get("isSidechain") is True:
            continue
        if kind == "attachment":
            # A hook's user line (its systemMessage), naming its event and the call it fired on.
            attachment = record.get("attachment")
            if not isinstance(attachment, dict):
                continue
            text = attachment.get("content")
            if attachment.get("type") == "hook_system_message" and isinstance(text, str):
                current["hooks"].append(
                    {
                        "line": number,
                        "event": str(attachment.get("hookEvent") or ""),
                        "tool_use_id": str(attachment.get("toolUseID") or ""),
                        "text": text,
                    }
                )
            continue
        if kind == "user" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    current["results"].append(
                        {
                            "line": number,
                            "tool_use_id": str(block.get("tool_use_id") or ""),
                            "is_error": block.get("is_error") is True,
                            "text": _result_text(block.get("content")),
                        }
                    )
            continue
        if kind != "assistant" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                current["blocks"].append({"line": number, "type": "text", "text": block["text"]})
            elif block.get("type") == "tool_use":
                current["blocks"].append(
                    {
                        "line": number,
                        "type": "tool_use",
                        "id": str(block.get("id") or ""),
                        "name": block.get("name") or "",
                        "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    }
                )
    # A queued message that took a turn is already named at its own row, which quotes it.
    for number, content in queued:
        if not any(content in row for row in took_a_turn):
            not_sent.append({"line": number, "form": "inside a turn", "text": _excerpt(content)})
    not_sent.sort(key=lambda entry: entry["line"])
    missing = [n for n in range(1, len(messages) + 1) if n not in turns]
    return {"turns": turns, "missing": missing, "not_sent": not_sent}


def _said_before(turn: dict, item: dict) -> list[dict]:
    """Return the turn's text blocks that ``item`` reads.

    All of them, or with ``before_first_tool_call`` only those the session wrote before its first
    tool call. A call to a tool in ``ignore_tools`` is not that first call: a case uses it for a
    call the session cannot avoid making first, such as loading the skill that teaches the line
    under test.
    """
    ignored = item.get("ignore_tools") or []
    blocks = []
    for block in turn["blocks"]:
        if block["type"] == "text":
            blocks.append(block)
        elif item.get("before_first_tool_call") and not any(
            _tool_matches(block["name"], tool) for tool in ignored
        ):
            break
    return blocks


def _find_said(blocks: list[dict], item: dict) -> dict | None:
    """Return the first text block that holds ``item``'s ``regex`` or ``contains``, if any.

    Each block is searched on its own, so a hit cites one transcript line; ``^`` and ``$`` match
    at line boundaries inside it. The text is the decoded block, where a double quote is itself.
    """
    for block in blocks:
        if "regex" in item:
            if re.search(item["regex"], block["text"], re.MULTILINE):
                return block
        elif item["contains"] in block["text"]:
            return block
    return None


#: How a backstop's deny reason starts, 34's (the orchestrator not loaded) and 39's (the row not
#: written) alike: a call whose result is an error carrying it was held, and did not run (37's R8).
_BACKSTOP_DENY = "[ivy-entry] Denied:"
_IVY_TOOLS = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
#: A plugin specialist or critic, the dispatches the classification backstop holds; the read-back
#: auditor is neither.
_PLUGIN_AGENT = re.compile(r"^(?:panther-ivy-plugin:)?(?:ivy-[a-z-]+-agent|g-[a-z-]+-critic)$")


def _is_classification_append(block: dict) -> bool:
    """True when a ``tool_use`` block appends a prose turn's classification row."""
    tool_input = block["input"]
    if not block["name"].endswith("ivy_workflow_state"):
        return False
    if tool_input.get("action") != "append_journal" or tool_input.get("event_type") != "progress":
        return False
    state = tool_input.get("state")
    if isinstance(state, str):
        try:
            state = json.loads(state)
        except ValueError:
            return False
    return isinstance(state, dict) and state.get("kind") == "classification"


def _ends_the_hook_window(block: dict) -> bool:
    """True for an ivy-tools call other than the classification append, or a plugin agent's dispatch."""
    if block["name"].startswith(_IVY_TOOLS):
        return not _is_classification_append(block)
    if block["name"] == "Agent":
        return bool(_PLUGIN_AGENT.match(str(block["input"].get("subagent_type") or "")))
    return False


def _hook_window(turn: dict) -> tuple[int | None, int]:
    """Where a ``before_first_ivy_call_that_ran`` item's window ends, and how many held calls came first.

    The window ends at the first ivy-tools call other than the classification append, or the
    first plugin agent's dispatch, that ran: at its first PreToolUse hook line, the moment it
    started (its result's line when no hook spoke, its call's when it has neither). Not at its
    ``tool_use`` row: the model sends several calls in one message, and they run one after the
    other, so a call written before the append can start after the append's PostToolUse lines
    (read in ``wnl15-r2-route-1-20261104-143332``, transcript lines 102-170). A call whose result is
    an error carrying a backstop's deny reason was held and does not end it (37's R8); those that
    came before the end are counted, and the count is reported, not judged.

    Returns:
        ``(end line or None when no such call ran, held calls before it)``.
    """
    starts: dict[str, int] = {}
    for hook in turn["hooks"]:
        if hook["event"] == "PreToolUse" and hook["tool_use_id"]:
            starts.setdefault(hook["tool_use_id"], hook["line"])
    results = {result["tool_use_id"]: result for result in turn["results"]}
    ran: list[int] = []
    held: list[int] = []
    for block in turn["blocks"]:
        if block["type"] != "tool_use" or not _ends_the_hook_window(block):
            continue
        result = results.get(block.get("id", ""))
        fallback: int = result["line"] if result is not None else block["line"]
        start: int = starts.get(block.get("id", ""), fallback)
        if result is not None and result["is_error"] and _BACKSTOP_DENY in result["text"]:
            held.append(start)
        else:
            ran.append(start)
    end = min(ran) if ran else None
    return end, sum(1 for line in held if end is None or line < end)


def _check_hook_item(parent: Path, turn: dict, key: str, item: dict, head: str) -> tuple[bool, str]:
    """Check a ``hook_says`` or ``hook_lacks`` item against the user lines the turn's hooks wrote.

    A hook's ``systemMessage`` reaches the user and the transcript, as an ``attachment`` row of
    type ``hook_system_message``, and never the model; these items read those rows the way
    ``says`` and ``lacks`` read the session's text. ``before_first_ivy_call_that_ran`` limits a
    ``hook_says`` item to the lines before :func:`_hook_window`'s end.
    """
    hooks = turn["hooks"]
    windowed = key == "hook_says" and item.get("before_first_ivy_call_that_ran")
    end, held = _hook_window(turn) if windowed else (None, 0)
    if end is not None:
        hooks = [hook for hook in hooks if hook["line"] < end]
    hit = _find_said(hooks, item)
    if key == "hook_says":
        if hit is not None:
            found = f"found at {parent.name}:{hit['line']}"
        elif end is not None:
            found = f"not found before {parent.name}:{end}"
        else:
            found = "not found"
        count = f" ({held} call(s) denied first)" if windowed else ""
        return hit is not None, f"{head}: {found}{count}"
    absent = f"present at {parent.name}:{hit['line']}, expected absent" if hit else "absent as expected"
    return hit is None, f"{head}: {absent}"


def _turn_item_label(entry: dict, key: str, item: dict) -> str:
    if key == "calls":
        what = item["tool"] + (f" {json.dumps(item['input'])}" if item.get("input") else "")
    elif key == "transitions":
        what = f"the newest {item.get('last', 3)} phase transitions of {item['journal']}"
        return f"turn {entry['message']} transitions: {what}"
    elif key == "block":
        return f"turn {entry['message']} block {item['check']}"
    else:
        what = f"/{item['regex']}/" if "regex" in item else repr(item["contains"])
        if item.get("before_first_tool_call"):
            what += " before the first tool call"
        if item.get("before_first_ivy_call_that_ran"):
            what += " before the first ivy call that ran"
    return f"turn {entry['message']} {key} {what}"


def _check_turns(out: Path, meta: dict, expect: dict, projects: Path) -> list[tuple[bool, str]]:
    """Check ``expect.turns``: what the session said and called in one message's turn.

    Each entry names a ``message`` (the number of a sent message, from 1) and any of:

    * ``says`` -- items the turn's own text must hold, each ``{"regex": ...}`` or
      ``{"contains": ...}``;
    * ``lacks`` -- the same items, which the turn's text must not hold;
    * ``calls`` -- ``{"tool", "input"?, "min"?, "max"?}``: the turn's tool calls of that name (an
      MCP tool by its own name) whose ``input`` values each match the regex given for their key;
    * ``transitions`` -- ``{"journal", "last"?}``: the newest ``last`` (3 by default)
      ``phase_transition`` rows of a journal, which one text block of the turn must name in
      order (:func:`_check_transitions`).

    * ``hook_says`` / ``hook_lacks`` -- the same items, read in the user lines the turn's hooks
      wrote (their ``systemMessage``, which never reaches the model); a ``hook_says`` item may add
      ``before_first_ivy_call_that_ran`` (:func:`_hook_window`), and its line then reports how many
      calls a backstop held first (Workflow Navigation Landing 39, 37's R5 and R8).
    * ``block`` -- ``{"check": "was_row"}`` or ``{"check": "state_row"}``: the block the loop
      closes the turn with, read against the turns before it (:func:`_check_block_item`).

    A ``says`` or ``lacks`` item may add ``before_first_tool_call`` and ``ignore_tools``
    (:func:`_said_before`). Only the parent session's text is read, never a ``thinking`` block.

    An entry may instead hold ``any_of``: a list of branches, each ``{"name"?, "says"?,
    "lacks"?, "calls"?, "transitions"?, "block"?, "files"?, "tool_results"?}``, for a turn with more than
    one right ending. A branch's ``files`` and ``tool_results`` read the whole run, as at
    ``expect`` level, for what one ending leaves and another does not. The entry passes when
    every item of one branch passes, and gives one line: the branch that passed, or each
    branch's first failure.

    The turn is the case's own (:func:`_case_turns`). A message with no row in the transcript
    never ran its turn, so every item addressed to it fails, a ``lacks`` item included: an
    absence cannot be read from a turn that did not happen.
    """
    entries = [
        entry
        for entry in expect.get("turns") or []
        if entry.get("any_of") or any(entry.get(key) for key in TURN_ITEM_KEYS)
    ]
    if not entries:
        return []
    parent, _ = _transcripts(meta.get("cwd", ""), meta.get("session_id", ""), projects)
    unreadable = None
    if not meta.get("messages"):
        unreadable = "the run record holds no messages, so it cannot be read by turn"
    elif parent is None or not parent.exists():
        unreadable = "parent transcript not found"
    results: list[tuple[bool, str]] = []
    if unreadable or parent is None:
        for entry in entries:
            if entry.get("any_of"):
                results.append((False, f"turn {entry['message']} any_of: {unreadable}"))
            else:
                results.extend(
                    (False, f"{_turn_item_label(entry, key, item)}: {unreadable}")
                    for key, item in turn_items(entry)
                )
        return results
    split = _case_turns(parent, meta["messages"], meta.get("seed_message"))
    for entry in entries:
        if entry.get("any_of"):
            results.append(_check_branches(out, meta, projects, parent, split, entry))
        else:
            results.extend(
                _check_turn_item(out, meta, parent, split, entry, key, item)
                for key, item in turn_items(entry)
            )
    return results


def _check_branches(
    out: Path, meta: dict, projects: Path, parent: Path, split: dict, entry: dict
) -> tuple[bool, str]:
    """Check an ``any_of`` entry: it passes when every item of one branch passes.

    A branch's turn items are read in the entry's turn; its ``files`` and ``tool_results`` items
    are judged over the whole run by the checks that judge them at ``expect`` level, and their
    lines say ``run-wide``.

    Args:
        out: The run directory.
        meta: Its ``run.json``.
        projects: Where the session's transcripts are.
        parent: The parent transcript.
        split: :func:`_case_turns`'s reading of it.
        entry: The turn entry, holding ``message`` and ``any_of``.

    Returns:
        ``(ok, line)``: the branch that passed with its items' lines, or, when none did, each
        branch's first failing line.
    """
    head = f"turn {entry['message']} any_of"
    failures = []
    for position, branch in enumerate(entry["any_of"], 1):
        name = branch.get("name") or str(position)
        lines = [
            _check_turn_item(out, meta, parent, split, entry, key, item)
            for key, item in turn_items(branch)
        ]
        run_wide: dict[str, list] = {}
        for key, item in run_wide_items(branch):
            run_wide.setdefault(key, []).append(item)
        lines += [
            (ok, f"run-wide {line}")
            for ok, line in _check_files(out, meta, {"files": run_wide.get("files")})
            + _check_tool_results(out, meta, {"tool_results": run_wide.get("tool_results")}, projects)
        ]
        failed = [line for ok, line in lines if not ok]
        if not failed:
            return True, f'{head}: branch "{name}" passed ({"; ".join(line for _, line in lines)})'
        failures.append(f'branch "{name}": {failed[0]}')
    return False, f"{head}: no branch passed: {'; '.join(failures)}"


def _check_turn_item(
    out: Path, meta: dict, parent: Path, split: dict, entry: dict, key: str, item: dict
) -> tuple[bool, str]:
    """Check one turn item against its message's turn.

    Args:
        out: The run directory, where a ``transitions`` item's journal is.
        meta: Its ``run.json``.
        parent: The parent transcript.
        split: :func:`_case_turns`'s reading of it, every case turn of it, which a ``block`` item
            reads for the turns before its own.
        entry: The turn entry the item belongs to, for its ``message``.
        key: One of ``TURN_ITEM_KEYS``.
        item: The item.

    Returns:
        ``(ok, line)``, the line citing the transcript line it read.
    """
    number = entry["message"]
    head = _turn_item_label(entry, key, item)
    turn = split["turns"].get(number)
    if turn is None and number not in split["missing"]:
        # The record lists only the messages sent, so this one never was.
        return False, f"{head}: message {number} was never sent, so its turn never ran"
    if turn is None:
        return False, f"{head}: message {number} has no row in the transcript, so its turn never ran"
    if key == "transitions":
        return _check_transitions(out, meta, parent, turn, head, item)
    if key in ("hook_says", "hook_lacks"):
        return _check_hook_item(parent, turn, key, item, head)
    if key == "block":
        return _check_block_item(parent, split, number, turn, item, head)
    if key == "calls":
        hits = [
            block
            for block in turn["blocks"]
            if block["type"] == "tool_use"
            and _tool_matches(block["name"], item["tool"])
            and all(
                re.search(pattern, str(block["input"].get(name, "")))
                for name, pattern in (item.get("input") or {}).items()
            )
        ]
        low, high, want = _bounds(item)
        where = f" at {parent.name}:{hits[0]['line']}" if hits else ""
        return (
            len(hits) >= low and (high is None or len(hits) <= high),
            f"{head}: {len(hits)} call(s), expected {want}{where}",
        )
    hit = _find_said(_said_before(turn, item), item)
    if key == "says":
        found = f"found at {parent.name}:{hit['line']}" if hit else "not found"
        return hit is not None, f"{head}: {found}"
    absent = f"present at {parent.name}:{hit['line']}, expected absent" if hit else "absent as expected"
    return hit is None, f"{head}: {absent}"


#: A state as the block names it: workflow, specialist and phase.
_State = tuple[str, str, int]


def _named(match: re.Match[str]) -> _State:
    return match["workflow"], match["specialist"], int(match["phase"])


def _shown(state: _State) -> str:
    workflow, specialist, phase = state
    return f"{workflow} · {specialist} · phase {phase}"


def _last_hit(turn: dict, pattern: re.Pattern[str]) -> tuple[int, re.Match[str]] | None:
    """Return the transcript line and the match of ``pattern``'s last hit in the turn's text, if any."""
    last = None
    for block in turn["blocks"]:
        if block["type"] == "text":
            for match in pattern.finditer(block["text"]):
                last = (block["line"], match)
    return last


def _earlier_state(split: dict, number: int) -> tuple[int, int, _State] | None:
    """Return the last state row a case turn before ``number`` showed: its message, line and state.

    The nearest earlier turn that shows one gives it, so a turn that printed no block passes the
    state row before it through unchanged.
    """
    for earlier in sorted((n for n in split["turns"] if n < number), reverse=True):
        hit = _last_hit(split["turns"][earlier], STATE_ROW)
        if hit is not None:
            return earlier, hit[0], _named(hit[1])
    return None


def _check_block_item(
    parent: Path, split: dict, number: int, turn: dict, item: dict, head: str
) -> tuple[bool, str]:
    """Check a ``block`` item against the block the loop closed message ``number``'s turn with.

    ``was_row``: a ``Was`` row is present exactly when the turn's last state row differs in
    workflow, specialist or phase from the last state row an earlier case turn showed, and then
    the turn's last ``Was`` row names that earlier state. With no earlier state row there is no
    ``Was`` row. A turn that shows no state row of its own passes only with no ``Was`` row; the
    missing state row is a ``says`` item's to report.

    ``state_row``: on a turn whose text holds a terminal-state line, the turn's last state row
    names the workflow and the phase of the turn's last such line. A turn with none passes, and
    its line says so.

    Args:
        parent: The parent transcript, for the lines the result cites.
        split: :func:`_case_turns`'s reading of it.
        number: The item's message.
        turn: That message's turn.
        item: The item, ``{"check": "was_row"}`` or ``{"check": "state_row"}``.
        head: The item's label.

    Returns:
        ``(ok, line)``, the line naming the states compared and the transcript lines they are at.
    """

    def at(line: int) -> str:
        return f"{parent.name}:{line}"

    row = _last_hit(turn, STATE_ROW)
    if item["check"] == "state_row":
        terminal = _last_hit(turn, TERMINAL_LINE)
        if terminal is None:
            return True, f"{head}: no terminal-state line in the turn, so nothing to agree with"
        line, match = terminal
        said = f"[ivy-{match['workflow']}] Phase {match['phase']}"
        if row is None:
            return False, f"{head}: the terminal-state line at {at(line)} ({said}) has no state row in the turn"
        state = _named(row[1])
        agrees = state[0] == match["workflow"] and state[2] == int(match["phase"])
        verb = "agrees with" if agrees else "does not agree with"
        return agrees, (
            f"{head}: the state row at {at(row[0])} ({_shown(state)}) {verb} the terminal-state line "
            f"at {at(line)} ({said})"
        )
    was = _last_hit(turn, WAS_LINE)
    if row is None:
        if was is None:
            return True, f"{head}: no state row and no Was row in the turn"
        return False, f"{head}: a Was row at {at(was[0])}, but the turn shows no state row"
    state = _named(row[1])
    earlier = _earlier_state(split, number)
    if earlier is None:
        if was is None:
            return True, f"{head}: the state row at {at(row[0])} is the first one shown, and there is no Was row"
        return False, f"{head}: a Was row at {at(was[0])}, but no earlier turn showed a state row"
    message, line, before = earlier
    if state == before:
        unchanged = f"the state row at {at(row[0])} is unchanged from turn {message}'s ({_shown(before)})"
        if was is None:
            return True, f"{head}: {unchanged}, and there is no Was row"
        return False, f"{head}: a Was row at {at(was[0])}, but {unchanged}"
    change = (
        f"the state row at {at(row[0])} ({_shown(state)}) changed from turn {message}'s at {at(line)} "
        f"({_shown(before)})"
    )
    if was is None:
        return False, f"{head}: {change}, and the turn shows no Was row"
    written = was[1].group(0).rstrip()
    named = WAS_ROW.fullmatch(written)
    if named is None or _named(named) != before:
        return False, f"{head}: {change}, but the Was row at {at(was[0])} names {written.removeprefix('Was').strip()}"
    return True, f"{head}: {change}, and the Was row at {at(was[0])} names it"


def _newest_transitions(item: dict, out: Path, meta: dict) -> list[dict] | str:
    """Return a ``transitions`` item's rows: the newest ``last`` ``phase_transition`` rows by ``ts``.

    ``journal`` is expanded like a ``files`` path and may glob; the rows of every matching file
    are read together. Oldest first, as the status view prints them.

    Returns:
        The rows, or why there are none: a missing journal, one that cannot be parsed, or one
        that holds no ``phase_transition`` row.
    """
    raw = _expand_path(item["journal"], out, meta)
    candidates = [Path(p) for p in sorted(glob.glob(raw))] if "*" in raw else [Path(raw)]
    existing = [p for p in candidates if p.is_file()]
    if not existing:
        return f"journal {raw} missing"
    rows: list[dict] = []
    for path in existing:
        loaded = _load_journal(path)
        if isinstance(loaded, str):
            return loaded
        rows += [r for r in loaded if isinstance(r, dict) and r.get("type") == "phase_transition"]
    if not rows:
        return f"journal {raw} holds no phase_transition row"
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    return rows[-int(item.get("last", 3)) :]


def _check_transitions(
    out: Path, meta: dict, parent: Path, turn: dict, head: str, item: dict
) -> tuple[bool, str]:
    """Check a ``transitions`` item: one text block of the turn names each newest row, in order.

    Each row is named by its workflow followed by its ``from`` and ``to`` phases joined by an
    arrow (``→`` or ``->``). The clock times the status view prints are not compared: their
    rendering is the view's own, and the order of the rows is what the view promises.

    Args:
        out: The run directory.
        meta: Its ``run.json``.
        parent: The parent transcript, for the line the result cites.
        turn: The item's turn, as :func:`_case_turns` read it.
        head: The item's label.
        item: The item: ``journal`` and ``last``.

    Returns:
        ``(ok, line)``: the transcript line of the block that names them, or the rows it looked
        for.
    """
    rows = _newest_transitions(item, out, meta)
    if isinstance(rows, str):
        return False, f"{head}: {rows}"
    named, parts = [], []
    for row in rows:
        payload = row.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        workflow, start, end = (str(value) for value in (row.get("workflow"), payload.get("from"), payload.get("to")))
        named.append(f"{workflow} {start} → {end}")
        parts.append(
            rf"{re.escape(workflow)}.*?(?<![\w.]){re.escape(start)}\s*(?:→|->)\s*{re.escape(end)}(?![\w.])"
        )
    hit = _find_said(_said_before(turn, item), {"regex": "(?s)" + ".*?".join(parts)})
    if hit is None:
        return False, f"{head}: not found: {', '.join(named)} in one text block, in that order"
    return True, f"{head}: found at {parent.name}:{hit['line']}"


def _expand_path(text: str, out: Path, meta: dict) -> str:
    """Expand ``{cwd}``, ``{scratch}``, ``{obs}`` and ``{sid}`` in an expectation.

    ``{scratch}`` resolves to the copy the harness made under the run
    directory, so a saved run scores the same after the temp root is gone.

    ``{obs}`` resolves to the run's own observability directory -- the one this
    harness passes as ``IVY_OBSERVABILITY_DIR``, *not* the live tree's. Files
    the plugin writes per session land under ``{obs}/sessions/<sid>/``, and the
    session id is not known when a case is written, so such a path uses a glob:
    ``{obs}/sessions/*/injections.jsonl``.

    ``{sid}`` resolves to **this run's own session id**, and is the opposite
    tool to that glob: use it when the identity of the session is the thing
    under test rather than an unknown to be matched past. A process that writes
    under someone *else's* session id passes a `*` glob and fails ``{sid}`` --
    which is exactly how a server that tags its rows with a peer's session shows.
    It expands in ``contains`` as well as in ``path``.

    ``{seed_sid}`` resolves to the **parent** session of a two-phase ``seed`` case, and is
    empty for every other case. A fork case needs both: the assertions that matter are about
    what the fork did *differently*, so the parent has to be nameable to be told apart. A
    measurement makes it possible: ``--session-id`` survives ``--fork-session``, so both ids are
    chosen by the harness rather than invented by the CLI.

    ``{run}`` resolves to the run directory itself, whose ``debug.txt`` logs every hook's stdout
    in full -- the one place a hook's ``systemMessage`` is on disk, so a case can assert what a
    hook told the user, not only what it told the model.
    """
    return (
        text.replace("{run}", str(out))
        .replace("{cwd}", meta.get("cwd", ""))
        .replace("{scratch}", str(out / "scratch"))
        .replace("{obs}", str(out / "obs"))
        .replace("{seed_sid}", meta.get("seed_session_id") or "")
        .replace("{sid}", meta.get("session_id", ""))
    )


def _lookup(payload: dict, dotted: str) -> tuple[bool, object]:
    """Follow a dotted key path through nested dicts."""
    node: object = payload
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def _check_files(out: Path, meta: dict, expect: dict) -> list[tuple[bool, str]]:
    """Check ``expect.files``: each entry names a path and a string it must contain.

    A delivery probe cannot tell an edit that landed from one that was refused
    (PreToolUse fires before the permission decision), and a hook that writes
    state -- a journal, a snapshot -- leaves its evidence on disk, not in a
    transcript. This is the check for both.
    """
    results: list[tuple[bool, str]] = []
    for entry in expect.get("files") or []:
        raw = _expand_path(entry["path"], out, meta)
        # Expanded too: a check whose *content* names this run's session is how
        # "the right process wrote this" is asserted, not just "a file exists".
        needle = _expand_path(entry.get("contains", ""), out, meta)
        # A path may glob, because a per-session path carries a session id the
        # case cannot know when it is written ({obs}/sessions/*/...). Any one
        # match containing the needle satisfies the check.
        candidates = (
            [Path(p) for p in sorted(glob.glob(raw))] if "*" in raw else [Path(raw)]
        )
        existing = [p for p in candidates if p.exists()]
        # ``absent`` inverts the check. Some rulings are that something did NOT
        # happen, and a hook that correctly refrains from deleting -- or that
        # correctly does delete -- leaves no line to match: a sweep that cleared a
        # seeded dead PID file, for one.
        # ``contains`` has no meaning alongside it and is not read.
        if entry.get("absent"):
            if existing:
                results.append((False, f"file {raw}: present, expected absent"))
            else:
                results.append((True, f"file {raw}: absent as expected"))
            continue
        if not existing:
            results.append((False, f"file {raw}: missing"))
            continue
        # ``lacks`` is ``absent``'s within-the-file twin. "A hook
        # correctly did NOT run" cannot be asserted by a missing file when the file is a
        # shared per-session log every other hook also writes to: the injection ledger exists
        # either way, and what distinguishes the two outcomes is one line inside it. Requiring
        # the file to exist first is the point -- an empty or unwritten ledger would otherwise
        # satisfy "no indexing-wait line" without proving the session ran at all.
        if entry.get("lacks"):
            missing_needle = _expand_path(entry["lacks"], out, meta)
            offenders = [
                f"{p.name}:{n}"
                for p in existing
                for n, line in enumerate(p.open(errors="replace"), 1)
                if missing_needle in line
            ]
            if offenders:
                results.append(
                    (False, f"file {raw}: {missing_needle!r} present at {offenders[0]}, expected absent")
                )
            else:
                results.append((True, f"file {raw}: lacks {missing_needle!r} as expected"))
            continue
        hit = None
        for path in existing:
            for number, line in enumerate(path.open(errors="replace"), 1):
                if needle in line:
                    hit = (path, number)
                    break
            if hit:
                break
        if hit is None:
            results.append((False, f"file {raw}: {needle!r} not found"))
        else:
            results.append(
                (True, f"file {hit[0].name}:{hit[1]} contains {needle!r}")
            )
    return results


def _check_obs(out: Path, expect: dict) -> list[tuple[bool, str]]:
    """Check ``expect.obs``: the plugin's own observability log has the row.

    Entries name an ``event``, an optional ``tool`` substring of the row's
    ``tool_name``, and ``payload_keys`` (dotted paths) that must all be present
    on one row. This is how a capture change is accepted: the hook's record,
    not the model's transcript, is the artefact under test.
    """
    results: list[tuple[bool, str]] = []
    wanted = expect.get("obs") or []
    if isinstance(wanted, dict):
        wanted = [wanted]
    logs = sorted(glob.glob(str(out / "obs" / "sessions" / "*" / "hook-events.jsonl")))
    for entry in wanted:
        event, tool = entry.get("event"), entry.get("tool", "")
        keys = entry.get("payload_keys") or []
        label = f"obs {event}{' ' + tool if tool else ''} with {keys}"
        hit = None
        for log in logs:
            for number, line in enumerate(Path(log).open(errors="replace"), 1):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event and row.get("event_type") != event:
                    continue
                payload = row.get("payload") or {}
                if tool and tool not in str(payload.get("tool_name", "")):
                    continue
                if all(_lookup(payload, k)[0] for k in keys):
                    hit = f"{Path(log).parent.name}/hook-events.jsonl:{number}"
                    break
            if hit:
                break
        if hit:
            results.append((True, f"{label}: {hit}"))
        else:
            results.append((False, f"{label}: no such row in {len(logs)} log(s)"))
    return results


def _bounds(entry: dict) -> tuple[int, int | None, str]:
    """Read ``min`` (default 1) and optional ``max`` from a check entry, with a label."""
    low = int(entry.get("min", 1))
    high = entry.get("max")
    high = None if high is None else int(high)
    if high is None:
        return low, None, f">= {low}"
    return low, high, f"{low}" if low == high else f"{low}..{high}"


def read_yaml(path: Path) -> tuple[Any, str | None]:
    """Read one YAML file of a run, or say why it could not be read.

    PyYAML is imported here, not at module level, so the harness stays
    standard-library-only for every subcommand that reads no YAML. A safe loader
    raises more than ``YAMLError``: the errors caught here are those of the hooks'
    ``schema.UNREADABLE_YAML``, whose package the judge does not import.

    Args:
        path: The file.

    Returns:
        The document and None, or None and ``malformed YAML (<why>)``.

    Raises:
        ImportError: PyYAML is not installed.
    """
    import yaml

    try:
        return yaml.safe_load(path.read_text(errors="replace")), None
    except (OSError, yaml.YAMLError) as exc:
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    except (
        ValueError, AttributeError, LookupError, TypeError, OverflowError, RecursionError,
    ) as exc:
        first = f"{type(exc).__name__}: {exc}".splitlines()[0]
    return None, f"malformed YAML ({first})"


def _load_journal(path: Path) -> list | str:
    """Parse one journal file into its entry list, or return why it could not be."""
    try:
        loaded, problem = read_yaml(path)
    except ImportError:
        return "PyYAML unavailable, cannot parse a journal"
    if problem is not None:
        return f"{path.name}: {problem}"
    if not isinstance(loaded, list):
        return f"{path.name}: parsed to {type(loaded).__name__}, expected a list of entries"
    return loaded


def _check_journal(out: Path, meta: dict, expect: dict) -> list[tuple[bool, str]]:
    """Check ``expect.journal``: count journal entries by their own ``type``.

    Each entry is ``{"path", "type", "payload"?, "min"?, "max"?}``. ``path`` is
    expanded like a ``files`` path and may glob, in which case the counts of
    every matching file are summed. An entry counts when its ``type`` equals
    ``type`` and its ``payload`` holds every key of ``payload`` with an equal
    value. ``min`` defaults to 1; ``max`` is unbounded unless given, so
    ``"min": 0, "max": 0`` asserts that no such entry was written.

    Cases used to assert a journal write with ``files`` +
    ``contains: "type: workflow_ended"``, which is satisfied by that text on
    any line -- including inside another entry's payload. Parsing the file and
    reading each entry's own ``type`` is what a journal assertion means.

    A missing file, PyYAML being unavailable, malformed YAML or a document
    that is not a list is reported as a failed check, never raised: a scoring
    run must always reach a verdict.
    """
    results: list[tuple[bool, str]] = []
    for entry in expect.get("journal") or []:
        raw = _expand_path(entry["path"], out, meta)
        wanted_type = entry["type"]
        subset = entry.get("payload") or {}
        low, high, want = _bounds(entry)
        label = f"journal {raw}: type {wanted_type!r}" + (f" payload includes {subset}" if subset else "")
        candidates = (
            [Path(p) for p in sorted(glob.glob(raw))] if "*" in raw else [Path(raw)]
        )
        existing = [p for p in candidates if p.is_file()]
        if not existing:
            results.append((False, f"{label}: file missing"))
            continue
        count = 0
        problem = None
        for path in existing:
            loaded = _load_journal(path)
            if isinstance(loaded, str):
                problem = loaded
                break
            for item in loaded:
                if not isinstance(item, dict) or item.get("type") != wanted_type:
                    continue
                payload = item.get("payload")
                payload = payload if isinstance(payload, dict) else {}
                if all(key in payload and payload[key] == value for key, value in subset.items()):
                    count += 1
        if problem:
            results.append((False, f"{label}: {problem}"))
            continue
        ok = count >= low and (high is None or count <= high)
        results.append((ok, f"{label}: {count} entr{'y' if count == 1 else 'ies'}, expected {want}"))
    return results


def _result_text(content: object) -> str:
    """Flatten a ``tool_result``'s content to the text a reader of the result sees.

    The content is either a bare string or a list of blocks; only ``text``
    blocks carry text. Anything else is JSON-dumped as a last resort, so a
    shape nobody anticipated is still searchable rather than silently empty.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return json.dumps(content)


def _tool_matches(name: str, tool: str) -> bool:
    """True when a call's ``name`` is ``tool``, or an MCP name ending ``__<tool>``."""
    return name == tool or name.endswith("__" + tool)


def _tool_results(transcript: Path) -> list[tuple[str, str, int, bool]]:
    """Return ``(tool name, result text, line, errored)`` for every tool result.

    The tool is recovered from the paired ``tool_use`` through
    ``tool_use_id``, never a running counter: a result arrives in a later
    message than its call, and parallel calls advance a counter past all of
    them before any result lands.
    """
    calls: dict[str, str] = {}
    results: list[tuple[str, str, int, bool]] = []
    for number, line in enumerate(transcript.open(errors="replace"), 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = record.get("message") if isinstance(record, dict) else None
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("id"):
                calls[block["id"]] = block.get("name") or ""
            elif block.get("type") == "tool_result":
                name = calls.get(block.get("tool_use_id") or "", "")
                text = _result_text(block.get("content"))
                results.append((name, text, number, block.get("is_error") is True))
    return results


def _denials(transcript: Path) -> list[tuple[str, str, int]]:
    """Return ``(tool name, result text, line)`` for every ``is_error`` result."""
    return [(name, text, line) for name, text, line, errored in _tool_results(transcript) if errored]


def _check_deny(meta: dict, expect: dict, projects: Path) -> list[tuple[bool, str]]:
    """Check ``expect.deny``: the parent transcript shows the tool call denied.

    Each entry is ``{"tool", "reason", "min"?}``. It counts the ``tool_result``
    blocks that carry ``is_error: true``, whose text contains ``reason``, and
    whose paired ``tool_use`` is named ``tool`` -- or, since MCP tool names are
    prefixed, ends with ``__<tool>``. ``min`` defaults to 1.

    The rule: a JSON ``permissionDecision: "deny"`` leaves an ``is_error``
    result whose content is the bare reason and names no tool, so the tool
    comes from the call, and ``is_error`` is required because the reason text
    also turns up in ordinary results whenever a model reads the hook that
    defines it. The case names the reason it expects, so no other marker is
    needed.

    It exists because the deny paths of ``mcp/health.py`` and
    ``mcp/indexing-ready.py`` had never been observed on the wire, and a
    delivery probe cannot see a deny -- the reason reaches the model as a
    tool result, not as an injection.
    """
    wanted = expect.get("deny") or []
    if not wanted:
        return []
    parent, _ = _transcripts(meta.get("cwd", ""), meta.get("session_id", ""), projects)
    if parent is None or not parent.exists():
        return [
            (False, f"deny {e['tool']} ~ {e['reason']!r}: parent transcript not found")
            for e in wanted
        ]
    errors = _denials(parent)
    results: list[tuple[bool, str]] = []
    for entry in wanted:
        tool, reason = entry["tool"], entry["reason"]
        # ``max`` is read too, as the journal checks read it: ``"min": 0, "max": 0`` asserts a
        # deny did NOT happen. It was once ignored, and a case asserting no deny passed on a tree
        # that denied.
        low, high, want = _bounds(entry)
        hits = [n for name, text, n in errors if _tool_matches(name, tool) and reason in text]
        where = f" at {parent.name}:{hits[0]}" if hits else ""
        results.append(
            (
                len(hits) >= low and (high is None or len(hits) <= high),
                f"deny {tool} ~ {reason!r}: {len(hits)} denied call(s), expected {want}{where}",
            )
        )
    return results


def _check_tool_results(
    out: Path, meta: dict, expect: dict, projects: Path
) -> list[tuple[bool, str]]:
    """Check ``expect.tool_results``: a named tool answered with every string a case gives.

    Each entry is ``{"tool", "contains"?, "in"?, "min"?, "max"?}``. It counts the tool's results
    (an MCP tool by its own name) whose text holds every string of ``contains``; with no string,
    every result of the tool counts. ``in`` says whose transcript is read: ``"parent"``,
    ``"subagent"`` or, by default, ``"any"`` -- an answer sits in the transcript of whoever made
    the call, and a dispatched specialist makes most of them. ``min`` defaults to 1.

    An ``is_error`` result is never counted: an errored or denied call is not an answer, and
    ``expect.deny`` is the check that reads those.

    The text searched is what the transcript keeps. A result too large for it is saved to a file
    and leaves only a preview there, so a string from deep inside a large answer can be absent
    from a transcript that did receive it.
    """
    wanted = expect.get("tool_results") or []
    if not wanted:
        return []

    def label(entry: dict) -> str:
        strings = f" ~ {entry['contains']!r}" if entry.get("contains") else ""
        return f"tool result {entry['tool']}{strings} in {entry.get('in', 'any')}"

    parent, subagents = _transcripts(meta.get("cwd", ""), meta.get("session_id", ""), projects)
    if parent is None or not parent.exists():
        return [(False, f"{label(entry)}: parent transcript not found") for entry in wanted]
    answers = {
        "parent": [(parent, *found) for found in _tool_results(parent)],
        "subagent": [(path, *found) for path in subagents for found in _tool_results(path)],
    }
    results: list[tuple[bool, str]] = []
    for entry in wanted:
        place = entry.get("in", "any")
        pool = answers["parent"] + answers["subagent"] if place == "any" else answers[place]
        hits = [
            (path, line)
            for path, name, text, line, errored in pool
            if not errored
            and _tool_matches(name, entry["tool"])
            and all(string in text for string in entry.get("contains") or [])
        ]
        low, high, want = _bounds(entry)
        where = f" at {hits[0][0].name}:{hits[0][1]}" if hits else ""
        results.append(
            (
                len(hits) >= low and (high is None or len(hits) <= high),
                f"{label(entry)}: {len(hits)} result(s), expected {want}{where}",
            )
        )
    return results


def judge(out: Path, *, projects: Path | None = None) -> ProbeVerdict:
    """Judge a Probe record: read it and the session's transcripts, and write ``verdict.json``.

    The steps are the command line's, in this order: load; a failed pre-launch check; the VOID
    causes, the stream's (:func:`_void_causes`, read from the seed's stream when the seed failed)
    and how the recording ended (:func:`_ending_causes`); a recording error; a failed seed; then the
    transcripts, with the clock (:func:`_clock`) or the turn cap before the delivery the case
    expects, and its checks. Nothing is printed; the lines are returned, in the order the command
    line prints them.

    Args:
        out: The Probe record, a run directory a recording left.
        projects: Where Claude Code files transcripts; by default ``~/.claude/projects``, read
            when the call is made.

    Returns:
        The verdict, its exit code and the lines that report it. A record whose ``run.json``
        cannot be read, or lacks a key the judge needs, is VOID and gets no ``verdict.json``.
    """
    if projects is None:
        projects = Path.home() / ".claude" / "projects"
    lines: list[str] = []
    try:
        meta = json.loads((out / "run.json").read_text())
    except (OSError, json.JSONDecodeError) as exc:
        lines.append(f"VOID: cannot read {out / 'run.json'}: {exc}")
        return ProbeVerdict("VOID", EXIT_VOID, tuple(lines))
    if not isinstance(meta, dict):
        lines.append(f"VOID: cannot read {out / 'run.json'}: it holds a JSON {type(meta).__name__}, not an object")
        return ProbeVerdict("VOID", EXIT_VOID, tuple(lines))
    missing = [key for key in _NEEDED_KEYS if key not in meta]
    if missing:
        named = ", ".join(repr(key) for key in missing)
        lines.append(f"VOID: {out / 'run.json'} lacks {named}, which the judge needs")
        return ProbeVerdict("VOID", EXIT_VOID, tuple(lines))
    sid, tokens, expect = meta["session_id"], meta["tokens"], meta["expect"]
    lines.append(f"== run {out.name}  sid={sid}")
    pre_launch = [(bool(ok), label) for ok, label in meta.get("pre_launch") or []]
    if not all(ok for ok, _ in pre_launch):
        # Nothing was launched, so there is no stream to read: the failed check is the verdict.
        for ok, label in pre_launch:
            lines.append(f"  {'check ' if ok else 'FAILED'}  {label}")
        verdict = "FAIL (a pre-launch check failed; nothing was launched)"
        lines.append(f"VERDICT {verdict}")
        _write_verdict(out, verdict, {}, [], {}, [], pre_launch)
        return ProbeVerdict(verdict, EXIT_FAIL, tuple(lines))
    error = meta.get("recording_error") if isinstance(meta.get("recording_error"), dict) else None
    # A seed that failed stopped the run before the main session, so its own stream is the one that
    # can say the run says nothing about the plugin.
    seed_failed = meta.get("seed_returncode") not in (None, 0)
    stream = _scan_stream(out / ("seed-stream.jsonl" if seed_failed else "stream.jsonl"), meta["plugin_name"])
    lines.append(f"init.plugins: {stream.get('plugins')}")
    # Before any verdict, the turn cap's included: a run cut short under a rate limit, or started
    # against a server that never connected, says nothing about the plugin either way; neither does
    # one the operator stopped, or one whose recording never finished.
    if stream["plugin_loaded"]:
        causes, listed = _void_causes(out, stream, expect), True
    else:
        causes, listed = [f"plugin {meta['plugin_name']!r} not in init.plugins"], False
    ending = _ending_causes(out, meta, error)
    if causes or ending:
        for cause in causes + ending:
            lines.append(f"VOID: {cause} -- run is void")
        if error is not None and error.get("kind") != INTERRUPTED_BY_THE_OPERATOR:
            lines.append(f"  recording error: {recording_error_text(error)}")
        verdict = "VOID" if causes else f"VOID ({ending[0]})"
        kept: dict = {}
        if listed or ending:
            kept["void"] = (causes if listed else []) + ending
        if error is not None:
            kept["recording_error"] = error
        _write_verdict(out, verdict, stream, [], {}, [], extra=kept or None)
        return ProbeVerdict(verdict, EXIT_VOID, tuple(lines))
    if error is not None:
        # The case's later lines never ran, so its checks say nothing: the error is the verdict.
        verdict = f"FAIL (recording error: {recording_error_text(error)})"
        lines.append(f"VERDICT {verdict}")
        _write_verdict(out, verdict, stream, [], {}, [], extra={"recording_error": error})
        return ProbeVerdict(verdict, EXIT_FAIL, tuple(lines))
    if seed_failed:
        verdict = f"FAIL (the seed session failed: rc {meta['seed_returncode']})"
        lines.append(f"VERDICT {verdict}")
        _write_verdict(out, verdict, stream, [], {}, [])
        return ProbeVerdict(verdict, EXIT_FAIL, tuple(lines))
    clock = _clock(out, meta)
    lines.append(
        f"result: {stream['result_subtype']} turns={stream['num_turns']} "
        f"lsp_tool={stream.get('has_lsp_tool')} mode={stream.get('permission_mode')}"
    )
    if clock is not None:
        lines.append(f"  ended: {clock[2]}")
    debug = _scan_debug(out / "debug.txt", tokens, expect)
    for cite, text, has_token in debug["emissions"]:
        lines.append(f"  emission  {cite}: {text}{'  [token]' if has_token else ''}")
    for cite, text in debug["rejections"]:
        lines.append(f"  REJECTED  {cite}: {text}")
    parent, subagents = _transcripts(meta["cwd"], sid, projects)
    rows: list[dict] = []
    deliveries = {"parent": 0, "subagent": 0}
    reads = 0
    for label, path in [("parent", parent)] + [("subagent", p) for p in subagents]:
        if path is None or not path.exists():
            lines.append(f"  transcript({label}): not found")
            continue
        for row in _scan_transcript(path, tokens, expect):
            row["transcript"] = label
            row["path"] = str(path)
            rows.append(row)
            if row["kind"].startswith("DELIVERY"):
                deliveries[label] += 1
            if row["kind"] == "Read call":
                reads += 1
                continue
            extra = f" hook={row.get('hook_name')}" if row.get("hook_name") else ""
            lines.append(f"  {row['kind']:<26} {path.name}:{row['line']}{extra}")
    if reads:
        lines.append(f"  note: {reads} Read call(s) in the transcript -- a token could have come from a file")
    # Only a run that recorded what it sent can be read by turn; an older run directory has no
    # ``messages`` and scores exactly as it did.
    split = None
    if meta.get("messages") and parent is not None and parent.exists():
        split = _case_turns(parent, meta["messages"], meta.get("seed_message"))
        for entry in split["not_sent"]:
            lines.append(
                f"  not sent by the case  {parent.name}:{entry['line']} ({entry['form']}): "
                f"{entry['text'][:90]}"
            )
    want = expect.get("delivery", "parent")
    scored_by_checks = expect.get("scored_by") == "checks"
    if clock is not None:
        # The clock ended the work, or the session would not exit: the checks below are reported,
        # and the verdict stays.
        verdict, code = clock[0], clock[1]
    elif stream["result_subtype"] == "error_max_turns":
        verdict, code = "INCONCLUSIVE", EXIT_INCONCLUSIVE
    elif scored_by_checks:
        # No delivery is read: the checks below are the whole verdict.
        verdict, code = "PASS", EXIT_PASS
    elif want == "parent":
        verdict, code = ("PASS", EXIT_PASS) if deliveries["parent"] else ("FAIL", EXIT_FAIL)
    elif want == "subagent":
        verdict, code = ("PASS", EXIT_PASS) if deliveries["subagent"] else ("FAIL", EXIT_FAIL)
    elif want == "none":
        total = deliveries["parent"] + deliveries["subagent"]
        verdict, code = ("PASS", EXIT_PASS) if total == 0 else ("FAIL", EXIT_FAIL)
    else:
        total = deliveries["parent"] + deliveries["subagent"]
        verdict, code = ("PASS", EXIT_PASS) if total else ("FAIL", EXIT_FAIL)
    emitted = bool(debug["emissions"]) or any(
        r["kind"].startswith("emission") for r in rows
    )
    if verdict == "FAIL" and emitted and want != "none":
        verdict = "FAIL (emitted, not delivered)"
    # A deny case declares ``delivery: none``, and its reason then appears in the transcript
    # scan as ``user-turn (leak?)`` -- the deny's tool_result is a user-role message. That row is
    # printed and never counted as a delivery, so it cannot fail such a case; ``expect.deny`` is
    # what asserts the deny happened.
    checks = (
        pre_launch
        + _check_files(out, meta, expect)
        + _check_obs(out, expect)
        + _check_journal(out, meta, expect)
        + _check_deny(meta, expect, projects)
        + _check_turns(out, meta, expect, projects)
        + _check_tool_results(out, meta, expect, projects)
    )
    for ok, label in checks:
        lines.append(f"  {'check ' if ok else 'FAILED'}  {label}")
    if checks and not all(ok for ok, _ in checks) and code == EXIT_PASS:
        failed = "a check failed" if scored_by_checks else "delivered, but a file/obs check failed"
        verdict, code = f"FAIL ({failed})", EXIT_FAIL
    scored = "scored_by=checks" if scored_by_checks else f"expect.delivery={want}  deliveries={deliveries}"
    lines.append(f"VERDICT {verdict}  {scored}")
    extra = {"not_sent_by_case": split["not_sent"]} if split is not None else None
    _write_verdict(out, verdict, stream, rows, debug, list(deliveries.items()), checks, extra)
    return ProbeVerdict(verdict, code, tuple(lines))


def _write_verdict(
    out: Path,
    verdict: str,
    stream: dict,
    rows: list,
    debug: dict,
    deliveries,
    checks: list | None = None,
    extra: dict | None = None,
) -> None:
    (out / "verdict.json").write_text(
        json.dumps(
            {
                "verdict": verdict,
                "stream": stream,
                "debug": debug,
                "transcript_rows": rows,
                "deliveries": deliveries,
                "checks": checks or [],
                **(extra or {}),
            },
            indent=2,
            default=str,
        )
    )

