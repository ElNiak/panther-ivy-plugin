"""AST + regex lint: hooks that persist state must cite a path in systemMessage.

Phase E of the workspace + observability-write discipline plan landed
2026-05-02. Catches future regressions where a new hook writes a file
(``json.dump`` / ``yaml.dump`` / ``write_text`` / ``open(... 'w'/'a' ...)``
/ ``append_journal_event`` / a write of a ``Statusline`` handle) but does
not surface where it wrote in its ``systemMessage``.

The discipline is one of three canonical templates documented in
``.claude/rules/output-style.md`` § "State-persistence message templates":

* T1: ``[ivy-<surface>] recorded N <thing>(s) to <path>``
* T2: ``[ivy-<surface>] <event> appended to journal at <path>``
* T3: ``[ivy-<surface>] <thing>: <new> (was: <prev>)``

Four exemption groups:

* **Library modules** (``hook_utils``, ``workflow_state``,
  ``statusline_cache``, ``style_utils``) are not invoked as hooks.
* **High-frequency observers** (``observability/observe.py``,
  ``lib/log_event.py``) fire on every Claude tool event;
  citing the JSONL path each time would flood the scrollback. The path
  is documented in their docstrings instead.
* **Internal-state writers** (``workspace/scope.py``) maintain ephemeral
  session-scratch files (inferred-scope tracker) that are not
  user-facing audit data. Its existing ``systemMessage`` serves a
  different purpose (scope decisions).
* **Claim-nothing writers** (``mcp/indexing-ready.py``) write this
  session's ``lsp`` Session section, which the statusline renders,
  but their lines claim no write by ruling (Statusline Repair ticket
  12; ``output-style.md``'s ``[ivy-ready]`` row): they carry only the
  write's ``rebuild_clause``, so the T1 template cannot apply. Their
  lines are pinned by ``TestIndexingReady`` in
  ``tests/test_statusline_write_outcome_hooks.py``.

Import aliases are resolved (hook-review ticket 31, 2026-09-22). Until then
a writer imported under another name was invisible to this lint, because it matched the
*called* name against the write names and never looked at what the alias
bound -- ``render/workflow-aware-annotation.py`` wrote the statusline overlay
on every ``.ivy`` edit and reported an orientation hint, and nothing here
went red. Resolving aliases exposed four further hooks the plan had not
predicted; they are the ratchet ``_KNOWN_UNCITED_WRITERS`` below, a backlog
snapshot with the same discipline as ``test_journal_integrity.py``'s
subprocess-env ratchet: a listed hook that starts citing its write must be
removed here (the test fails on a stale entry), and any hook not listed
fails outright.
"""

from __future__ import annotations

import ast
import pathlib
import re
from collections.abc import Iterable

import pytest

pytestmark = pytest.mark.unit

HOOKS_DIR = pathlib.Path(__file__).parents[1] / "hooks" / "scripts"

_NON_HOOK_LIBS = frozenset({
    "hook_utils",
    "workflow_state",
    "statusline_cache",
    "style_utils",
    "project_md_state",
})

_EXEMPT_HOOKS = frozenset({
    # High-frequency event observers — would flood scrollback.
    "observe",
    "log_event",
    # Claim-nothing writer — writes this session's `lsp` Session section,
    # which the bar renders, but its lines claim no write by ruling
    # (Statusline Repair ticket 12; output-style.md's [ivy-ready] row) and
    # carry only the write's rebuild clause, so un-exempting it would fail
    # the T1 lint. Its lines are pinned by TestIndexingReady in
    # test_statusline_write_outcome_hooks.py.
    "indexing-ready",
    # Internal-state writer — writes ephemeral session scratch, not a
    # user-facing audit trail. Its systemMessage serves an unrelated
    # purpose (scope decisions).
    "scope",
})

