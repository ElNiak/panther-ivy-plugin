#!/usr/bin/env python3
"""Static self-check of the hooks tree: do the registered scripts still import?

Hook-review map #11: the mechanism was ruled by ticket 09 (2026-09-21) and
landed by ticket 10.

Hook scripts are fresh ``python3`` processes that execute whatever bytes are on
disk at the instant their event fires, and ``run_hook_main`` exits 0 on a crash
-- so a hook that died mid-edit is indistinguishable from one that had nothing
to say. All three crashes measured in the live tree were ``NameError``s raised
in the window between two saves, 3-17 min before the commit that reconciled the
name. This module is the static check that closes that window: import every
script ``hooks.json`` registers, run ``pyflakes`` over ``hooks/scripts``, and
report import failures and undefined names.

The finding set is deliberately narrow, because a checker that cries about
style teaches its reader to skip the line that matters. An unused import is not
a crash and is not a finding. ``pyflakes`` itself is hard-required and its
absence IS a finding: a check that silently stops checking is worse than no
check at all.

Two callers, both of which import this module lazily and always exit 0 -- a
crashed gate keeps failing open, which is the ruled behaviour:

* ``session/start/check-hook-paths.py`` -- every SessionStart;
* ``posttooluse/lint/tree-check.py`` -- the editing session.

Both run under one budget, :data:`BUDGET_S` (6 s), held here and read by
:func:`check_tree` when it runs; neither caller keeps a copy. It must stay well
under each caller's registered ``timeout`` (10 s for both): a hook cannot
report its own timeout (neither stdout nor stderr of a SIGTERMed hook reaches
anyone), so an over-running check would be invisible rather than loud. A check
the budget cuts short is told to the user and to the model alike.
"""

from __future__ import annotations

import ast
import importlib.util
import itertools
import json
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

_CLAUDE_PLUGIN_ROOT_TOKEN = "${CLAUDE_PLUGIN_ROOT}/"

# Unique throwaway module names, so two ``check_tree`` calls in one process
# cannot collide in ``sys.modules``.
_MODULE_SEQ = itertools.count()

#: Every value ``Finding.kind`` can take. ``pyflakes_missing`` is a finding and
#: not an exception by ruling -- see the module docstring.
FINDING_KINDS = (
    "manifest_error",
    "missing_path",
    "import_error",
    "syntax_error",
    "undefined_name",
    "pyflakes_missing",
)

#: The check's wall-clock budget in seconds, for both callers. Each caller's
#: ``hooks.json`` registration leaves at least 4 s above it, for the interpreter
#: start, the library import and the path check under a session start's load.
BUDGET_S = 6.0


@dataclass
class Finding:
    """One reason the hooks tree will crash on its next event.

    Attributes:
        script_rel: Path of the offending file relative to the plugin root,
            with forward slashes (e.g. ``hooks/scripts/probe/ghost.py``).
        kind: One of :data:`FINDING_KINDS`.
        detail: Short human-readable cause, capped at 160 characters.
        line: 1-based line number when the cause has one, else ``None``.
    """

    script_rel: str
    kind: str
    detail: str
    line: int | None = None


@dataclass
class TreeReport:
    """The outcome of one :func:`check_tree` run.

    Attributes:
        ok: True iff ``findings`` is empty. A skipped run with nothing found
            is ``ok`` -- ``skipped_reason`` is what says the check is partial.
        findings: Every :class:`Finding`, in discovery order.
        scripts_checked: Registered ``.py`` scripts imported or attempted.
        files_flaked: Files under ``hooks/scripts`` handed to ``pyflakes``.
        elapsed_s: Wall-clock seconds the run took.
        skipped_reason: Why the run stopped early, or ``None`` if it completed.
    """

    ok: bool
    findings: list[Finding] = field(default_factory=list)
    scripts_checked: int = 0
    files_flaked: int = 0
    elapsed_s: float = 0.0
    skipped_reason: str | None = None


