"""AST-based detector for silent broad ``except`` handlers.

**Origin.** A port of ivy-lsp's ``tests/_silent_handlers.py``, taken from
ivy-lsp's committed HEAD (``de5b46d``), not from a working tree a peer was
editing. It is here because Engine Landing 22's plan-time ruling P3 (the
user's, against the recommendation) extends the rule below to the plugin
Python files that landing edits by hand. The definitions are ivy-lsp's,
unchanged; the one addition is the hooks' WARNING channel (below).

Ticket 16 ruling 1 (map #14): whenever a task touches a file, every *silent*
broad ``except`` in that file must become a WARNING-or-above log call or a
re-raise, and the task's tests must assert that none remain.

Definitions (verbatim from the ruling):

- **broad** = a bare ``except:``, ``except Exception``, or
  ``except BaseException``, alone or within a tuple of caught types.
- **silent** = the handler body neither logs at WARNING level or above nor
  raises: a ``pass``, a bare ``continue``/``return``, or a silent fallback
  all count as silent.
- **DEBUG-only handlers are not "silent" for this rule and stay** — a
  handler that logs at DEBUG level (and does nothing else) is deliberately
  exempted, even though it does not meet the "logs at WARNING+" bar on its
  own.

**The plugin's addition: ``push_warning`` is WARNING or above.** A hook cannot
log to stderr (the runtime shows stderr only on a non-zero exit, and a hook
always exits 0), so its WARNING-level channel is
``lib/hook_utils/io.py::push_warning``, which ``emit_hook_output`` drains onto
the line the user sees as ``WARN: ...``. Hooks call it by its bare name, an
``ast.Name``, which ivy-lsp's attribute-only logger match never sees, so this
port counts the bare-name call ``push_warning(...)`` as a WARNING-or-above log.
Only that name: any other bare call (``print``, ``emit_noop``) saves nothing.

This module is a reusable check. ``tests/test_silent_handlers.py`` holds every
harness file to it through ``broad_handler_sites_in_source``, which gives each
broad handler its enclosing function and its ordinal among that function's
broad handlers, so a set of named handlers survives edits that only move lines.
``find_silent_broad_handlers`` keeps ivy-lsp's file-level entry, for a one-off
check of a single file.
"""

from __future__ import annotations

import ast
from typing import Dict, List, NamedTuple, Tuple

_BROAD_NAMES = {"Exception", "BaseException"}
_WARNING_PLUS_METHODS = {"warning", "error", "exception", "critical"}
_LOGGING_LEVEL_NAMES_WARNING_PLUS = {"WARNING", "ERROR", "CRITICAL", "FATAL"}
_DEBUG_LEVEL_VALUE = 10  # logging.DEBUG
#: The hooks' WARNING-level channel, called by its bare name (see the module
#: docstring). The plugin port's one addition to ivy-lsp's definitions.
_WARNING_PLUS_BARE_CALLS = {"push_warning"}


def _handler_type_names(handler: ast.ExceptHandler) -> List[str]:
    """Return the dotted/simple names of every type an ``except`` clause catches."""
    if handler.type is None:
        return []
    nodes = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    names = []
    for node in nodes:
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
    return names


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    """Return True for a bare ``except:`` or one catching Exception/BaseException."""
    if handler.type is None:
        return True
    return any(name in _BROAD_NAMES for name in _handler_type_names(handler))


def _log_call_level(call: ast.Call) -> str | None:
    """Return "warning_plus", "debug", or None for a logging-shaped call.

    Only these two levels are meaningful to the silent-handler check: a
    WARNING+ log makes a handler not-silent outright, and DEBUG is the one
    level the ruling exempts even when nothing else saves the handler.
    Every other level -- INFO chief among them -- must behave exactly like
    "no log at all": recognized here as neither, so it does not by itself
    save a handler from being flagged silent. A dynamic (non-literal,
    non-``logging.LEVEL``-attribute) level this check cannot resolve is
    likewise treated as not logging at all. The plugin port adds one bare-name
    call, ``push_warning(...)``, the hooks' WARNING channel.
    """
    func = call.func
    if isinstance(func, ast.Name) and func.id in _WARNING_PLUS_BARE_CALLS:
        return "warning_plus"
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr in _WARNING_PLUS_METHODS:
        return "warning_plus"
    if func.attr == "debug":
        return "debug"
    if func.attr == "log" and call.args:
        first = call.args[0]
        if isinstance(first, ast.Attribute):
            if first.attr in _LOGGING_LEVEL_NAMES_WARNING_PLUS:
                return "warning_plus"
            if first.attr == "DEBUG":
                return "debug"
        elif isinstance(first, ast.Constant) and isinstance(first.value, int):
            if first.value >= 30:
                return "warning_plus"
            if first.value == _DEBUG_LEVEL_VALUE:
                return "debug"
    return None