# Three canonical templates from output-style.md §"State-persistence
# message templates". A single matching emit_hook_output systemMessage
# satisfies the discipline for the whole hook.
_TEMPLATE_PATTERNS = (
    # T1: "recorded N <thing>(s) to <path>"
    re.compile(r"recorded\s+.+?\s+to\s+\S+", re.IGNORECASE),
    # T2: "<event> appended to journal at <path>"
    re.compile(r"appended\s+to\s+journal\s+at\s+\S+", re.IGNORECASE),
    # T3: "<thing>: <new> (was: <prev>)"
    re.compile(r":\s*\S+\s*\(was:\s*\S+\)", re.IGNORECASE),
    # T1-extended: "<descriptor>: <value>" — matches the SessionStart
    # banner shape "Env file: <path>" used by workspace/detect.py.
    # The descriptor word ("env file"/"wrote"/etc.) signals the intent
    # to cite a write target; the value after the colon is asserted at
    # runtime (the AST stringifier substitutes "<expr>" for f-string
    # placeholders, so a strict path-shape match would falsely fail).
    re.compile(
        r"\b(?:env\s+file|session\s+id|wrote|saved|file)\s*:\s*\S+",
        re.IGNORECASE,
    ),
)

# Method-name calls indicating a write. ``open`` is handled separately
# below because it needs argument inspection to distinguish read from
# write modes.
_WRITE_ATTR_NAMES = frozenset({
    "write_text",
    "append_journal_event",
    "append_record",  # lib.side_state: the only append-log writer (spec Q13)
    "mark_session_activity",  # touches the session-activity flag slot
})

_WRITE_BARE_NAMES = frozenset({
    "append_journal_event",
    "mark_session_activity",
})

# Hooks that write state without a T1/T2/T3 line, exposed when the lint
# started resolving import aliases (hook-review ticket 31). Keyed by the
# path relative to ``hooks/scripts``. A backlog snapshot, not a verdict
# that the write is fine: each entry is owed a citation by its family. Four
# entries when the ratchet was created; hook-review ticket 39 drained
# ``mcp/health.py``, ``mcp/indexing-wait.py`` and
# ``record/skill-invocation.py`` the same day. The one left calls
# ``mark_session_activity`` on every ``.ivy`` write and reports only its
# lint findings. The test fails on a stale entry so the set only shrinks.
_KNOWN_UNCITED_WRITERS = frozenset({
    "posttooluse/lint/ivy.py",
})


def _all_hook_scripts() -> Iterable[pathlib.Path]:
    """Yield every hook script under HOOKS_DIR (excluding libs and exempts).

    Recurses into ``observability/`` so the exempt names there are
    matched explicitly rather than being skipped by directory.
    """
    yield from (
        p
        for p in HOOKS_DIR.rglob("*.py")
        if p.stem not in _NON_HOOK_LIBS
        and p.stem not in _EXEMPT_HOOKS
        and "__pycache__" not in p.parts
        and "lib" not in p.parts
    )


def _open_arg_is_write_mode(node: ast.Call) -> bool:
    """Return True when ``open(...)`` has a ``'w'`` or ``'a'`` mode arg."""
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            if "w" in arg.value or "a" in arg.value:
                return True
    for kw in node.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
            if isinstance(kw.value.value, str):
                if "w" in kw.value.value or "a" in kw.value.value:
                    return True
    return False


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    """Map each locally bound import name to the name it imports.

    ``from lib.workflow_state import append_journal_event as _journal`` binds
    ``_journal``; a call through that name is a call to
    ``append_journal_event`` and is matched as one. A plain
    import maps to itself, so the lookup below never needs a fallback.
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                aliases[bound] = alias.name.split(".")[-1]
    return aliases


def _is_handle(node: ast.AST | None, aliases: dict[str, str]) -> bool:
    """True for a ``Statusline(...)`` call, under whatever name it was imported."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr == "Statusline"
    return isinstance(func, ast.Name) and aliases.get(func.id, func.id) == "Statusline"


def _is_annotated_handle(annotation: ast.AST | None, aliases: dict[str, str]) -> bool:
    """True for an annotation that names ``Statusline``, alone or in a union."""
    return annotation is not None and any(
        (isinstance(part, ast.Attribute) and part.attr == "Statusline")
        or (
            isinstance(part, ast.Name) and aliases.get(part.id, part.id) == "Statusline"
        )
        for part in ast.walk(annotation)
    )


