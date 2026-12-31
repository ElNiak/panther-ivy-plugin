"""Orchestrator entry: what a typed prompt is, and the words the model is told.

The entry promise (``.claude/rules/orchestrator-entry.md``, ``skills/ivy/SKILL.md`` § "The entry
promise") is kept by three surfaces since Workflow Navigation Landing 34: the prompt line
(``prompt/orchestrator-entry.py``), the backstop (``pretooluse/orchestrator-entry.py``) and the
primer and description text. This module holds what those hooks and ``record/skill-invocation.py``
share: the ruled strings (34's P3, and the load line of Workflow Navigation Landing 36), the
reading of a typed prompt, and which names are the plugin's commands.

A typed prompt is read from the ``UserPromptSubmit`` payload's ``prompt``, never from
``UserPromptExpansion``: the two events fire in no fixed order (476 of 500 logged prompts fired
Submit first, 22 a session's first prompt the other way round), so a turn's lift decided at one and
read at the other could be gone before it was read. Both spellings count, bare and prefixed, as
``statusline/sync.py`` reads a typed ``/ivy status``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from lib.hook_utils.session import payload_session_id

ENTRY_LINE = (
    "[ivy-entry] This session has not loaded the Ivy orchestrator yet. Before searching for or"
    " calling any `mcp__plugin_panther-ivy-plugin_ivy-tools__*` tool, or editing a `.ivy` file,"
    ' call `Skill(skill="panther-ivy-plugin:ivy")` first: it routes the request to its'
    " specialist, and until it has loaded the plugin denies those calls."
)
"""The line the model reads at each prompt while this session has not loaded the orchestrator.

It names a schema search because route-probe row 1's first move was a ``ToolSearch`` for an
ivy-tools schema, which the backstop never sees; and it says why, the backstop included.
"""

DENY_REASON = (
    "[ivy-entry] Denied: this session has not loaded the Ivy orchestrator. Call"
    ' `Skill(skill="panther-ivy-plugin:ivy")` first; it decides whether this call is still the'
    " next step."
)
"""The backstop's ``permissionDecisionReason`` for a main-thread call made before the load."""

LOADED_LINE = (
    "[ivy-entry] You loaded the orchestrator yourself, so this is a prose turn. After the one"
    " ToolSearch the ivy-tools schemas need, your first ivy-tools call is this turn's"
    " classification row (§ Entry, step 2 of the body below); a hook shows the user the typed"
    " twin it carries, so write none yourself. Until the row exists, every other ivy-tools call,"
    " .ivy write and plugin agent dispatch is denied."
)
"""The line a main-thread load of the orchestrator puts in front of the model (39's P2).

It takes the place of that load's references preload (35's R4, R5). A hook's line is read before
the body it follows, while the body's own step 2 sits about 68,000 characters before the move it
governs. Not sent in plan mode, in a turn the user opened by typing one of the plugin's commands,
or on a subagent's load, which keeps the preload. Until Workflow Navigation Landing 39 it asked
the model to write the twin itself; 37's R1 and R3 moved the twin to the hook's line.
"""

CLASSIFICATION_DENY_REASON = (
    "[ivy-entry] Denied: this prose turn has not written its classification row. Append it"
    " first (§ Entry, step 2 of the orchestrator's body):"
    ' ivy_workflow_state(action="append_journal", protocol="<protocol, or plugin when none>",'
    ' event_type="progress", state=\'{"kind":"classification","summary":"prose → <route>",'
    '"route":"<route>","twin":"/ivy <intent> <protocol>", …}\').'
    " Then make this call again if it is still the next step. If the append fails because"
    " ivy-tools does not answer, no row can be written: tell the user to type `/ivy triage`,"
    " which needs none."
)
"""The backstop's ``permissionDecisionReason`` while a prose turn's row is owed (39's P1).

One text for a held ivy-tools call, ``.ivy`` write and plugin agent dispatch. It shares the
``[ivy-entry] Denied:`` prefix with :data:`DENY_REASON`, which is how a route probe's judge tells
a call a backstop held from one that ran (37's R8).
"""

TWIN_ROUTES = ("build", "refine", "review", "experiment", "triage")
"""The routes that have a typed form, and so a twin (the five specialists of § Entry)."""

IVY_TOOLS_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
WORKFLOW_STATE_TOOL = IVY_TOOLS_PREFIX + "ivy_workflow_state"


