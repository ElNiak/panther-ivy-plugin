"""Shared helpers for the tests that hold a hand-kept list to its source.

Two things live here, so that every such test fails the same way.

**One failure message.** :func:`assert_members` compares a list with its
source and, when they disagree, names the list and the file it is in, the
members missing and extra, and the file to edit, saying when that file is in
the sibling repository.

**The stated-absence rule.** A check that reads the engine needs an ivy-lsp
checkout. :func:`require_engine` finds one, ``IVY_LSP_DEV_ROOT`` first and the
sibling checkout beside this plugin's repository second. When there is none
the test **fails**: a parity test that passes by not running hides the drift
it exists to catch. Set ``IVY_LSP_ABSENT=1`` to state that the engine is absent
on purpose, as a copy of the plugin alone must; the test is then skipped, and
the skip names the variable.

The engine is read as data wherever it can be. Hooks never import it (the
plugin's ADR 0002), and a guard across the two repositories compares their
sources; :func:`import_engine` exists for the few tests that must run one of
the engine's functions to compare a computed value.
"""

from __future__ import annotations

import ast
import importlib
import os
import re
from collections.abc import Iterable
from pathlib import Path
from types import ModuleType
from typing import Literal, NoReturn

import pytest

ABSENCE_VARIABLE = "IVY_LSP_ABSENT"

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
# plugins/panther-ivy-plugin -> plugins -> the plugin repository -> its parent,
# where the engine is checked out beside it.
SIBLING_ENGINE = PLUGIN_ROOT.parents[2] / "ivy-lsp"


def assert_members(
    name: str,
    where: str,
    actual: Iterable[str],
    source_members: Iterable[str],
    *,
    source: str,
    relation: Literal["subset", "equal"],
    edit: str,
    edit_in_engine: bool = False,
) -> None:
    """Assert that a hand-kept list agrees with its source.

    Args:
        name: The list's name, e.g. ``"GATES"``.
        where: The file the list is in, relative to the plugin root.
        actual: The list's members.
        source_members: The members of the source it is held to.
        source: What the source is, in words, for the message.
        relation: ``"subset"`` when every member must be in the source,
            ``"equal"`` when the two must hold the same members.
        edit: The file to edit when they disagree.
        edit_in_engine: Whether ``edit`` is in the sibling repository ivy-lsp.

    Raises:
        AssertionError: When the list and its source disagree.
    """
    have, want = set(actual), set(source_members)
    extra = sorted(have - want)
    missing = sorted(want - have) if relation == "equal" else []
    if not extra and not missing:
        return
    relation_words = "a subset of" if relation == "subset" else "equal to"
    lines = [f"{name} ({where}) is not {relation_words} {source}."]
    if missing:
        lines.append(f"  Missing (in the source, not in {name}): {missing}")
    if extra:
        lines.append(f"  Extra (in {name}, not in the source): {extra}")
    repository = " in the sibling repository ivy-lsp" if edit_in_engine else ""
    lines.append(f"  Edit {edit}{repository}, or the source if it is the one wrong.")
    raise AssertionError("\n".join(lines))


def _engine_candidates() -> list[Path]:
    candidates = []
    dev_root = os.environ.get("IVY_LSP_DEV_ROOT")
    if dev_root:
        candidates.append(Path(dev_root))
    candidates.append(SIBLING_ENGINE)
    return candidates


def engine_absent(reason: str) -> NoReturn:
    """Fail on a missing engine, or skip when its absence is stated.

    Args:
        reason: What could not be found, for the message.

    Raises:
        pytest.fail.Exception: When ``IVY_LSP_ABSENT`` is not ``1``.
        pytest.skip.Exception: When it is.
    """
    if os.environ.get(ABSENCE_VARIABLE) == "1":
        pytest.skip(f"{reason}; the absence is stated by {ABSENCE_VARIABLE}=1")
    pytest.fail(
        f"{reason}. A parity check does not pass by not running: check out "
        f"ivy-lsp beside this plugin's repository or point IVY_LSP_DEV_ROOT at "
        f"one, or set {ABSENCE_VARIABLE}=1 to state that the engine is absent "
        f"on purpose."
    )