def _handle_names(tree: ast.AST, aliases: dict[str, str]) -> set[str]:
    """The names bound to a statusline handle anywhere in the module.

    A name counts when a handle is assigned to it, or when its annotation, a parameter's
    included, names ``Statusline``. A handle kept in an attribute or a container, or handed to
    a parameter without an annotation, is not followed.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_handle(node.value, aliases):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if _is_handle(node.value, aliases) or _is_annotated_handle(
                node.annotation, aliases
            ):
                names.add(node.target.id)
        elif isinstance(node, ast.arg) and _is_annotated_handle(
            node.annotation, aliases
        ):
            names.add(node.arg)
    return names


def _writes_state_lines(tree: ast.AST) -> list[int]:
    """Return line numbers where the AST persists state (any write marker)."""
    aliases = _import_aliases(tree)
    handles = _handle_names(tree, aliases)
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # Attribute calls: x.write_text(), x.append_journal_event(), json.dump(), etc.
        if isinstance(func, ast.Attribute):
            attr = func.attr
            if attr in _WRITE_ATTR_NAMES:
                lines.append(node.lineno)
            # ``write`` is too common a name to count without its receiver.
            elif attr == "write" and (
                _is_handle(func.value, aliases)
                or (isinstance(func.value, ast.Name) and func.value.id in handles)
            ):
                lines.append(node.lineno)
            elif attr == "dump" and isinstance(func.value, ast.Name) and func.value.id in ("json", "yaml"):
                lines.append(node.lineno)
            elif attr == "open" and _open_arg_is_write_mode(node):
                lines.append(node.lineno)
        # Bare names: append_journal_event(), open(... 'w' ...),
        # resolved through the module's import aliases first.
        elif isinstance(func, ast.Name):
            name = aliases.get(func.id, func.id)
            if name in _WRITE_BARE_NAMES:
                lines.append(node.lineno)
            elif func.id == "open" and _open_arg_is_write_mode(node):
                lines.append(node.lineno)
    return lines


def _collect_string_assignments(tree: ast.AST) -> dict[str, str]:
    """Map variable names to their stringified values for simple ``Assign`` nodes.

    Lets the lint follow patterns like::

        journal_suffix = (
            f"appended to journal at {path}" if ctx is not None else ""
        )
        emit_hook_output(..., system_message=f"... {journal_suffix}")

    which would otherwise miss because the literal ``appended to journal
    at`` lives in the variable definition, not in the emit call site.

    The map is module-level (last assignment wins). For ``IfExp`` values
    both branches' stringified text are concatenated — the lint only
    needs *one* branch to match a template, so a conditional assignment
    with the citation in the truthy branch satisfies the discipline.
    """
    assignments: dict[str, str] = {}
    # Walk Assigns in source order so a downstream assignment that
    # interpolates an earlier one (``status_line = f"...{env_suffix}..."``)
    # can resolve the dependency. Pass the in-progress map to
    # ``_stringify`` so each assignment sees the values bound above it.
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                value = _stringify(node.value, assignments)
                if value is not None:
                    assignments[target.id] = value
    return assignments


def _stringify(
    node: ast.AST | None, names: dict[str, str] | None = None
) -> str | None:
    """Best-effort conversion of an AST string-ish node to literal-text.

    Handles plain string literals, f-strings (placeholders rendered as
    ``<expr>`` unless ``names`` resolves the referenced variable),
    string concatenation via ``+``, and ``IfExp`` (joins both branches
    so a conditional citation in either side satisfies the lint).
    Returns ``None`` when the value is not a recognisable static-text
    expression.
    """
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                inner = _stringify(v.value, names)
                parts.append(inner if inner is not None else "<expr>")
            else:
                parts.append("<expr>")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _stringify(node.left, names) or ""
        right = _stringify(node.right, names) or ""
        return left + right
    if isinstance(node, ast.IfExp):
        body = _stringify(node.body, names) or ""
        orelse = _stringify(node.orelse, names) or ""
        return body + " " + orelse
    if isinstance(node, ast.Name) and names is not None:
        return names.get(node.id)
    return None


def _system_message_text(
    call: ast.Call, names: dict[str, str] | None = None
) -> str | None:
    """Return the systemMessage text passed to an emit_hook_output call."""
    for kw in call.keywords:
        if kw.arg == "system_message":
            return _stringify(kw.value, names)
    if len(call.args) >= 2:
        return _stringify(call.args[1], names)
    return None


def _matches_any_template(text: str) -> bool:
    return any(pat.search(text) for pat in _TEMPLATE_PATTERNS)


def test_writing_hooks_cite_path_in_system_message() -> None:
    """Every hook that persists state must emit at least one
    systemMessage following T1/T2/T3 from output-style.md.
    """
    failures: list[str] = []
    failing: set[str] = set()
    for path in _all_hook_scripts():
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError as exc:
            pytest.fail(f"{path.relative_to(HOOKS_DIR)}: {exc}")

        write_lines = _writes_state_lines(tree)
        if not write_lines:
            continue

        names = _collect_string_assignments(tree)
        msg_values: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "emit_hook_output":
                    msg = _system_message_text(node, names)
                    if msg is not None:
                        msg_values.append(msg)

        if not any(_matches_any_template(m) for m in msg_values):
            rel = path.relative_to(HOOKS_DIR)
            unique_lines = sorted(set(write_lines))
            failing.add(rel.as_posix())
            if rel.as_posix() in _KNOWN_UNCITED_WRITERS:
                continue
            failures.append(
                f"{rel}: writes state at line(s) "
                f"{','.join(str(n) for n in unique_lines)} but no "
                f"emit_hook_output systemMessage matches T1/T2/T3."
            )

    stale = sorted(_KNOWN_UNCITED_WRITERS - failing)
    assert not stale, (
        "These hooks now cite their writes; remove them from "
        f"_KNOWN_UNCITED_WRITERS so the backlog only shrinks: {stale}"
    )
    assert not failures, (
        "Hooks failing the observability-write discipline:\n  "
        + "\n  ".join(failures)
        + "\n\nApply one of the three templates from "
        + "'.claude/rules/output-style.md' § "
        + "'State-persistence message templates (T1 / T2 / T3)':"
        + "\n  T1: '[ivy-<surface>] recorded N <thing>(s) to <path>'"
        + "\n  T2: '[ivy-<surface>] <event> appended to journal at <path>'"
        + "\n  T3: '[ivy-<surface>] <thing>: <new> (was: <prev>)'"
        + "\n\nIf the hook persists internal session-scratch state that "
        + "is not user-relevant audit data, add it to _EXEMPT_HOOKS in "
        + "this lint with a comment explaining why."
    )


@pytest.mark.parametrize(
    "source",
    [
        "Statusline(sid).write({'mcp': data})",
        "bar = Statusline(sid, group)\nbar.write({'workflow': data})",
        "from lib.statusline_cache import Statusline as Bar\nBar(sid).write({'lsp': {}})",
        "statusline_cache.Statusline(sid).write({'lsp': {}})",
        "bar: Statusline = Statusline(sid)\nbar.write({'mcp': data})",
        "def main(bar: Statusline):\n    bar.write({'mcp': data})",
        "def main(*, bar: Statusline | None = None):\n    bar.write({'mcp': data})",
    ],
)
def test_a_write_through_the_statusline_handle_counts_as_one(source: str) -> None:
    """However the handle is named, annotated or handed over, and under whatever import."""
    assert _writes_state_lines(ast.parse(source)) == [len(source.splitlines())]


def test_a_write_of_another_object_and_a_read_count_as_none() -> None:
    """``write`` alone says nothing: a stream has one too."""
    source = "sys.stderr.write('x')\nbar = Statusline(sid)\nbar.read('mcp')"
    assert _writes_state_lines(ast.parse(source)) == []