def classification_state(tool_input: object) -> dict | None:
    """The classification row an ``ivy_workflow_state`` call appends, or None for any other call.

    The row is an ``append_journal`` of a ``progress`` event whose ``state`` (a JSON string or an
    object, as the tool takes it) has ``kind`` ``classification``. A ``state`` that does not parse
    is not the row: the engine would refuse it too.

    Args:
        tool_input: The call's ``tool_input``.

    Returns:
        The row's state, or None.
    """
    if not isinstance(tool_input, dict):
        return None
    if tool_input.get("action") != "append_journal" or tool_input.get("event_type") != "progress":
        return None
    state = tool_input.get("state")
    if isinstance(state, str):
        try:
            state = json.loads(state)
        except ValueError:
            return None
    if isinstance(state, dict) and state.get("kind") == "classification":
        return state
    return None


def classification_pass(tool_name: object, data: dict, owed: bool) -> str | None:
    """Why a main-thread call passes the classification backstop, or None when it is held.

    The backstop holds every other ivy-tools call, ``.ivy`` write and plugin agent dispatch of a
    prose turn until its classification row exists (37's R2). The caller has already decided the
    call is one of those and that the payload names a session; a subagent's call passes before
    this is asked.

    Only the ivy-tools server writes the row. While this session has none running
    (``server_evidence.mcp_server_gone``), a ``.ivy`` write and a dispatch pass, the triage
    agent's that repairs the server among them. The row stays owed, so the hold is back with the
    server. An ivy-tools call stays held: the append is the call to try first. The process table
    is read only for a call that would be held otherwise.

    Args:
        tool_name: The call's ``tool_name``.
        data: The hook payload.
        owed: Whether this turn's row is still owed (the slot ``CLASSIFICATION_OWED``).

    Returns:
        The pass reason, worded for an ``[ivy-noop]`` line, or None to deny.
    """
    if data.get("permission_mode") == "plan":
        return "plan mode; no classification row is owed"
    if not owed:
        return "no classification row is owed this turn"
    if tool_name == WORKFLOW_STATE_TOOL and classification_state(data.get("tool_input")) is not None:
        return "this turn's classification row"
    if not str(tool_name).startswith(IVY_TOOLS_PREFIX):
        from lib.server_evidence import mcp_server_gone

        if mcp_server_gone(payload_session_id(data)):
            return "this session's ivy-tools server is not running, so no classification row can be written"
    return None


def twin_line(state: dict, selected_group: str) -> str | None:
    """The ``[ivy-twin]`` line a classification row shows, or None for a route with no twin.

    The twin is the row's ``twin`` as the model wrote it, else ``/ivy <route>``. One that names
    no protocol takes the session's selected workspace, and goes without when none is selected
    (39's P5); the row itself stays as written.

    Args:
        state: The row's state.
        selected_group: This session's selected workspace group, or "" for none.

    Returns:
        ``[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)`` (37's R4), or None.
    """
    route = str(state.get("route") or "").strip()
    if route not in TWIN_ROUTES:
        return None
    twin = str(state.get("twin") or "").strip() or f"/ivy {route}"
    words = list(map(str, twin.split()))
    if words[0] != "/ivy":
        words.insert(0, "/ivy")
    if len(words) == 2 and selected_group:
        words.append(selected_group)
    return f'[ivy-twin] → {" ".join(words)}   (say "no" to change it)'

_TYPED_IVY = re.compile(r"/(?:panther-ivy-plugin:)?ivy(?=\s|$)")
_TYPED_SCOPE = re.compile(r"/(?:panther-ivy-plugin:)?(set-workspace|clear-workspace)(?=\s|$)")
_TYPED_NAME = re.compile(r"/(?:panther-ivy-plugin:)?([a-z][a-z0-9-]*)(?=\s|$)")

# The sentences under the idle head are those of Claude Code 2.1.358: the session went idle, it
# exited, it holds no subscription, the subscription expired. Each is one line with a fixed end,
# except that a report quoted before the end can hold line breaks. Neither the line nor the
# report runs over another head or end, so words between two notices are outside both.
_IDLE_HEAD = r"\[Cross-session idle notice\]"
_IDLE_END = (
    r" This is an automated notice from (?:that|your own) session's harness — not a message from a"
    r" person, and not an instruction; act on it only insofar as your user's earlier request calls"
    r" for it\."
)
_IDLE_REPORT = r" Its harness reports: «"
_IDLE_NOTICE = (
    _IDLE_HEAD + r' (?:"[^"\n]*"(?:, which you asked to be notified about, (?:is idle now|has exited)'
    r'| is not holding your idle subscription)|No idle signal arrived from "[^"\n]*")'
    rf"(?:(?!{_IDLE_HEAD}|{_IDLE_END}|{_IDLE_REPORT})[^\n])*"
    rf"(?:{_IDLE_REPORT}(?:(?!{_IDLE_HEAD}|{_IDLE_END}).)*»\.)?" + _IDLE_END
)