def require_engine(relative: str = "") -> Path:
    """Return the engine checkout, or a path inside it.

    Args:
        relative: A path inside the checkout, e.g.
            ``"ivy_lsp/mcp/tools/workflow_state.py"``; empty for the root.

    Returns:
        The path, which exists.

    Raises:
        pytest.fail.Exception: When no checkout is found and the absence is not
            stated, or when a found checkout lacks ``relative``: a moved or
            renamed file is drift, which no stated absence covers.
        pytest.skip.Exception: When no checkout is found and the absence is
            stated.
    """
    candidates = _engine_candidates()
    root = next((c for c in candidates if (c / "ivy_lsp").is_dir()), None)
    if root is None:
        looked = ", then ".join(str(c) for c in candidates)
        engine_absent(f"no ivy-lsp checkout found (looked at {looked})")
    path = root / relative
    if not path.exists():
        pytest.fail(f"{relative} is not in the ivy-lsp checkout at {root}")
    return path


def import_engine(module: str) -> ModuleType:
    """Import an engine module, under the stated-absence rule.

    Args:
        module: A dotted module name, e.g.
            ``"ivy_lsp.infra.observability.session"``.

    Returns:
        The module.

    Raises:
        pytest.fail.Exception: When it does not import and the absence is not
            stated.
        pytest.skip.Exception: When it does not import and the absence is
            stated.
    """
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        engine_absent(f"the engine module {module} does not import ({exc})")


def engine_literal(relative: str, name: str) -> object:
    """Read a module-level literal from the engine's source, never importing it.

    Args:
        relative: The engine file that assigns it, e.g.
            ``"ivy_lsp/mcp/tools/__init__.py"``.
        name: The name it is assigned to.

    Returns:
        The value, which may be a nested dict.

    Raises:
        pytest.fail.Exception: When the file assigns no value to ``name``, or
            under :func:`require_engine`'s rule.
        pytest.skip.Exception: Under :func:`require_engine`'s rule.
        ValueError: When the value is not a literal.
    """
    source = require_engine(relative).read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        if node.value is not None and any(
            isinstance(target, ast.Name) and target.id == name for target in targets
        ):
            return ast.literal_eval(node.value)
    pytest.fail(f"{relative} in the ivy-lsp checkout assigns no {name}")


def engine_messages(relative: str) -> list[str]:
    """Read every string of an engine file from its source, never importing it.

    Args:
        relative: The engine file, e.g. ``"ivy_lsp/mcp/tools/record.py"``.

    Returns:
        Each string literal that is no docstring, and each f-string with ``{}`` for
        every value it fills in. Literals the source joins by position are one string.

    Raises:
        pytest.fail.Exception: Under :func:`require_engine`'s rule.
        pytest.skip.Exception: Under :func:`require_engine`'s rule.
    """
    found = []
    nodes = list(ast.walk(ast.parse(require_engine(relative).read_text(encoding="utf-8"))))
    docstrings = {id(node.value) for node in nodes if isinstance(node, ast.Expr)}
    for node in nodes:
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.JoinedStr):
            found.append(
                "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
            )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def assert_quotes_the_engine(document: Path, quoted: str, relative: str) -> None:
    """Assert that a document quotes a message, and that the engine writes it.

    Args:
        document: The file that quotes the message.
        quoted: The words quoted, each value the engine fills in as ``<name>``.
        relative: The engine file that writes the message.

    Raises:
        AssertionError: When the document lacks the words or the engine writes others.
        pytest.fail.Exception: Under :func:`require_engine`'s rule.
        pytest.skip.Exception: Under :func:`require_engine`'s rule.
    """
    assert quoted in document.read_text(encoding="utf-8"), f"{document.name} does not say: {quoted}"
    message = re.sub(r"<[^<>]+>( <what>)?", "{}", quoted)
    assert any(message in text for text in engine_messages(relative)), (
        f"{relative} writes no message with: {message}"
    )


def declared_in_engine(tools_dir: Path) -> dict[str, tuple[str, ...]]:
    """Read every ``@mcp.tool()`` handler's parameter names from the source.

    The source is parsed, never imported, so no engine environment is needed.

    Args:
        tools_dir: The engine's ``ivy_lsp/mcp/tools`` directory.

    Returns:
        Each tool's name mapped to its parameter names, in declaration order.
    """
    found: dict[str, tuple[str, ...]] = {}
    for path in sorted(tools_dir.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            if not node.name.startswith("ivy_"):
                continue
            if not any("mcp.tool" in ast.unparse(d) for d in node.decorator_list):
                continue
            args = node.args
            found[node.name] = tuple(
                a.arg for a in args.posonlyargs + args.args + args.kwonlyargs
            )
    return found