def extract_script_paths(hooks_json: dict) -> list[str]:
    """Yield each ``${CLAUDE_PLUGIN_ROOT}/...`` script path in hooks.json.

    The ``command`` strings in ``hooks.json`` follow the format
    ``<interpreter> ${CLAUDE_PLUGIN_ROOT}/<rel> [args...]``. The command is
    parsed **as argv**, with ``shlex``, and the first argument beginning with
    the token is the script; a command that references no plugin-root path is
    skipped.

    It used to split the raw string on the token and take the first
    whitespace-separated word of the remainder, which cut a registered path at
    its first space: ``"${CLAUDE_PLUGIN_ROOT}/hooks/scripts/a b.py"`` yielded
    ``hooks/scripts/a``. That path does not exist, so the real script was
    never imported or flaked while a phantom one was reported missing. The
    shell that runs these commands parses them as argv, and so does this.

    An unbalanced quote makes ``shlex`` raise; the fallback is the old
    whitespace split, so a manifest this cannot tokenise degrades to the
    previous behaviour rather than to nothing.

    Duplicates are preserved: one script registered under three events is
    three command paths, and ``check-hook-paths.py`` reports a count of
    *commands* verified. That count is deliberate and matches ``CONTEXT.md``'s
    definition of a registration -- one command entry inside a ``hooks[]``
    array.

    Args:
        hooks_json: The parsed ``hooks/hooks.json`` mapping.

    Returns:
        Plugin-root-relative paths, in manifest order, duplicates included.
    """
    paths: list[str] = []
    for entries in hooks_json.get("hooks", {}).values():
        for entry in entries:
            for hook in entry.get("hooks", []):
                command = hook.get("command", "")
                if _CLAUDE_PLUGIN_ROOT_TOKEN not in command:
                    continue
                try:
                    argv = shlex.split(command)
                except ValueError:
                    argv = command.split()
                for arg in argv:
                    if arg.startswith(_CLAUDE_PLUGIN_ROOT_TOKEN):
                        paths.append(arg[len(_CLAUDE_PLUGIN_ROOT_TOKEN) :])
                        break
    return paths


def _import_script(path: Path, script_rel: str) -> Finding | None:
    """Import one hook script under a throwaway module name.

    Scripts guard their ``run_hook_main`` call behind ``__main__``, so an
    import executes module-level code only -- measured side-effect-free across
    the registered tree on 2026-09-21.

    Args:
        path: Absolute path to the script.
        script_rel: Its plugin-root-relative path, used in any finding.

    Returns:
        A ``syntax_error`` or ``import_error`` :class:`Finding`, or ``None``
        when the module imported cleanly.
    """
    module_name = f"_ivy_tree_check_{next(_MODULE_SEQ)}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        return Finding(script_rel, "import_error", "no import spec for this path")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except SyntaxError as exc:
        return Finding(
            script_rel, "syntax_error", f"SyntaxError: {exc.msg}"[:160], exc.lineno
        )
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # noqa: BLE001 - any import failure is a finding
        return Finding(script_rel, "import_error", f"{type(exc).__name__}: {exc}"[:160])
    finally:
        sys.modules.pop(module_name, None)
    return None


