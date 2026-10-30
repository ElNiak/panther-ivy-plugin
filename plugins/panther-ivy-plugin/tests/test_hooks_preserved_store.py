"""The hooks' writer of the preserved-output store agrees with the engine's.

A preserved output is raw text kept whole at
``<home>/.panther-ivy/preserved/<sub-kind>/<sha256 hex>``, written once without
a lock and never rotated. The engine keeps a tool's output there; the hooks
keep what only a hook sees, such as a prompt. Hooks never import the engine,
so ``lib/workflow_state/preserved.py`` carries its own copy of the writer, and
this file holds the two to one behaviour: the name, the bytes, the pointer,
the reason a write failed, and ``write_once`` itself, compared with the
engine's source.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import multiprocessing
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

HOOK_MODULE = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "preserved.py"
ENGINE_MODULE = "ivy_lsp/mcp/tools/preserved.py"


def _store() -> ModuleType:
    # Imported per test: other test files reload ``lib.*``.
    return importlib.import_module("lib.workflow_state.preserved")


def _home(tmp_path: Path, name: str = "bgp") -> Path:
    root = tmp_path / "protocol-testing"
    home = root if name == "plugin" else root / name
    home.mkdir(parents=True, exist_ok=True)
    return home


# --- write_once ---------------------------------------------------------------


def test_a_new_name_is_written_whole(tmp_path):
    store = _store()
    folder = tmp_path / "a" / "b"
    path = store.write_once(folder, "n", b"bytes")
    assert path == (folder / "n").resolve()
    assert (folder / "n").read_bytes() == b"bytes"
    assert [p.name for p in folder.iterdir()] == ["n"]


def test_an_existing_name_is_left_as_it_is(tmp_path):
    store = _store()
    (tmp_path / "n").write_bytes(b"first")
    os.utime(tmp_path / "n", (1_000_000, 1_000_000))
    store.write_once(tmp_path, "n", b"second")
    assert (tmp_path / "n").read_bytes() == b"first"
    assert (tmp_path / "n").stat().st_mtime == 1_000_000


def _write_same(args: tuple[str, str, bytes]) -> str:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.workflow_state.preserved import write_once

    folder, name, content = args
    return str(write_once(Path(folder), name, content))


def test_three_writers_of_one_name_leave_one_file_and_no_temporary(tmp_path):
    content = b"x" * 200_000
    name = hashlib.sha256(content).hexdigest()
    with multiprocessing.get_context("spawn").Pool(3) as pool:
        paths = pool.map(_write_same, [(str(tmp_path), name, content)] * 3)
    assert len(set(paths)) == 1
    assert [p.name for p in tmp_path.iterdir()] == [name]
    assert (tmp_path / name).read_bytes() == content


# --- preserve -------------------------------------------------------------------


def test_preserve_names_the_file_by_its_digest_and_returns_the_pointer(tmp_path):
    store = _store()
    home = _home(tmp_path)
    content = "a prompt — with a dash".encode()
    pointer = store.preserve(str(home), "prompt", content)
    digest = hashlib.sha256(content).hexdigest()
    assert pointer == {
        "digest": digest,
        "size": len(content),
        "sub_kind": "prompt",
        "protocol": "bgp",
    }
    written = home / ".panther-ivy" / "preserved" / "prompt" / digest
    assert written.read_bytes() == content


def test_the_plugin_home_is_named_plugin(tmp_path):
    store = _store()
    home = _home(tmp_path, "plugin")
    pointer = store.preserve(str(home), "prompt", b"p")
    assert pointer["protocol"] == "plugin"
    assert (home / ".panther-ivy" / "preserved" / "prompt" / pointer["digest"]).exists()


def test_an_unknown_sub_kind_is_refused(tmp_path):
    store = _store()
    with pytest.raises(ValueError, match="unknown preserved sub-kind"):
        store.preserve(str(_home(tmp_path)), "prompts", b"p")


def test_a_failed_write_is_a_reason_not_a_raise(tmp_path):
    store = _store()
    home = _home(tmp_path)
    # A file where the state directory must be: nothing can be made under it.
    (home / ".panther-ivy").write_text("not a directory")
    reason = store.preserve(str(home), "prompt", b"p")
    assert isinstance(reason, str)
    assert reason.startswith(f"{store.NOT_PRESERVED}writing it under ")
    assert " failed: " in reason


# --- parity with the engine -------------------------------------------------------


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                node.body = body[1:]  # the docstring is each repository's own
            return node
    raise AssertionError(f"no function {name!r}")


def _constant(tree: ast.Module, name: str) -> object:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(value)
    raise AssertionError(f"no constant {name!r}")


@pytest.fixture(scope="module")
def trees() -> tuple[ast.Module, ast.Module]:
    engine = _parity.require_engine(ENGINE_MODULE)
    return ast.parse(HOOK_MODULE.read_text()), ast.parse(engine.read_text())


def test_write_once_is_the_engines(trees):
    hook, engine = trees
    assert ast.dump(_function(hook, "write_once")) == ast.dump(_function(engine, "write_once"))


def test_the_reason_prefix_is_the_engines(trees):
    hook, engine = trees
    assert _constant(hook, "NOT_PRESERVED") == _constant(engine, "NOT_PRESERVED")
