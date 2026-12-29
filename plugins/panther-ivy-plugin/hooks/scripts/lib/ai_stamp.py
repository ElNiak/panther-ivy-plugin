"""The AI stamp: the models behind an act, and the Claude Code and plugin that recorded it.

A determination carries an AI stamp, computed by a hook because only a hook can reach the
session's transcript; the engine is handed no session and no transcript path. The stamp is
``{models, claude_code_version, plugin_version, plugin_commit}``, plus ``plugin_dirty`` or
``plugin_not_a_checkout``, the ``ai_stamp`` shape of ``lib/workflow_state/record_schema.py``.

**Which transcript.** The payload's ``transcript_path`` is the parent session's, even in a
subagent; a subagent's own file is ``<dirname(transcript_path)>/<session_id>/subagents/
agent-<agent_id>.jsonl``, and the payload names the subagent only by ``agent_id``.

**Which models.** The assistant row whose ``message.content`` holds the call's ``tool_use``
block names the model that made the act (``message.model``) and the Claude Code version
(``version``). Every other model whose output entered that turn is added: an advisor's answer
leaves its model in ``message.usage.iterations`` as an entry of type ``advisor_message``, on
the assistant rows between the turn's prompt and the act. A session's start-up model field is
not used: it is empty after a clear and stale after a switch.

A gate's vote is made by its critics, not by the turn that dispatched them: the gate
tally writer lists each critic's model and, through :func:`advisors_inside`, every
advisor that answered anywhere in that critic's own transcript.

**The call's input as issued.** The same row's ``tool_use`` block holds the input the model
sent. A client may rebuild the input a hook is handed from what it rendered, dropping keys, as a
remote client does with a question's ``metadata``; :func:`find_call_input` reads the original.

**When the row is not there yet.** The row may land after the hook starts, so the read is
repeated for a short while; past that, the stamp is written with ``models: []``, and the gap is
returned for the hook's line, so the record shows it. The version then comes from the newest
earlier row of the same transcript that holds one, and nothing else of that row is used. A row
can also land only when its call ends, after its PostToolUse hooks, and then no wait finds it:
recorded so for a ``SendMessage`` call. So a caller that knows the act's models itself, as the
gate tally writer does, hands them over, and no row is waited for.

**The plugin.** ``.claude-plugin/plugin.json``'s ``version``, the commit of the repository
holding the plugin root, and whether that repository has uncommitted changes. A root outside
any repository, as a marketplace install is, says so instead of naming a commit. A session
snapshot (``lib/plugin_snapshot.py``) is an export of one commit and no checkout: its commit is
the one the export recorded, it is never dirty, and ``git`` is not run in it, since there it
would name the repository around the snapshot. A snapshot whose commit cannot be read names
none, and the gap says why.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, TypeVar

from lib.plugin_snapshot import snapshot_identity
from lib.transcript_tail import message, read_tail

_T = TypeVar("_T")

#: How much of a transcript's end the first read takes, and how far the read may grow. A
#: parent transcript runs to hundreds of megabytes, and the row sought is the newest.
TAIL_START_BYTES = 256 * 1024
TAIL_CAP_BYTES = 16 * 1024 * 1024

#: How long the issuing row is waited for, and how often the file is read again meanwhile.
ROW_WAIT_S = 1.0
_POLL_S = 0.1

#: Each git call's own limit: the hook that computes the stamp runs under a fixed budget.
GIT_TIMEOUT_S = 1.5


class Turn(NamedTuple):
    """What the transcript says of the turn that made an act.

    Attributes:
        models: The issuing model first, then each advisor of the turn, without repeats.
        claude_code_version: The issuing row's ``version``, or ``None`` when it has none.
    """

    models: tuple[str, ...]
    claude_code_version: str | None


class PluginIdentity(NamedTuple):
    """The plugin that recorded an act.

    Attributes:
        version: ``plugin.json``'s ``version``, or ``None`` when it cannot be read.
        commit: The plugin repository's ``HEAD``, or ``None`` when there is none to read.
        dirty: Whether that repository has uncommitted changes; ``None`` when unknown.
        not_a_checkout: True when the plugin root is in no repository.
        gaps: What could not be read, in words for the hook's line.
    """

    version: str | None
    commit: str | None
    dirty: bool | None
    not_a_checkout: bool
    gaps: tuple[str, ...]


class AiStamp(NamedTuple):
    """A computed AI stamp.

    Attributes:
        stamp: The ``ai_stamp`` mapping, ready to write into a determination.
        gaps: What could not be read; empty when the stamp is whole.
    """

    stamp: dict[str, Any]
    gaps: tuple[str, ...]


def plugin_root() -> Path:
    """The plugin root: ``CLAUDE_PLUGIN_ROOT`` when set, else the directory above ``hooks/``."""
    env_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    return Path(env_root) if env_root else Path(__file__).resolve().parents[3]


def transcript_file(hook_input: Mapping[str, Any]) -> Path | None:
    """The transcript the act's call is recorded in.

    Args:
        hook_input: The hook payload.

    Returns:
        The subagent's own file when the payload names an ``agent_id``, else the payload's
        ``transcript_path``; ``None`` when the payload names no transcript.
    """
    path = hook_input.get("transcript_path")
    if not isinstance(path, str) or not path:
        return None
    agent_id = hook_input.get("agent_id")
    session_id = hook_input.get("session_id")
    if isinstance(agent_id, str) and agent_id and isinstance(session_id, str) and session_id:
        return Path(path).parent / session_id / "subagents" / f"agent-{agent_id}.jsonl"
    return Path(path)


def _issues(row: Mapping[str, Any], tool_use_id: str) -> bool:
    if row.get("type") != "assistant":
        return False
    content = message(row).get("content")
    return isinstance(content, list) and any(
        isinstance(block, Mapping)
        and block.get("type") == "tool_use"
        and block.get("id") == tool_use_id
        for block in content
    )


def _is_prompt(row: Mapping[str, Any]) -> bool:
    """A row the user typed, which starts a turn; a tool result or a meta row does not."""
    if row.get("type") != "user" or row.get("isMeta"):
        return False
    content = message(row).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    return isinstance(content, list) and not any(
        isinstance(block, Mapping) and block.get("type") == "tool_result" for block in content
    )


def _advisor_models(row: Mapping[str, Any]) -> list[str]:
    if row.get("type") != "assistant":
        return []
    usage = message(row).get("usage")
    iterations = usage.get("iterations") if isinstance(usage, Mapping) else None
    if not isinstance(iterations, list):
        return []
    return [
        item["model"]
        for item in iterations
        if isinstance(item, Mapping)
        and item.get("type") == "advisor_message"
        and isinstance(item.get("model"), str)
        and item["model"]
    ]


def advisors_inside(path: Path) -> tuple[tuple[str, ...], bool]:
    """The advisors that answered inside one subagent's run, from its own transcript.

    An advisor that was only offered leaves no answer, and is not among them.

    Args:
        path: The subagent's transcript, from :func:`transcript_file`.

    Returns:
        ``(models, whole)``: each advisor's model once, in the order first heard, and
        whether the read, the file's last :data:`TAIL_CAP_BYTES`, held all of it.

    Raises:
        OSError: When the transcript cannot be read.
    """
    rows, whole = read_tail(path, TAIL_CAP_BYTES)
    return tuple(dict.fromkeys(m for row in rows for m in _advisor_models(row))), whole


def _turn_from(rows: list[dict[str, Any]], tool_use_id: str, whole: bool) -> Turn | None:
    """The turn that issued the call, when the rows hold its issuing row and its start."""
    issuing = next(
        (i for i in range(len(rows) - 1, -1, -1) if _issues(rows[i], tool_use_id)), None
    )
    if issuing is None:
        return None
    start = next((i for i in range(issuing - 1, -1, -1) if _is_prompt(rows[i])), None)
    if start is None and not whole:
        return None
    row = rows[issuing]
    model = message(row).get("model")
    models: list[str] = [model] if isinstance(model, str) and model else []
    for earlier in rows[(start or 0) : issuing + 1]:
        for advisor in _advisor_models(earlier):
            if advisor not in models:
                models.append(advisor)
    version = row.get("version")
    return Turn(tuple(models), version if isinstance(version, str) and version else None)


def _read_until(path: Path, wait_s: float, pick: Callable[[list[dict[str, Any]], bool], _T | None]) -> _T | None:
    """Read the transcript's tail until ``pick`` finds what it looks for, or ``wait_s`` passes.

    Each read starts at :data:`TAIL_START_BYTES` from the end and grows, up to
    :data:`TAIL_CAP_BYTES`, while ``pick`` finds nothing; ``pick`` is told whether the rows it is
    handed reach back as far as the read will go. A file without what is sought is read again
    until ``wait_s`` has passed.
    """
    deadline = time.monotonic() + wait_s
    while True:
        nbytes = TAIL_START_BYTES
        while True:
            try:
                rows, whole = read_tail(path, nbytes)
            except OSError:
                rows, whole = [], True
            found = pick(rows, whole or nbytes >= TAIL_CAP_BYTES)
            if found is not None or whole or nbytes >= TAIL_CAP_BYTES:
                break
            nbytes = min(nbytes * 4, TAIL_CAP_BYTES)
        if found is not None or time.monotonic() >= deadline:
            return found
        time.sleep(min(_POLL_S, max(0.0, deadline - time.monotonic())))


def find_issuing_turn(path: Path, tool_use_id: str, wait_s: float = ROW_WAIT_S) -> Turn | None:
    """Read the turn that issued a call, from the transcript's tail.

    The read grows from the tail until it holds the issuing row and the prompt that began its
    turn, and waits for the row to land.

    Args:
        path: The transcript, from :func:`transcript_file`.
        tool_use_id: The call's id, from the hook payload.
        wait_s: How long to wait for the row to land.

    Returns:
        The turn's models and version, or ``None`` when the row was not found in time.
    """
    return _read_until(path, wait_s, lambda rows, whole: _turn_from(rows, tool_use_id, whole))


def _newest_version(rows: list[dict[str, Any]]) -> str | None:
    versions = (row.get("version") for row in reversed(rows))
    return next((version for version in versions if isinstance(version, str) and version), None)


def _call_input(rows: list[dict[str, Any]], tool_use_id: str) -> dict[str, Any] | None:
    row = next((row for row in reversed(rows) if _issues(row, tool_use_id)), None)
    if row is None:
        return None
    block = next(b for b in message(row)["content"] if isinstance(b, Mapping) and b.get("id") == tool_use_id)
    found = block.get("input")
    return dict(found) if isinstance(found, Mapping) else {}


def find_call_input(path: Path, tool_use_id: str, wait_s: float = ROW_WAIT_S) -> dict[str, Any] | None:
    """Read a call's input as it was issued, from its own row in the transcript's tail.

    A hook whose payload carries an input rebuilt by the client, rather than the one the model
    sent, reads the original here. The read grows from the tail until it holds the issuing row,
    and waits for the row to land.

    Args:
        path: The transcript, from :func:`transcript_file`.
        tool_use_id: The call's id, from the hook payload.
        wait_s: How long to wait for the row to land.

    Returns:
        The call's ``tool_use`` input, ``{}`` when the block carries no object as its input, or
        ``None`` when the row was not found in time.
    """
    return _read_until(path, wait_s, lambda rows, _whole: _call_input(rows, tool_use_id))


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # A child must not inherit an index or a repository a calling git process named; the
    # ceiling, which only narrows the search, is kept.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") or key == "GIT_CEILING_DIRECTORIES"
    }
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_S,
        env=env,
        check=False,
    )


def plugin_identity(root: Path) -> PluginIdentity:
    """The plugin's version, commit and dirty flag.

    A session snapshot names the commit it was exported from and is clean, and no ``git`` runs
    for it; any other root is asked of ``git``.

    Args:
        root: The plugin root, the directory holding ``.claude-plugin/plugin.json``.

    Returns:
        What could be read, and the gaps in words.
    """
    gaps: list[str] = []
    version: str | None = None
    manifest = Path(root) / ".claude-plugin" / "plugin.json"
    try:
        value = json.loads(manifest.read_text(encoding="utf-8")).get("version")
        version = value if isinstance(value, str) and value else None
        if version is None:
            gaps.append(f"{manifest} names no version")
    except (OSError, ValueError, AttributeError) as exc:
        gaps.append(f"plugin.json not read ({type(exc).__name__})")

    snapshot = snapshot_identity(root)
    if snapshot.is_snapshot:
        if snapshot.sha is None:
            gaps.append(f"the plugin's commit not read: {snapshot.problem}")
            return PluginIdentity(version, None, None, False, tuple(gaps))
        return PluginIdentity(version, snapshot.sha, False, False, tuple(gaps))

    try:
        head = _git(Path(root), "rev-parse", "HEAD")
    except (OSError, subprocess.TimeoutExpired) as exc:
        gaps.append(f"the plugin's commit not read ({type(exc).__name__})")
        return PluginIdentity(version, None, None, False, tuple(gaps))
    if head.returncode != 0:
        if "not a git repository" in head.stderr:
            return PluginIdentity(version, None, None, True, tuple(gaps))
        gaps.append(f"the plugin's commit not read (git exited {head.returncode})")
        return PluginIdentity(version, None, None, False, tuple(gaps))
    commit = head.stdout.strip() or None

    dirty: bool | None = None
    try:
        status = _git(Path(root), "status", "--porcelain")
        if status.returncode == 0:
            dirty = bool(status.stdout.strip())
        else:
            gaps.append(f"the plugin's dirty flag not read (git exited {status.returncode})")
    except (OSError, subprocess.TimeoutExpired) as exc:
        gaps.append(f"the plugin's dirty flag not read ({type(exc).__name__})")
    return PluginIdentity(version, commit, dirty, False, tuple(gaps))


def compute_ai_stamp(
    hook_input: Mapping[str, Any],
    root: Path,
    wait_s: float = ROW_WAIT_S,
    models: Sequence[str] | None = None,
) -> AiStamp:
    """Compute the AI stamp of the act a hook payload names.

    Args:
        hook_input: The PostToolUse payload of the act's call.
        root: The plugin root, from :func:`plugin_root`.
        wait_s: How long the issuing row is waited for.
        models: The act's models, when the caller knows them and they are not the issuing
            turn's. The transcript then gives the version only, and no row is waited for.

    Returns:
        The stamp, partial when a part could not be read, and the gaps in words.
    """
    gaps: list[str] = []
    turn: Turn | None = None
    version: str | None = None
    path = transcript_file(hook_input)
    tool_use_id = hook_input.get("tool_use_id")
    if path is None or not isinstance(tool_use_id, str) or not tool_use_id:
        gaps.append("the hook input names no transcript_path or no tool_use_id")
    else:
        waited = wait_s if models is None else 0
        turn = find_issuing_turn(path, tool_use_id, waited)
        version = (
            turn.claude_code_version
            if turn
            else _read_until(path, 0, lambda rows, _whole: _newest_version(rows))
        )
        if turn is None and (models is None or version is None):
            source = (
                f"an earlier row gives its Claude Code version, {version}"
                if version
                else "no earlier row holds a Claude Code version"
            )
            gaps.append(
                f"the row issuing {tool_use_id} was not in {path} within {waited:g} s; {source}"
            )
    identity = plugin_identity(root)
    gaps += identity.gaps
    if models is None:
        models = turn.models if turn else ()
    stamp: dict[str, Any] = {
        "models": list(models),
        "claude_code_version": version,
        "plugin_version": identity.version,
        "plugin_commit": identity.commit,
    }
    if identity.dirty is not None:
        stamp["plugin_dirty"] = identity.dirty
    if identity.not_a_checkout:
        stamp["plugin_not_a_checkout"] = True
    return AiStamp(stamp, tuple(gaps))