def check_tree(plugin_root: Path | str, *, budget_s: float | None = None) -> TreeReport:
    """Import every registered hook script and flake the whole scripts tree.

    Stages, each of which checks the budget before it starts and (for the two
    loops) before every item: parse ``hooks/hooks.json``; resolve every
    registered ``.py``; import ``pyflakes``; import each existing script;
    ``pyflakes`` every ``hooks/scripts/**/*.py``.

    ``pyflakes`` is imported *inside* this function on purpose. It is the only
    non-stdlib dependency the hooks tree has, and a module-level import would
    make its absence an ``ImportError`` at load time rather than the
    ``pyflakes_missing`` finding the ruling calls for.

    ``sys.path`` (with ``<root>/hooks/scripts`` prepended so ``from lib...``
    resolves) and ``sys.argv`` (set to ``["tree-check"]`` so an argparse-using
    script cannot read this process's arguments) are both restored afterwards.

    Args:
        plugin_root: Plugin root -- the directory containing ``hooks/``.
        budget_s: Wall-clock ceiling; :data:`BUDGET_S` if omitted, read when
            the call runs. On exhaustion the run returns what it found so far
            with ``skipped_reason`` set, never an exception.

    Returns:
        A :class:`TreeReport`. ``ok`` is True iff nothing was found.
    """
    root = Path(plugin_root)
    budget = BUDGET_S if budget_s is None else budget_s
    started = time.perf_counter()
    findings: list[Finding] = []
    counts = {"scripts": 0, "flaked": 0}
    state: dict[str, str | None] = {"skipped": None}

    def over_budget(stage: str) -> bool:
        if time.perf_counter() - started >= budget:
            state["skipped"] = f"budget {budget:g} s exceeded after {stage}"
            return True
        return False

    def result() -> TreeReport:
        return TreeReport(
            ok=not findings,
            findings=findings,
            scripts_checked=counts["scripts"],
            files_flaked=counts["flaked"],
            elapsed_s=time.perf_counter() - started,
            skipped_reason=state["skipped"],
        )

    if over_budget("start"):
        return result()

    manifest = root / "hooks" / "hooks.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        findings.append(
            Finding(
                "hooks/hooks.json",
                "manifest_error",
                f"{type(exc).__name__}: {exc}"[:160],
            )
        )
        return result()
    if over_budget("reading hooks.json"):
        return result()

    registered: list[str] = []
    for rel in extract_script_paths(data):
        if rel.endswith(".py") and rel not in registered:
            registered.append(rel)

    existing: list[str] = []
    for rel in registered:
        if (root / rel).is_file():
            existing.append(rel)
        else:
            findings.append(
                Finding(rel, "missing_path", "registered in hooks.json, absent on disk")
            )
    if over_budget("resolving registered paths"):
        return result()

    try:
        from pyflakes import checker as pyflakes_checker
        from pyflakes import messages as pyflakes_messages
    except ImportError as exc:
        pyflakes_checker = None
        pyflakes_messages = None
        findings.append(
            Finding(
                "hooks/scripts",
                "pyflakes_missing",
                f"pyflakes is required by this check and did not import: {exc}"[:160],
            )
        )

    syntax_broken: set[str] = set()
    saved_path = sys.path[:]
    saved_argv = sys.argv[:]
    try:
        sys.path.insert(0, str(root / "hooks" / "scripts"))
        sys.argv = ["tree-check"]
        for rel in existing:
            if over_budget("importing registered scripts"):
                return result()
            counts["scripts"] += 1
            finding = _import_script(root / rel, rel)
            if finding is not None:
                findings.append(finding)
                if finding.kind == "syntax_error":
                    syntax_broken.add(rel)
    finally:
        sys.path[:] = saved_path
        sys.argv = saved_argv

    if pyflakes_checker is None or pyflakes_messages is None:
        return result()

    undefined_classes = (
        pyflakes_messages.UndefinedName,
        pyflakes_messages.UndefinedLocal,
        pyflakes_messages.UndefinedExport,
    )
    for path in sorted((root / "hooks" / "scripts").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if over_budget("running pyflakes"):
            return result()
        rel = path.relative_to(root).as_posix()
        counts["flaked"] += 1
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            # The import stage already reported this file if it is registered;
            # one broken file is one finding, whichever stage saw it first.
            if rel not in syntax_broken:
                syntax_broken.add(rel)
                findings.append(
                    Finding(
                        rel, "syntax_error", f"SyntaxError: {exc.msg}"[:160], exc.lineno
                    )
                )
            continue
        except OSError as exc:
            findings.append(
                Finding(rel, "import_error", f"{type(exc).__name__}: {exc}"[:160])
            )
            continue
        for message in pyflakes_checker.Checker(tree, filename=str(path)).messages:
            if not isinstance(message, undefined_classes):
                continue
            name = message.message_args[0] if message.message_args else "?"
            findings.append(
                Finding(
                    rel, "undefined_name", f"undefined name '{name}'", message.lineno
                )
            )

    return result()


def end_row_summary(report: TreeReport, *, path_count: int | None = None) -> str:
    """The check's one-line summary for a caller's outcome-record end row.

    Counts plus script names only: the full diagnostic stays in the user's
    line, and the record's writer caps the row's ``detail`` at 200 B, so a long
    broken list is cut rather than the row lost.

    Args:
        report: The report to summarise.
        path_count: How many ``hooks.json`` command paths the caller verified,
            when it verified any: the SessionStart caller does, the PostToolUse
            caller does not.

    Returns:
        ``"<N> paths; <M> import; 0 undefined"`` on a clean tree, without the
        paths count when ``path_count`` is None; ``"skipped: <reason>"`` when
        the budget cut the check short with nothing found; otherwise ``"BROKEN
        <n>: <basename>, ..."`` naming each script with a finding once, followed
        by ``"; skipped: <reason>"`` when the check did not finish.
    """
    if report.findings:
        names = sorted({Path(f.script_rel).name for f in report.findings})
        summary = f"BROKEN {len(names)}: {', '.join(names)}"
        if report.skipped_reason:
            summary += f"; skipped: {report.skipped_reason}"
        return summary
    if report.skipped_reason:
        return f"skipped: {report.skipped_reason}"
    counts = f"{report.scripts_checked} import; 0 undefined"
    if path_count is None:
        return counts
    return f"{path_count} paths; {counts}"


def _unfinished_clause(report: TreeReport) -> str:
    """The tail a broken user line carries when the budget cut the check short."""
    if not report.skipped_reason:
        return ""
    return f"; check did not finish ({report.skipped_reason})"


def _unfinished_sentence(report: TreeReport) -> str:
    """The model's sentence for a check the budget cut short."""
    return f"The hooks tree check did not finish: {report.skipped_reason}."


def _finding_phrases(report: TreeReport) -> list[str]:
    """Render each finding as ``<rel> -- <detail> (line N)`` for one line."""
    phrases: list[str] = []
    for finding in report.findings:
        tail = f" (line {finding.line})" if finding.line else ""
        phrases.append(f"{finding.script_rel} — {finding.detail}{tail}")
    return phrases


def one_line(report: TreeReport) -> str:
    """Render ``report`` as the single ``systemMessage`` line the user sees.

    Three shapes: a skipped run with nothing found says so and names the
    budget; a broken tree lists every finding behind ``[ivy-tree] BROKEN (N):``,
    ending ``; check did not finish (<reason>)`` when the budget cut the check
    short after it found them; a clean tree returns ``[ivy-tree] tree ok``,
    which callers normally fold into their own ``[ivy-noop]`` line rather than
    emitting.

    Args:
        report: The report to render.

    Returns:
        One line, no trailing newline.
    """
    if not report.findings:
        if report.skipped_reason:
            return f"[ivy-tree] check skipped ({report.skipped_reason})"
        return "[ivy-tree] tree ok"
    body = "; ".join(_finding_phrases(report))
    return f"[ivy-tree] BROKEN ({len(report.findings)}): {body}{_unfinished_clause(report)}"


#: What may be said of a broken script the triggering call did not edit. The
#: check re-examines the whole tree against no pre-edit baseline, so it cannot
#: know who broke a script; hook-review ticket 24 measured a read-only ``grep``
#: being told to repair a peer's in-flight break (ruled by ticket 44).
_NOT_PROVEN = (
    "may predate this call, follow from it, or be another session's in-flight edit"
)


def trigger_phrase(edited: str) -> str:
    """Name the tool call a check ran after as its trigger, never its cause.

    Args:
        edited: What the call touched: a plugin-root-relative path, or a
            backticked summary of a Bash command
            (``posttooluse/lint/tree-check.py``'s ``_edited_target``).

    Returns:
        ``after `<cmd>``` for a command, ``after your edit to <path>`` for a
        file.
    """
    if edited.startswith("`"):
        return f"after {edited}"
    return f"after your edit to {edited}"


def for_user(report: TreeReport, *, edited: str) -> str:
    """Render a broken ``report`` as the editing session's ``systemMessage`` line.

    The edited path is named as the edit only when a broken script IS that
    file; every other broken script carries :data:`_NOT_PROVEN`. A Bash command
    never matches a script path, so after a command no script is claimed as
    edited. A check the budget cut short ends ``; check did not finish
    (<reason>)``.

    Args:
        report: A report with findings.
        edited: What the call touched, as for :func:`trigger_phrase`.

    Returns:
        One ``[ivy-tree]`` line, no trailing newline.
    """
    broken = {finding.script_rel for finding in report.findings}
    others = broken - {edited}
    if edited in broken:
        note = f"{edited} is the file this call edited"
        if others:
            note += f"; the other {len(others)} {_NOT_PROVEN}"
    elif edited.startswith("`"):
        note = f"each {_NOT_PROVEN}"
    else:
        note = f"none is the file this call edited; each {_NOT_PROVEN}"
    listing = "; ".join(_finding_phrases(report))
    return (
        f"[ivy-tree] {len(broken)} script(s) broken {trigger_phrase(edited)}: "
        f"{listing} -- {note}{_unfinished_clause(report)}"
    )


def _bullets(findings: list[Finding]) -> list[str]:
    """One ``- <rel>: <detail> (line N)`` line per finding."""
    lines: list[str] = []
    for finding in findings:
        tail = f" (line {finding.line})" if finding.line else ""
        lines.append(f"- {finding.script_rel}: {finding.detail}{tail}")
    return lines


def for_model(report: TreeReport, *, edited: str | None = None) -> str:
    """Render ``report`` as the ``additionalContext`` block the model reads.

    The user gets :func:`one_line` (or :func:`for_user`); the model gets this.
    Both are written, because the user is who repairs the tree and the model is
    who must stop trusting the gates until they do. A check the budget cut short
    says so, after any findings it had made.

    Args:
        report: The report to render.
        edited: What the caller's session just touched, when there is one,
            as for :func:`trigger_phrase`. It is named as the trigger only: a
            broken script that IS the edited file gets a repair instruction,
            and any other is said to be of unproven origin, to be repaired
            only if this session changed it. The SessionStart caller passes
            nothing and keeps the plain listing.

    Returns:
        A plain-text block, no markdown.
    """
    if not report.findings:
        if report.skipped_reason:
            return _unfinished_sentence(report)
        return "The hooks tree check found nothing to report."

    lines: list[str] = []
    if edited:
        own = [f for f in report.findings if f.script_rel == edited]
        others = [f for f in report.findings if f.script_rel != edited]
        lines.append(
            f"The hooks tree check ran {trigger_phrase(edited)} and found scripts "
            "that do not load. It re-checks the whole tree with no pre-edit "
            "baseline, so that call is only the trigger, not a proven cause."
        )
        if own:
            lines.append(
                "The file this call edited is broken; repair it before continuing:"
            )
            lines.extend(_bullets(own))
        if others:
            lines.append("Other broken scripts:" if own else "Broken scripts:")
            lines.extend(_bullets(others))
            lines.append(
                f"Each of these {_NOT_PROVEN}. Repair only a file this session "
                "changed; for any other, tell the user and do not edit it, since "
                "another session may be landing it."
            )
    else:
        lines.append("These hook scripts do not load:")
        lines.extend(_bullets(report.findings))
    if report.skipped_reason:
        lines.append(_unfinished_sentence(report))
    lines.append("")
    lines.append(
        "These hooks will crash on their events this session; the gates among "
        "them fail open (the tool call is allowed)."
    )
    return "\n".join(lines)