class _HandlerBodyVisitor(ast.NodeVisitor):
    """Walks a handler body for logging calls and raises.

    It does not descend into nested function/class definitions: their bodies
    are not part of *this* handler's control flow.
    """

    def __init__(self) -> None:
        self.logs_warning_plus = False
        self.logs_debug = False
        self.raises = False

    def visit_Call(self, node: ast.Call) -> None:
        level = _log_call_level(node)
        if level == "warning_plus":
            self.logs_warning_plus = True
        elif level == "debug":
            self.logs_debug = True
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self.raises = True
        self.generic_visit(node)

    def visit_FunctionDef(
        self, node: ast.FunctionDef
    ) -> None:  # pragma: no cover - defensive
        pass

    def visit_AsyncFunctionDef(
        self, node: ast.AsyncFunctionDef
    ) -> None:  # pragma: no cover
        pass

    def visit_ClassDef(
        self, node: ast.ClassDef
    ) -> None:  # pragma: no cover - defensive
        pass


def _handler_reason_if_silent(handler: ast.ExceptHandler) -> str | None:
    """Return a reason string if *handler* is silent, else None."""
    visitor = _HandlerBodyVisitor()
    for stmt in handler.body:
        visitor.visit(stmt)
    if visitor.raises or visitor.logs_warning_plus:
        return None
    if visitor.logs_debug:
        return None  # DEBUG-only handler — exempted by the ruling.
    type_desc = (
        "bare except"
        if handler.type is None
        else "/".join(_handler_type_names(handler))
    )
    return f"silent broad handler ({type_desc}): neither logs WARNING+ nor raises"


def find_silent_broad_handlers(path: str) -> List[Tuple[int, str]]:
    """Find silent broad ``except`` handlers in a Python source file.

    Args:
        path: Path to the ``.py`` file to scan.

    Returns:
        A list of ``(lineno, reason)`` pairs, one per silent broad handler
        found, empty when the file has none.
    """
    with open(path, "r") as fh:
        source = fh.read()
    return find_silent_broad_handlers_in_source(source, filename=path)


def find_silent_broad_handlers_in_source(
    source: str, filename: str = "<string>"
) -> List[Tuple[int, str]]:
    """Same as :func:`find_silent_broad_handlers` but on an in-memory source string.

    Args:
        source: Python source text to scan.
        filename: Name attached to AST parse errors, for diagnostics only.

    Returns:
        A list of ``(lineno, reason)`` pairs, one per silent broad handler.
    """
    tree = ast.parse(source, filename=filename)
    findings: List[Tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and _is_broad_handler(node):
            reason = _handler_reason_if_silent(node)
            if reason is not None:
                findings.append((node.lineno, reason))
    return findings


class HandlerSite(NamedTuple):
    """One broad handler, located by the function that holds it rather than by line.

    A line moves whenever code above it changes; the function and the handler's
    place among that function's broad handlers do not.
    """

    #: The dotted names of the enclosing ``def`` and ``class`` statements,
    #: innermost last (``Recorder.end``, ``outer.inner``), or ``<module>``.
    function: str
    #: The handler's position, from 1, among the broad handlers of ``function``
    #: in source order, silent or not, so a handler that starts to warn does
    #: not renumber the ones after it.
    ordinal: int
    line: int
    silent: bool


class _ScopeWalker(ast.NodeVisitor):
    """Collects every broad handler with the qualified name of its scope."""

    def __init__(self) -> None:
        self.scope: List[str] = []
        self.found: List[Tuple[str, int, int, bool]] = []

    def _visit_scope(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _visit_scope
    visit_AsyncFunctionDef = _visit_scope
    visit_ClassDef = _visit_scope

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if _is_broad_handler(node):
            function = ".".join(self.scope) or "<module>"
            silent = _handler_reason_if_silent(node) is not None
            self.found.append((function, node.lineno, node.col_offset, silent))
        self.generic_visit(node)


def broad_handler_sites_in_source(
    source: str, filename: str = "<string>"
) -> List[HandlerSite]:
    """Locate every broad ``except`` handler in a source text by function and ordinal.

    Args:
        source: Python source text to scan.
        filename: Name attached to AST parse errors, for diagnostics only.

    Returns:
        One :class:`HandlerSite` per broad handler, silent or not, in line order.
    """
    walker = _ScopeWalker()
    walker.visit(ast.parse(source, filename=filename))
    counted: Dict[str, int] = {}
    sites = []
    for function, line, _column, silent in sorted(
        walker.found, key=lambda found: (found[1], found[2])
    ):
        counted[function] = counted.get(function, 0) + 1
        sites.append(HandlerSite(function, counted[function], line, silent))
    return sites