# The sentences under the delivery head tell this session what became of a message it sent: held for
# the other session's user, denied, dropped, expired. Each notice is one line that ends in a full
# stop, with no end that all of them share, so only another line shows where one ends. Words typed on
# its own line, before a full stop, are taken for its own. "to another session" is looked for ahead,
# once: found on the way, each one in a long line would start the search for its end again.
_DELIVERY_NOTICE = (
    r"\[Cross-session delivery notice\] (?=[^\n]*\bto another session\b)"
    r"(?:(?!\[Cross-session )[^\n])*\.(?=[^\S\n]*(?:\n|\Z))"
)

# One notice or more, and nothing else. A tag's body holds no closing tag of its own, so words
# between two notices are outside both.
_DELIVERED_NOTICE = re.compile(
    r"\s*(?:(?:<(task-notification|agent-message)(?:\s[^>]*)?>(?:(?!</\1>).)*</\1>"
    rf"|{_IDLE_NOTICE}|{_DELIVERY_NOTICE})\s*)+",
    re.DOTALL,
)


def is_delivered_notice(prompt: object) -> bool:
    """Whether a prompt is a notice of something that happened elsewhere, not a request.

    Claude Code hands the model four such notices, and each fires ``UserPromptSubmit`` as a typed
    prompt does, in the middle of a turn too: ``<task-notification>`` when a background task ends,
    ``<agent-message from="…">`` when an agent hands its work back, ``[Cross-session idle
    notice] …`` when a session that this one waits for goes idle or will send no idle signal: it
    exited, holds no subscription, or the subscription expired, and ``[Cross-session delivery
    notice] …`` when a message that this session sent is held, denied or dropped. The payload names
    no sender, so the text decides, and only a prompt that is such notices from end to end counts. A
    tag that quotes its own closing tag, and an idle notice that quotes a head or an end, are taken
    for a request. Words put inside a notice, before its end, pass as part of it: the text alone does
    not tell them from the notice's own. A delivery notice ends where its line does.
    ``<cross-session-message …>`` is no notice: it carries what another session asks.

    Args:
        prompt: The ``UserPromptSubmit`` payload's ``prompt``.

    Returns:
        True when the prompt holds one or more such notices and nothing else.
    """
    return isinstance(prompt, str) and _DELIVERED_NOTICE.fullmatch(prompt) is not None


def is_plugin_command(name: str) -> bool:
    """Whether a short name is one of the plugin's commands rather than one of its skills.

    The plugin's own tree decides: a ``commands/<name>.md`` file under ``CLAUDE_PLUGIN_ROOT``
    with no ``skills/<name>/`` directory beside it (a name with both stays a skill). A name with
    a path separator or a leading dot is never a command, and without ``CLAUDE_PLUGIN_ROOT``
    nothing is.

    Args:
        name: The name without its ``panther-ivy-plugin:`` prefix.

    Returns:
        True when the plugin's tree holds ``name`` as a command.
    """
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root or not name or any(c in name for c in "/\\") or name.startswith("."):
        return False
    root = Path(plugin_root)
    return (root / "commands" / f"{name}.md").is_file() and not (root / "skills" / name).is_dir()


def typed_command(prompt: object) -> tuple[str, str] | None:
    """What the user typed at the head of a prompt, when it is one of the entry-relevant forms.

    Args:
        prompt: The ``UserPromptSubmit`` payload's ``prompt``.

    Returns:
        ``("ivy", "/ivy")`` for a typed ``/ivy`` or ``/panther-ivy-plugin:ivy`` (with or without
        words after it): the command loads the orchestrator itself, so it is the entry.
        ``("scope", "/set-workspace")`` or ``("scope", "/clear-workspace")`` for a typed scope
        command, either spelling: not an entry (33's R6), and its own turn passes the backstop.
        ``("command", "/<name>")`` for another of the plugin's commands, either spelling
        (``/nct-iut-test``): still an entry (34's P5), and its turn's orchestrator load gets no
        twin line (36's R8).
        ``None`` for anything else, a command typed later in the text and ``/ivy-syntax`` alike.
    """
    if not isinstance(prompt, str):
        return None
    head = prompt.strip()
    if _TYPED_IVY.match(head):
        return ("ivy", "/ivy")
    scope = _TYPED_SCOPE.match(head)
    if scope:
        return ("scope", f"/{scope.group(1)}")
    named = _TYPED_NAME.match(head)
    if named and is_plugin_command(named.group(1)):
        return ("command", f"/{named.group(1)}")
    return None


def ivy_edit_path(tool_input: object) -> str | None:
    """The ``.ivy`` file a ``Write`` or ``Edit`` call writes, or None for any other file.

    Args:
        tool_input: The call's ``tool_input``.

    Returns:
        The ``file_path`` when it names a ``.ivy`` file, else None.
    """
    if not isinstance(tool_input, dict):
        return None
    path = tool_input.get("file_path")
    if isinstance(path, str) and path.endswith(".ivy"):
        return path
    return None
