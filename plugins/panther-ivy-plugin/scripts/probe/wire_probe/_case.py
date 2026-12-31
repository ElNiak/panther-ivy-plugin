"""A Probe case, loaded and staged: everything a refusal needs is decided before anything is written.

:func:`load` reads a case (a file or a mapping), refuses a key the harness does not read, applies
the command line's overrides and the defaults, and refuses a case whose expectations cannot be
scored. :func:`stage` places it under a run directory: it computes the scratch tree, the session's
working directory and environment, and the expanded prompt and messages, and it refuses every case
that can be refused without launching anything. Neither creates a directory or writes a file, so a refused case leaves nothing behind.

A refusal is a :class:`CaseRefused` whose text starts ``VOID:``: a case the harness cannot run says
nothing about the plugin. The command line ends such a run with the VOID exit code.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ._case_format import (
    ARM_DIRECTIVE,
    BLOCK_CHECKS,
    BLOCK_KEYS,
    CASE_KEYS,
    CHECK_KEYS,
    KILL_DIRECTIVE,
    KILL_MODES,
    RUN_WIDE_KEYS,
    SLEEP_DIRECTIVE,
    TEXT_ITEM_KEYS,
    TURN_ITEM_KEYS,
    compiles,
    run_wide_items,
    turn_items,
)

#: The harness's own plugin root: ``plugins/panther-ivy-plugin``, three levels above this package.
HARNESS_PLUGIN_ROOT = Path(__file__).resolve().parents[3]

#: What ``setup.copy_tree`` leaves out, at any depth: a copied ``.ivy-index/`` turns on
#: ``mcp/indexing-ready.py``'s offline-index signal, and a copied ``.panther-ivy/`` journal or flag,
#: or ``.observability/`` record, feeds the probe's own SessionStart sweeps.
COPY_EXCLUDED = (".ivy-index", ".panther-ivy", ".observability")


class CaseRefused(Exception):
    """A case the harness refuses before launching anything; its text starts ``VOID:``."""


@dataclass(frozen=True)
class Roots:
    """The directories outside a run that loading and staging read, each read when it is made.

    Attributes:
        plugin: The plugin under test, handed to ``claude`` as ``--plugin-dir``.
        cwd: The live directory a case that declares no ``cwd`` runs in.
        launch: The directory the harness was launched from; its outermost git superproject
            bounds what ``setup.copy_tree`` may copy.
        temp: The temp root the scratch tree goes under.
    """

    plugin: Path = field(default_factory=lambda: HARNESS_PLUGIN_ROOT)
    cwd: Path = field(default_factory=lambda: Path(os.getcwd()))
    launch: Path = field(default_factory=Path.cwd)
    temp: Path = field(default_factory=lambda: Path(tempfile.gettempdir()))


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


@dataclass(frozen=True)
class Case:
    """A Probe case after loading: overrides and defaults applied, placeholders not yet expanded.

    Attributes:
        name: The case's name, or ``None`` for a case given only on the command line.
        fields: The case's keys, read-only all the way down.
    """

    name: str | None
    fields: Mapping[str, Any]

    def get(self, key: str, default: Any = None) -> Any:
        """Return one key of the case, read-only, or ``default``."""
        return self.fields.get(key, default)

    def as_spec(self) -> dict[str, Any]:
        """Return the case as a fresh mutable mapping, the shape a recording works on."""
        return _thaw(self.fields)


@dataclass(frozen=True)
class StagedCase:
    """A case placed under its run directory, with nothing created yet.

    Attributes:
        case: The loaded case.
        out: The run directory.
        scratch: The scratch directory the run will create, resolved.
        cwd: The directory the session will run in.
        env: The case's environment, expanded, with the harness's defaults.
        prompt: The prompt, expanded, or ``None``; ``{sid}`` waits for the session id.
        messages: The messages, expanded; ``{sid}`` waits for the session id.
        add_dirs: The directories the session is given beyond its cwd.
        copies: Each planned ``setup.copy_tree`` copy as ``(dest, source, source path, dest path)``.
        plugin_name: The name the plugin under test declares in its manifest.
        run_dirs: The directories the run creates before it seeds scratch: the case's own cwd
            when it names one, and ``{scratch}/run`` when the harness gave the engine's runtime
            directory its default.
    """

    case: Case
    out: Path
    scratch: Path
    cwd: str
    env: Mapping[str, str]
    prompt: str | None
    messages: tuple[str, ...]
    add_dirs: tuple[str, ...]
    copies: tuple[tuple[str, str, Path, Path], ...]
    plugin_name: str
    run_dirs: tuple[Path, ...]


def plugin_name(plugin_dir: Path) -> str:
    """Return the ``name`` declared in the plugin manifest under ``plugin_dir``.

    Raises:
        CaseRefused: The manifest cannot be read or names no plugin.
    """
    manifest = plugin_dir / ".claude-plugin" / "plugin.json"
    try:
        return json.loads(manifest.read_text())["name"]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise CaseRefused(f"VOID: cannot read plugin name from {manifest}: {exc}") from exc


# --------------------------------------------------------------------------------------- load


def _refuse_unread_keys(spec: Mapping) -> None:
    """Refuse a key the harness does not read, at the top level or in a checked block.

    Such a key runs a case other than the one written: a misspelt ``max_turn`` is ignored and the
    default used, and a key the run writes for itself (``add_dirs``, ``settings_file``, ``live_pid``)
    would reach the run. Checked on the case as written, before any override or default.

    Args:
        spec: The case's mapping, as read.

    Raises:
        CaseRefused: Naming the key, with its block, and the keys allowed there.
    """
    for key in spec:
        if key not in CASE_KEYS:
            raise CaseRefused(
                f"VOID: case key {key!r} is not one the harness reads; a case may carry "
                f"{', '.join(CASE_KEYS)}"
            )
    for block, allowed in BLOCK_KEYS.items():
        value = spec.get(block)
        if not isinstance(value, Mapping):
            continue
        for key in value:
            if key not in allowed:
                raise CaseRefused(
                    f"VOID: case key {f'{block}.{key}'!r} is not one the harness reads; {block} may "
                    f"carry {', '.join(allowed)}"
                )


def _validate_turn_items(where: str, holder: Mapping) -> None:
    """Refuse a turn entry's or a branch's item that cannot be read.

    The items are ``says``, ``lacks``, ``hook_says``, ``hook_lacks``, ``calls``, ``transitions``
    and ``block``.

    Args:
        where: The field's path, for the message.
        holder: The turn entry or the ``any_of`` branch.

    Raises:
        CaseRefused: Naming the field at fault.
    """
    for key in TEXT_ITEM_KEYS:
        for item in holder.get(key) or []:
            if ("regex" in item) == ("contains" in item):
                raise CaseRefused(f"VOID: {where}.{key}: give a regex or a contains, one of the two: {item!r}")
            fault = compiles(item["regex"]) if "regex" in item else None
            if fault:
                raise CaseRefused(f"VOID: {where}.{key}: the regex {fault}")
    for call in holder.get("calls") or []:
        if not call.get("tool"):
            raise CaseRefused(f"VOID: {where}.calls: a call names its tool: {call!r}")
        for name, pattern in (call.get("input") or {}).items():
            fault = compiles(pattern)
            if fault:
                raise CaseRefused(f"VOID: {where}.calls: the regex for input {name!r}: {fault}")
    for item in holder.get("transitions") or []:
        if not isinstance(item, Mapping) or not isinstance(item.get("journal"), str):
            raise CaseRefused(f"VOID: {where}.transitions: an item names the journal it reads: {item!r}")
        last = item.get("last", 3)
        if not isinstance(last, int) or isinstance(last, bool) or last < 1:
            raise CaseRefused(
                f"VOID: {where}.transitions: last is how many of the newest rows to read, from 1, and it is {last!r}"
            )
    for item in holder.get("block") or []:
        if not isinstance(item, Mapping) or set(item) != {"check"} or item["check"] not in BLOCK_CHECKS:
            raise CaseRefused(
                f"VOID: {where}.block: an item holds one key, check, naming {' or '.join(BLOCK_CHECKS)}: {item!r}"
            )


def _validate_tool_results(where: str, entries: object) -> None:
    """Refuse a ``tool_results`` check that cannot be read, at ``expect`` level or in a branch.

    Raises:
        CaseRefused: Naming the entry at fault.
    """
    for index, entry in enumerate(entries if isinstance(entries, list) else [entries], 1):
        at = f"{where}[{index}]"
        if not isinstance(entry, Mapping) or not entry.get("tool"):
            raise CaseRefused(f"VOID: {at} names no tool: {entry!r}")
        if entry.get("in", "any") not in ("parent", "subagent", "any"):
            raise CaseRefused(f'VOID: {at}: "in" is {entry["in"]!r}; use "parent", "subagent" or "any"')
        contains = entry.get("contains", [])
        if not isinstance(contains, list) or not all(isinstance(string, str) for string in contains):
            raise CaseRefused(f"VOID: {at}: contains is a list of strings, and it is {contains!r}")


def _validate_files(where: str, entries: object) -> None:
    """Refuse a ``files`` check that names no path, at ``expect`` level or in a branch.

    Raises:
        CaseRefused: Naming the entry at fault.
    """
    for index, entry in enumerate(entries if isinstance(entries, list) else [entries], 1):
        if not isinstance(entry, Mapping) or not isinstance(entry.get("path"), str):
            raise CaseRefused(f"VOID: {where}[{index}] names the path it checks: {entry!r}")


def _validate_expect(expect: Mapping) -> None:
    """Refuse a case whose expectations cannot be scored, before anything is launched.

    Args:
        expect: The case's ``expect`` block, with the command line's overrides applied and no
            default filled in yet.

    Raises:
        CaseRefused: Naming the field at fault.
    """
    scored_by = expect.get("scored_by", "delivery")
    if scored_by not in ("delivery", "checks"):
        raise CaseRefused(f'VOID: expect.scored_by is {scored_by!r}; use "delivery" or "checks"')
    if scored_by == "checks":
        if "delivery" in expect:
            raise CaseRefused(
                'VOID: a case with expect.scored_by "checks" names no expect.delivery: '
                "its verdict does not read one"
            )
        if not any(expect.get(key) for key in CHECK_KEYS):
            raise CaseRefused(
                'VOID: a case with expect.scored_by "checks" holds no check, so it would pass '
                f"by asserting nothing; give one of {', '.join(CHECK_KEYS)}"
            )
    for index, entry in enumerate(expect.get("turns") or [], 1):
        where = f"expect.turns[{index}]"
        number = entry.get("message")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise CaseRefused(f"VOID: {where} names no message; give the number of a sent message, from 1")
        for key in RUN_WIDE_KEYS:
            if key in entry:
                raise CaseRefused(
                    f"VOID: {where} holds {key}, which reads the whole run; put it at expect level, or "
                    "in an any_of branch when only one ending of the turn leaves it"
                )
        if "any_of" not in entry:
            _validate_turn_items(where, entry)
            continue
        branches = entry["any_of"]
        if any(entry.get(key) for key in TURN_ITEM_KEYS):
            raise CaseRefused(f"VOID: {where} holds any_of and items of its own; put every item in a branch")
        if not isinstance(branches, list) or not branches:
            raise CaseRefused(f"VOID: {where}.any_of is a non-empty list of branches, and it is {branches!r}")
        for position, branch in enumerate(branches, 1):
            at = f"{where}.any_of[{position}]"
            if not isinstance(branch, dict) or not (turn_items(branch) or run_wide_items(branch)):
                raise CaseRefused(
                    f"VOID: {at} holds no {', '.join(TURN_ITEM_KEYS + RUN_WIDE_KEYS)} item: {branch!r}"
                )
            _validate_turn_items(at, branch)
            if "files" in branch:
                _validate_files(f"{at}.files", branch["files"])
            if "tool_results" in branch:
                _validate_tool_results(f"{at}.tool_results", branch["tool_results"])
    ready = expect.get("ready")
    if ready is not None:
        if not isinstance(ready, dict):
            raise CaseRefused(f"VOID: expect.ready is a mapping with servers and lines, and it is {ready!r}")
        servers = ready.get("servers", [])
        if not isinstance(servers, list) or not all(isinstance(name, str) for name in servers):
            raise CaseRefused(f"VOID: expect.ready.servers is a list of server names, and it is {servers!r}")
        lines = ready.get("lines", [])
        if not isinstance(lines, list):
            raise CaseRefused(f"VOID: expect.ready.lines is a list of regexes, and it is {lines!r}")
        for pattern in lines:
            fault = compiles(pattern)
            if fault:
                raise CaseRefused(f"VOID: expect.ready.lines: the regex {fault}")
    if expect.get("tool_results"):
        _validate_tool_results("expect.tool_results", expect["tool_results"])
    if expect.get("files"):
        _validate_files("expect.files", expect["files"])


def _validate_setup(setup: Mapping) -> None:
    """Refuse a malformed ``setup.manifest_keys`` entry before anything is launched.

    Raises:
        CaseRefused: Naming the entry at fault.
    """
    for index, entry in enumerate(setup.get("manifest_keys") or [], 1):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("key"), str)
        ):
            raise CaseRefused(
                f"VOID: setup.manifest_keys[{index}] names a manifest path and a requirement key, "
                f"both strings, and it is {entry!r}"
            )


def _validate_messages(messages: object) -> None:
    """Refuse a ``SLEEP:`` line whose seconds are not a finite, non-negative number.

    The line is performed between turns, after the session has started; a value ``float`` cannot
    read would end the run there, so it is refused while nothing has been written.

    Raises:
        CaseRefused: Naming the line at fault.
    """
    for index, message in enumerate(messages if isinstance(messages, (list, tuple)) else [], 1):
        if not isinstance(message, str) or not message.startswith(SLEEP_DIRECTIVE):
            continue
        try:
            seconds = float(message[len(SLEEP_DIRECTIVE):])
        except ValueError:
            seconds = math.nan
        if not math.isfinite(seconds) or seconds < 0:
            raise CaseRefused(
                f"VOID: messages[{index}] is {message!r}; a SLEEP: line gives a number of seconds, "
                "such as SLEEP:5"
            )


def _validate_answer_questions(spec: Mapping[str, Any]) -> None:
    """Refuse an ``answer_questions`` that is not a boolean, or that is set on a one-shot case.

    The question host answers on the session's stdin, which only a driven case (``messages``) keeps
    open; a one-shot session would run without the answers the case was written to give.

    Raises:
        CaseRefused: Naming the value, or the missing ``messages``.
    """
    answers = spec.get("answer_questions", False)
    if not isinstance(answers, bool):
        raise CaseRefused(f"VOID: answer_questions is {answers!r}; give true or false")
    if answers and not spec.get("messages"):
        raise CaseRefused(
            "VOID: answer_questions needs a driven case (messages); a one-shot session takes no answer"
        )


def _validate_message_wait(spec: Mapping[str, Any]) -> None:
    """Refuse a ``message_wait_s`` that is no positive number of seconds, or that a one-shot case sets.

    It bounds how long each sent line waits for its turn's result; a one-shot session sends no
    line, and its wall clock is the command line's ``--timeout``.

    Raises:
        CaseRefused: Naming the value, or the missing ``messages``.
    """
    if "message_wait_s" not in spec:
        return
    seconds = spec["message_wait_s"]
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not math.isfinite(seconds)
        or seconds <= 0
    ):
        raise CaseRefused(f"VOID: message_wait_s is {seconds!r}; give a positive number of seconds")
    if not spec.get("messages"):
        raise CaseRefused(
            "VOID: message_wait_s needs a driven case (messages); a one-shot session is bounded by --timeout"
        )


def load(
    source: Path | Mapping | None,
    *,
    name: str | None = None,
    overrides: Mapping | None = None,
    roots: Roots | None = None,
) -> Case:
    """Load a Probe case, apply the command line's overrides and the defaults, and validate it.

    Args:
        source: A case file, a case's mapping, or ``None`` for a case given only by overrides.
        name: The case's name; a case file's stem when left out.
        overrides: What the command line sets, each key replacing the case's: ``prompt``,
            ``messages``, ``tokens``, ``allowed_tools``; ``expect`` (``event``, ``hook``,
            ``delivery``) and ``env`` are merged into the case's; a ``max_turns`` that is not set
            leaves the case's, or 12.
        roots: The outside directories; read now when left out.

    Returns:
        The case, read-only.

    Raises:
        CaseRefused: The file is missing or not JSON, it carries a key the harness does not read
            (``CASE_KEYS``, ``BLOCK_KEYS``), its expectations cannot be scored, a
            ``setup.manifest_keys`` entry is malformed, a ``SLEEP:`` line gives no number of
            seconds, it has no prompt or no token it needs, its ``answer_questions`` is not
            true or false, or is true on a case with no ``messages``, or its ``message_wait_s`` is
            no positive number of seconds, or is set on a case with no ``messages``.
    """
    roots = roots or Roots()
    overrides = overrides or {}
    spec: dict[str, Any]
    if isinstance(source, Path):
        if not source.exists():
            raise CaseRefused(f"VOID: no case file {source}")
        try:
            spec = json.loads(source.read_text())
        except json.JSONDecodeError as exc:
            raise CaseRefused(f"VOID: case {source} is not valid JSON: {exc}") from exc
        name = name or source.stem
    else:
        spec = _thaw(source or {})
    _refuse_unread_keys(spec)
    if name:
        spec["case_name"] = name
    for key in ("prompt", "messages", "tokens"):
        if key in overrides:
            spec[key] = _thaw(overrides[key])
    spec.setdefault("expect", {})
    for key, value in (overrides.get("expect") or {}).items():
        spec["expect"][key] = value
    _validate_expect(spec["expect"])
    _validate_setup(spec.get("setup") or {})
    _validate_messages(spec.get("messages"))
    scored_by_checks = spec["expect"].get("scored_by") == "checks"
    if not scored_by_checks:
        spec["expect"].setdefault("delivery", "parent")
    if "allowed_tools" in overrides:
        spec["allowed_tools"] = overrides["allowed_tools"]
    spec["max_turns"] = overrides.get("max_turns") or spec.get("max_turns", 12)
    spec["plugin_dir"] = str(Path(roots.plugin).resolve())
    # A case may declare ``"cwd": "{scratch}"``. Kept aside here and applied by staging once the
    # scratch directory is known; the live directory a case without that key runs in is the roots'.
    spec["case_cwd"] = spec.pop("cwd", None)
    spec["cwd"] = str(Path(roots.cwd).resolve())
    spec.setdefault("env", {})
    for key, value in (overrides.get("env") or {}).items():
        spec["env"][key] = value
    if not (spec.get("prompt") or spec.get("messages")):
        raise CaseRefused("VOID: a prompt, prompt file, messages file, or case is required")
    _validate_answer_questions(spec)
    _validate_message_wait(spec)
    if scored_by_checks:
        # No delivery is read, so there is no injection a discriminator would have to recognise.
        spec["tokens"] = spec.get("tokens") or []
    elif not spec.get("tokens"):
        raise CaseRefused("VOID: at least one discriminator token is required (--token or case.tokens)")
    return Case(name=name, fields=_freeze(spec))


# -------------------------------------------------------------------------------------- stage


def scratch_dir(out: Path, temp: Path) -> Path:
    """The scratch directory of the run in ``out``, resolved; it is not created here.

    The scratch directory lives under the user's temp root, never under the run directory: Claude
    Code refuses a model-issued Write anywhere below ``~/.claude`` as "a sensitive file" (measured
    2026-09-10, run ``laws-20260910-120513``), and the default run root is there. The harness copies
    the scratch tree back into the run directory after the run.
    """
    # Resolved, so every consumer is handed one string for this directory (Statusline Repair
    # ticket 40, item 6). The cwd below was always resolved, but ``{scratch}`` was not: the
    # launcher then hashed ``IVY_WORKSPACE_ROOT`` as given (it hashes the real path now) and the
    # sidecar hashes the root it holds, so behind ``/tmp`` -> ``/private/tmp`` (this machine's sandboxed
    # temp root, ``/tmp/claude-501``) or ``/var`` -> ``/private/var`` a scratch root named two
    # workspaces. The 2026-10-03 runs agreed only because their temp root held no symlink.
    return (Path(temp) / "ivy-wire-probe" / out.name / "scratch").resolve()


def expand_spec(spec: dict, scratch: Path, out: Path) -> bool:
    """Place a case's mapping in its scratch tree: its cwd, its environment, its placeholders.

    Sets ``scratch_dir`` and ``cwd``, fills the environment's defaults, expands ``{scratch}``,
    ``{cwd}``, ``{path}`` and ``{obs}`` in the prompt, the messages and the environment, and adds
    scratch to ``add_dirs`` when the case names it. Nothing is created and nothing is refused.

    Args:
        spec: The case as :meth:`Case.as_spec` returns it; changed in place.
        scratch: The run's scratch directory (:func:`scratch_dir`).
        out: The run directory.

    Returns:
        Whether the engine's runtime directory defaulted to ``{scratch}/run``, which the run must
        then create.
    """
    spec["scratch_dir"] = str(scratch)
    # A case that declares ``"cwd": "{scratch}"`` runs INSIDE the scratch tree, so no
    # workspace root can resolve from it. Applied before ``fill`` so ``{cwd}`` in a
    # prompt or an expected path names the directory the session really enters.
    case_cwd = spec.get("case_cwd")
    if case_cwd:
        spec["cwd"] = str(Path(case_cwd.replace("{scratch}", str(scratch))).resolve())
    # The same rule for the engine's runtime directory, which holds every workspace's sidecar port
    # file, and it applies to EVERY case, live cwd included (Statusline Repair ticket 40, item 2,
    # from 31's ruling R6). A live-cwd probe inherited it: on 2026-10-03
    # (``plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206``) the probe's LSP sidecar wrote
    # the LIVE workspace's ``/tmp/ivy-mcp-468dbde5ba31.port`` and removed it at exit, because the
    # port in it was its own -- so every live session's MCP server lost its sidecar. A value the case
    # sets wins. The directory is made by the run: the sidecar ``open()``s its port file in it and
    # writes nothing when it is missing (``ivy_lsp/mcp/sidecar.py::_write_port_file``).
    if spec.get("env") is None:
        spec["env"] = {}
    runtime_defaulted = "IVY_LSP_RUNTIME_DIR" not in spec["env"]
    if runtime_defaulted:
        spec["env"]["IVY_LSP_RUNTIME_DIR"] = "{scratch}/run"
    # The same rule for the statusline cache root, live cwd included. The hooks write
    # the workspace's shared section there, the selected group's ``workflow``, so a
    # live-cwd probe left it inherited and wrote into the live cache, the one every live
    # session's bar reads. A value the case sets wins. Nothing is made here: the cache
    # writers create the directory on first write.
    if "PANTHER_IVY_STATUSLINE_CACHE_ROOT" not in spec["env"]:
        spec["env"]["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] = "{scratch}/statusline-cache"
    # A scratch cwd hides the live root only if the environment does not name it (hook-review
    # ticket 13). A probe launched from a plugin session's Bash tool inherits IVY_WORKSPACE_ROOT
    # -- the live panther_ivy root, measured 2026-09-21 -- and resolve_workspace_root() takes
    # that variable BEFORE it walks, so ticket 26's mechanism (an orphan sweep handed the live
    # root) was still reachable from scratch, and mcp/indexing-ready.py's offline-index signal
    # turned on. Ticket 13 blanked it; a blank root is unset to every reader, so the launcher then
    # walked for one (``detect_ivy_workspace``; Statusline Repair ticket 41 deleted that walk) and
    # adopted a temp root as a standalone workspace through other sessions' residue -- why
    # mcp-health-deny's ivy-tools never connected on 2026-09-30. So the root is scratch itself (Statusline Repair ticket 40, item 1, from 31's
    # ruling R2): the launcher stops at ``start-ivy-server.sh:39`` and nothing walks. A value the
    # case sets itself wins; a live-cwd case keeps what it inherited.
    in_scratch = Path(spec["cwd"]).resolve().is_relative_to(scratch)
    if in_scratch and "IVY_WORKSPACE_ROOT" not in spec["env"]:
        spec["env"]["IVY_WORKSPACE_ROOT"] = str(scratch)
    # Plain token substitution, not ``str.format``: a prompt that quotes a JSON
    # object (an MCP-call probe) carries literal braces that ``format`` would
    # parse as placeholders and reject with ``KeyError``.
    # ``{path}`` is the harness's own PATH, so a case can PREPEND a directory
    # (``"{scratch}/bin:{path}"``) instead of replacing the whole variable --
    # ``env`` is applied wholesale, and a case that spells out this machine's
    # PATH would not be portable. Added for hook-tool-contract ticket 20, whose
    # case puts a hanging ``ps`` in front of the real one.
    fill = {
        "{scratch}": str(scratch),
        "{cwd}": spec["cwd"],
        "{path}": os.environ.get("PATH", ""),
        # The run's observability directory, the one the session's environment names as
        # IVY_OBSERVABILITY_DIR (Statusline Repair ticket 20). ``{sid}`` follows later, once the
        # run has minted the session id.
        "{obs}": str(out / "obs"),
    }

    def _expand(text: str) -> str:
        for token, value in fill.items():
            text = text.replace(token, value)
        return text

    if spec.get("prompt"):
        spec["prompt"] = _expand(spec["prompt"])
    if spec.get("messages"):
        spec["messages"] = [_expand(m) for m in spec["messages"]]
    # ``env`` expands too, so a case can redirect a machine-shared path at a
    # per-run directory, ``{"IVY_LSP_RUNTIME_DIR": "{scratch}/run"}`` say. Without
    # this a case that wants to observe such state has to write to the real one,
    # which every other session on the machine reads.
    if spec.get("env"):
        spec["env"] = {key: _expand(value) for key, value in spec["env"].items()}
    # ``seed.prompt`` is checked here but expanded later (when the run mints the session ids) --
    # so this looks for the token, not the expanded path. Without it a two-phase case
    # whose SEED writes to scratch while its main prompt does not gets no ``--add-dir`` and the
    # write is refused.
    wants_scratch = (
        "{scratch}" in json.dumps(spec.get("setup") or {})
        or "scratch" in spec.get("prompt", "")
        or "{scratch}" in str((spec.get("seed") or {}).get("prompt", ""))
        or bool(spec.get("messages") and any("scratch" in m for m in spec["messages"]))
    )
    if wants_scratch:
        spec.setdefault("add_dirs", []).append(str(scratch))
    return runtime_defaulted


def repository_root(start: Path) -> Path | None:
    """The outermost git work tree enclosing ``start``, followed up through its superprojects.

    Statusline Repair ticket 40, plan-time ruling P2: this is the boundary of ``setup.copy_tree``.
    In this checkout the plugin repository is a submodule of ``panther_ivy``, itself a submodule of
    PANTHER, and ticket 43(a) copies ``panther_ivy/protocol-testing/<p>`` -- so the plugin
    repository alone is too narrow. It is found from the directory the harness is launched in, not
    from the harness's own, because a run from a ``git archive`` has no ``.git`` of its own.

    Args:
        start: The directory to begin from.

    Returns:
        The resolved root, or ``None`` when ``start`` is in no git work tree.
    """
    # Without GIT_* variables: an inherited GIT_DIR or GIT_WORK_TREE (set inside a git hook) would
    # answer for that repository instead of ``start``'s, and widen or move the boundary.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(where: Path, *args: str) -> str:
        try:
            done = subprocess.run(
                ["git", "-C", str(where), "rev-parse", *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return done.stdout.strip() if done.returncode == 0 else ""

    top = git(start, "--show-toplevel")
    if not top:
        return None
    root = Path(top)
    while superproject := git(root, "--show-superproject-working-tree"):
        root = Path(superproject)
    return root.resolve()


def plan_copies(
    copies: Mapping[str, str], scratch: Path, root: Path | None
) -> list[tuple[str, str, Path, Path]]:
    """Check each ``setup.copy_tree`` entry and say what it will copy, copying nothing.

    Statusline Repair ticket 40, item 5 (31's ruling R8). ``{"<dest in scratch>": "<source>"}``,
    the source relative to ``root`` (:func:`repository_root`, plan-time ruling P2) and required
    inside it, so a case can copy a protocol tree large enough to index for minutes (43(a)) and
    nothing from outside the repository. A symlink that resolves outside the repository is refused
    rather than copied. ``COPY_EXCLUDED`` is not walked.

    Args:
        copies: The case's ``setup.copy_tree``.
        scratch: The resolved scratch directory.
        root: The repository root, or ``None`` when the harness was not launched in a work tree.

    Returns:
        ``(dest, source, source path, dest path)`` for each entry, in order.

    Raises:
        CaseRefused: No repository, a source outside it or not a directory, a symlink leaving it,
            or a destination leaving scratch.
    """
    if not copies:
        return []
    if root is None:
        raise CaseRefused(
            "VOID: setup.copy_tree needs the harness launched inside a git work tree, whose "
            "outermost superproject bounds what may be copied"
        )
    planned: list[tuple[str, str, Path, Path]] = []
    for dest_rel, src_rel in copies.items():
        src = (root / src_rel).resolve()
        if not src.is_relative_to(root):
            raise CaseRefused(f"VOID: setup.copy_tree source {src_rel!r} is outside the repository {root}")
        if not src.is_dir():
            raise CaseRefused(f"VOID: setup.copy_tree source {src_rel!r} is not a directory")
        dest = (scratch / dest_rel).resolve()
        if not dest.is_relative_to(scratch) or dest == scratch:
            raise CaseRefused(f"VOID: setup.copy_tree destination {dest_rel!r} leaves scratch")
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if d not in COPY_EXCLUDED]
            for entry_name in [*dirnames, *filenames]:
                entry = Path(dirpath) / entry_name
                if entry.is_symlink() and not entry.resolve().is_relative_to(root):
                    raise CaseRefused(
                        f"VOID: setup.copy_tree source {src_rel!r} holds a symlink leaving the "
                        f"repository: {entry.relative_to(src)} -> {entry.resolve()}"
                    )
        planned.append((dest_rel, src_rel, src, dest))
    return planned


def _copied(rel: str, scratch: Path, copies: list[tuple[str, str, Path, Path]]) -> bool:
    """Return whether a planned ``setup.copy_tree`` copy puts a file at ``rel`` in scratch.

    It does when ``rel`` lies under a copy's destination and the matching path in that copy's
    source is a file, outside the state directories the copy leaves out.
    """
    if rel.startswith("{obs}/"):
        return False
    target = (scratch / rel).resolve()
    for _dest_rel, _src_rel, src, dest in copies:
        if target != dest and target.is_relative_to(dest):
            inner = target.relative_to(dest)
            if not any(part in COPY_EXCLUDED for part in inner.parts) and (src / inner).is_file():
                return True
    return False


def _refuse_arm(spec: Mapping, scratch: Path, out: Path, copies: list[tuple[str, str, Path, Path]]) -> None:
    """Refuse an ARM line the harness could not perform between turns.

    That is an ARM line without its block, an ARM line first, an arm path leaving its base, or an
    ``executable`` entry that nothing the case writes or copies creates.
    """
    # An ARM line and an arm block come as a pair, and ARM is never the first message (it would race
    # SessionStart) -- refused here, before any claude is launched, rather than mid-run (ticket 24).
    arm_lines = [i for i, m in enumerate(spec.get("messages") or []) if m == ARM_DIRECTIVE]
    if bool(arm_lines) != bool(spec.get("arm")):
        raise CaseRefused("VOID: a case needs both an `arm` block and an ARM message line, or neither")
    if arm_lines and arm_lines[0] == 0:
        raise CaseRefused("VOID: ARM must not be the first message; put a harmless turn before it")
    arm = spec.get("arm") or {}
    obs = (out / "obs").resolve()
    # ``{sid}`` and ``{live_pid}`` stay as written: neither expands to a path separator, so a path
    # that leaves its base does so whatever they become.
    for rel in [*(arm.get("files") or {}), *(arm.get("executable") or [])]:
        base, where, inner = scratch, "scratch", rel
        if rel.startswith("{obs}/"):
            base, where, inner = obs, "the observability directory", rel[len("{obs}/"):]
        if not (base / inner).resolve().is_relative_to(base):
            raise CaseRefused(f"VOID: arm path leaves {where}: {rel!r}")
    # ARM marks its executables between turns, after the session has started; one that nothing
    # creates would end the run there, so it is refused now.
    written = [*((spec.get("setup") or {}).get("scratch_files") or {}), *(arm.get("files") or {})]
    created = {os.path.normpath(rel) for rel in written}
    for rel in arm.get("executable") or []:
        if os.path.normpath(rel) not in created and not _copied(rel, scratch, copies):
            raise CaseRefused(
                f"VOID: arm.executable names {rel!r}, which no setup.scratch_files entry, arm.files "
                "entry or setup.copy_tree source file creates"
            )


def _refuse_kill(spec: Mapping, scratch: Path, out: Path) -> None:
    """Refuse a KILL line naming no server mode, or one whose observability directory is not the run's."""
    # Its mode must be one the launcher writes PID files for, and the observability directory must
    # be the run's own, or the file it kills could be a live peer's server. The match itself happens
    # between turns, when the server exists.
    for message in spec.get("messages") or []:
        if not message.startswith(KILL_DIRECTIVE):
            continue
        if message[len(KILL_DIRECTIVE):] not in KILL_MODES:
            raise CaseRefused(f"VOID: {message!r} names no server mode; use KILL:mcp or KILL:lsp")
        obs = spec["env"].get("IVY_OBSERVABILITY_DIR")
        owned = (out.resolve(), scratch)
        if obs and not any(Path(obs).resolve().is_relative_to(d) for d in owned):
            raise CaseRefused(
                f"VOID: a {message} line needs the run's own observability directory, in the run "
                f"directory or its scratch (the case sets IVY_OBSERVABILITY_DIR to {obs!r}), so the "
                "server it kills can only be this run's"
            )


def stage(case: Case, out: Path, *, roots: Roots | None = None) -> StagedCase:
    """Place a case under its run directory and refuse it now if it can be refused before launch.

    Nothing is created or written: the scratch path is computed, the copy plan is read from the
    source trees, and the plugin's manifest is read.

    Args:
        case: The loaded case.
        out: The run directory.
        roots: The outside directories; read now when left out.

    Returns:
        The staged case.

    Raises:
        CaseRefused: The case sets ``IVY_LSP_PID_DIR``; a ``setup.copy_tree`` entry cannot be
            copied; its ARM line and arm block do not pair, ARM comes first, an arm path
            leaves its base, or an ``arm.executable`` entry names a file nothing creates; a KILL
            line names no mode or an observability directory not the
            run's; the plugin's manifest cannot be read; or ``setup.manifest_keys`` is set and
            PyYAML cannot be imported.
    """
    roots = roots or Roots()
    spec = case.as_spec()
    scratch = scratch_dir(out, roots.temp)
    # Containment must redirect the TARGET of a sweep, not only its evidence. Two
    # cases once redirected the PID directory to scratch and ran with the live cwd:
    # ``cleanup/stale-pids.py``'s SessionStart orphan sweep then saw NO tracked
    # server and EVERY live server for the workspace as an orphan. It ended three
    # MCP servers on 2026-09-11 (``compact-sweep-scope-20260911-133144``) and five
    # on 2026-09-18 (``health-liveness-unknown-20260918-121814``). PID files now
    # live in Session folders, which every case's IVY_OBSERVABILITY_DIR redirects,
    # and the sweep's tracked set also reads the root's own Session folders, so a
    # live-cwd case sees the live servers as tracked. The PID-directory variable
    # is gone; a case that still sets it is refused, since it would redirect nothing.
    if "IVY_LSP_PID_DIR" in (spec.get("env") or {}):
        raise CaseRefused(
            "VOID: this case sets IVY_LSP_PID_DIR, which nothing reads any more: PID files "
            "live in the session's Session folder, under IVY_OBSERVABILITY_DIR. Remove it, "
            "and seed a PID file at {obs}/sessions/{sid}/ instead."
        )
    runtime_defaulted = expand_spec(spec, scratch, out)
    copy_tree = (spec.get("setup") or {}).get("copy_tree") or {}
    copies = plan_copies(copy_tree, scratch, repository_root(Path(roots.launch))) if copy_tree else []
    _refuse_arm(spec, scratch, out, copies)
    _refuse_kill(spec, scratch, out)
    name = plugin_name(Path(spec["plugin_dir"]))
    if (spec.get("setup") or {}).get("manifest_keys"):
        try:
            import yaml  # noqa: F401
        except ImportError as exc:
            raise CaseRefused("VOID: PyYAML is unavailable, so a requirements manifest cannot be read") from exc
    return StagedCase(
        case=case,
        out=out,
        scratch=scratch,
        cwd=spec["cwd"],
        env=MappingProxyType(dict(spec["env"])),
        prompt=spec.get("prompt"),
        messages=tuple(spec.get("messages") or ()),
        add_dirs=tuple(spec.get("add_dirs") or ()),
        copies=tuple(copies),
        plugin_name=name,
        run_dirs=(
            *((Path(spec["cwd"]),) if spec.get("case_cwd") else ()),
            *((scratch / "run",) if runtime_defaulted else ()),
        ),
    )
