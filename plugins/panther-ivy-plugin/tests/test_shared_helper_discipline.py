"""What two test files share lives in a helper module, never in one of them.

A test file that imports another one is tied to how that file is written: a
rename or a changed fixture there breaks tests that have nothing to do with it,
and importing it runs its module-level code. A helper that a second file needs
moves to a module of ``tests/`` that holds no test, such as
``tests/_shared_helpers.py``, and both files import it from there.

A test file is what pytest collects by default: ``test_*.py`` or ``*_test.py``.
Every Python file ``tests/_listed_files.py`` lists under ``tests/`` is read, the
helper modules and ``conftest.py`` too, and an import is refused wherever in the
file it stands.

Limits. Only ``import`` and ``from ... import`` statements are read. A test
file loaded by its path or by a name given as text (``spec_from_file_location``,
``import_module``) is not seen, and neither is a name that a helper module or
``conftest.py`` passes on.

Removing a module from ``sys.modules`` has one helper too,
``tests/_module_table.py``, which takes a package's submodules with it. A removal
written by hand can leave a submodule loaded without its parent package, and then
no test can reload it. So ``del sys.modules[...]`` and a call of the table's
``pop``, ``popitem``, ``clear`` or ``__delitem__`` are refused in the same files,
save those that ``_REMOVED_BY_HAND`` lists. ``sys`` and the table are known by any
name that an ``import sys`` or a ``from sys import modules`` of the file gives them.
``monkeypatch.delitem(sys.modules, ...)`` is not refused: it puts the entry back
when the test ends. Any other form passes unseen. Examples are ``operator.delitem``,
a new table assigned to ``sys.modules``, ``sys``, the table or one of its methods
reached through a variable, and a removal in a text that a child process runs.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Collection
from pathlib import Path
from types import ModuleType

import pytest

from tests._listed_files import python_files
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent

#: The removals written by hand, as the file and the code, each with its reason.
#: An entry covers one removal: a second one of the same code is refused.
_REMOVED_BY_HAND = {
    ("tests/_module_table.py", "sys.modules.pop(key)"): "the helper itself",
    (
        "tests/test_protocol_dir_concurrency.py",
        "del sys.modules['lib.workflow_state']",
    ): "the test needs a package that is gone while its submodules stay loaded",
}


def _dotted(path: Path) -> str:
    return ".".join(path.with_suffix("").parts)


def _is_test_file(path: Path) -> bool:
    return path.match("test_*.py") or path.match("*_test.py")


def _imported(node: ast.stmt, package: tuple[str, ...]) -> list[tuple[str, str]]:
    """List what a statement imports, as (module, name) pairs.

    A name taken from a module may itself be a module, so it is listed both ways.
    """
    if isinstance(node, ast.Import):
        return [(alias.name, alias.name) for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    parts = node.module.split(".") if node.module else []
    if node.level:
        parts = [*package[: len(package) - node.level + 1], *parts]
    module = ".".join(parts)
    names = [alias.name for alias in node.names]
    return [(module, name) for name in names] + [(f"{module}.{n}", n) for n in names]


def _test_file_imports(
    path: Path, source: str, test_modules: Collection[str]
) -> list[str]:
    """Describe each name that a file imports from a test file, or as one.

    Args:
        path: The file, relative to the plugin root.
        source: Its text.
        test_modules: Every test file's dotted name, ``tests.test_a``.

    Returns:
        One line per name: the file and line, the name, the test file. A module
        is also matched without the leading ``tests.``, as it is spelled where
        ``tests/`` itself is on ``sys.path``.
    """
    return [
        f"{path.as_posix()}:{node.lineno} imports {name} from {known}"
        for node in ast.walk(ast.parse(source, filename=path.as_posix()))
        if isinstance(node, ast.stmt)
        for module, name in _imported(node, path.parent.parts)
        for known in (module, f"tests.{module}")
        if known in test_modules
    ]


def _refused_imports(root: Path) -> list[str]:
    """Describe every import of a test file in the Python files of ``root/tests``."""
    files = python_files(root, ("tests",))
    test_modules = {_dotted(path) for path in files if _is_test_file(path)}
    assert test_modules, f"no test file found under {root / 'tests'}"
    return [
        line
        for path in files
        for line in _test_file_imports(
            path, (root / path).read_text(encoding="utf-8"), test_modules
        )
    ]


def test_no_test_file_is_imported() -> None:
    found = _refused_imports(_PLUGIN_ROOT)
    assert not found, (
        "these imports take a name from a test file. Move what they share to a "
        "helper module such as tests/_shared_helpers.py and import it from "
        "there:\n  " + "\n  ".join(found)
    )


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("from tests.test_a import _run\n", "_run"),
        ("from tests import _parity, test_a\n", "test_a"),
        ("import tests.test_a as a\n", "tests.test_a"),
        ("from .test_a import _run\n", "_run"),
        ("from . import test_a\n", "test_a"),
        ("from test_a import _run\n", "_run"),
        ("def test_b():\n    from tests.test_a import _run\n", "_run"),
    ],
    ids=[
        "from-module",
        "from-package",
        "import",
        "relative-module",
        "relative-package",
        "tests-on-the-path",
        "inside-a-function",
    ],
)
def test_the_reader_names_an_import_of_a_test_file(source: str, name: str) -> None:
    found = _test_file_imports(Path("tests/test_b.py"), source, {"tests.test_a"})
    line = source[: source.index("import")].count("\n") + 1
    assert found == [f"tests/test_b.py:{line} imports {name} from tests.test_a"]


@pytest.mark.parametrize(
    "source",
    [
        "from tests._parity import require_engine\n",
        "from tests import _parity\n",
        "from tests._shared_helpers import test_a\n",
        "from lib.test_a import read\n",
        "text = 'from tests.test_a import _run'\n",
    ],
    ids=["helper", "helper-module", "same-name", "other-package", "text"],
)
def test_the_reader_leaves_other_imports_alone(source: str) -> None:
    assert _test_file_imports(Path("tests/test_b.py"), source, {"tests.test_a"}) == []


def test_every_python_file_is_read_and_both_test_names_count(tmp_path: Path) -> None:
    """Helper modules and ``conftest.py`` import no test file either."""
    files = {
        "_helper.py": "from tests.test_a import x\n",
        "conftest.py": "from tests.b_test import x\n",
        "sub/test_c.py": "from tests import _helper, b_test\n",
        "test_a.py": "x = 1\n",
        "b_test.py": "x = 1\n",
    }
    (tmp_path / "tests" / "sub").mkdir(parents=True)
    for name, source in files.items():
        (tmp_path / "tests" / name).write_text(source, encoding="utf-8")

    assert _refused_imports(tmp_path) == [
        "tests/_helper.py:1 imports x from tests.test_a",
        "tests/conftest.py:1 imports x from tests.b_test",
        "tests/sub/test_c.py:1 imports b_test from tests.b_test",
    ]


def _module_removals(source: str) -> list[tuple[int, str]]:
    """List each removal from ``sys.modules`` in a source, as (line, code) pairs."""
    tree = ast.parse(source)
    sys_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "sys"
    }
    table_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "sys"
        for alias in node.names
        if alias.name == "modules"
    }

    def is_table(node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return node.id in table_names
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "modules"
            and isinstance(node.value, ast.Name)
            and node.value.id in sys_names
        )

    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Delete):
            removes = any(
                isinstance(part, ast.Subscript)
                and isinstance(part.ctx, ast.Del)
                and is_table(part.value)
                for part in ast.walk(node)
            )
        else:
            removes = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("pop", "popitem", "clear", "__delitem__")
                and is_table(node.func.value)
            )
        if removes:
            found.append((node.lineno, ast.unparse(node)))
    return sorted(found)


def test_no_module_is_removed_by_hand() -> None:
    found = [
        (path.as_posix(), line, code)
        for path in python_files(_PLUGIN_ROOT, ("tests",))
        for line, code in _module_removals(
            (_PLUGIN_ROOT / path).read_text(encoding="utf-8")
        )
    ]
    listed = set(_REMOVED_BY_HAND)
    refused = []
    for path, line, code in found:
        if (path, code) in listed:
            listed.remove((path, code))
        else:
            refused.append(f"{path}:{line} {code}")
    assert not refused, (
        "these lines remove a module from sys.modules by hand. Call drop_modules "
        "of tests/_module_table.py, which takes the submodules with it:\n  "
        + "\n  ".join(refused)
    )
    assert not listed, f"_REMOVED_BY_HAND names removals no file makes: {listed}"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ("import sys\ndel sys.modules[k]\n", "del sys.modules[k]"),
        ("import sys\nsys.modules.pop(k, None)\n", "sys.modules.pop(k, None)"),
        ("import sys\nsys.modules.popitem()\n", "sys.modules.popitem()"),
        ("import sys\nsys.modules.clear()\n", "sys.modules.clear()"),
        ("import sys as _s\nm = _s.modules.pop(k)\n", "_s.modules.pop(k)"),
        ("import sys\ndel x, sys.modules[k]\n", "del x, sys.modules[k]"),
        ("import sys\ndel (x, sys.modules[k])\n", "del (x, sys.modules[k])"),
        ("import sys\nsys.modules.__delitem__(k)\n", "sys.modules.__delitem__(k)"),
        ("from sys import modules\ndel modules[k]\n", "del modules[k]"),
        ("from sys import modules as m\nm.pop(k)\n", "m.pop(k)"),
    ],
    ids=[
        "del",
        "pop",
        "popitem",
        "clear",
        "other-name-for-sys",
        "one-of-two-targets",
        "in-a-tuple",
        "delitem",
        "the-table-imported",
        "other-name-for-the-table",
    ],
)
def test_the_reader_names_a_removal_by_hand(source: str, code: str) -> None:
    assert _module_removals(source) == [(2, code)]


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nmonkeypatch.delitem(sys.modules, k)\n",
        "import sys\nsys.modules.get(k)\n",
        "import sys\ndel table[sys.modules[k]]\n",
        "import box\nbox.modules.pop(k)\n",
        "from box import modules\nmodules.pop(k)\n",
        "text = 'sys.modules.pop(k)'\n",
    ],
    ids=["put-back", "read", "other-table", "other-object", "other-import", "text"],
)
def test_the_reader_leaves_other_uses_of_the_table_alone(source: str) -> None:
    assert _module_removals(source) == []


def test_a_dropped_package_takes_its_submodules_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = ("probe_pkg", "probe_pkg.a", "probe_pkg.a.b", "probe_pkg_two", "probe_one")
    loaded = {name: ModuleType(name) for name in names}
    for name, module in loaded.items():
        monkeypatch.setitem(sys.modules, name, module)

    dropped = drop_modules("probe_one", "probe_pkg", "probe_absent")

    assert dropped == {n: loaded[n] for n in names if n != "probe_pkg_two"}
    assert [name for name in names if name in sys.modules] == ["probe_pkg_two"]


def test_a_module_loaded_during_the_walk_does_not_stop_the_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another thread can import a module while the helper reads the table."""

    class LoadsAnother(str):
        def startswith(self, *args) -> bool:
            monkeypatch.setitem(sys.modules, "probe_late", ModuleType("probe_late"))
            return super().startswith(*args)

    monkeypatch.setitem(sys.modules, LoadsAnother("probe_key"), ModuleType("probe_key"))
    probe = ModuleType("probe_one")
    monkeypatch.setitem(sys.modules, "probe_one", probe)

    assert drop_modules("probe_one") == {"probe_one": probe}
    assert "probe_late" in sys.modules
