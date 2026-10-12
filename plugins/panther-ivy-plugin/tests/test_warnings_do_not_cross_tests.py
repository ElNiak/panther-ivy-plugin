"""A warning one test leaves behind does not reach the next test.

``lib.hook_utils.io`` keeps pending warnings in one list for the whole process, and the next emit
puts them at the head of a hook's line. A hook is one short process; a test worker is not, so a
warning a test caused and never read used to lead the line of whichever in-process hook test ran
next on the same worker. ``conftest.py`` empties that list before every test.

Each case stands for the earlier test with a module-scoped fixture: pytest sets a module-scoped
fixture up before any function-scoped one, so its warning is already pending when the suite-wide
fixture runs, as a warning left by a previous test would be.

Nothing from ``lib.hook_utils`` is bound at import. Several test files purge or reload that
package, and a ``drain_warnings`` bound here would then read a list nobody writes to and pass
whether or not ``conftest.py`` drained anything. Each fixture hands its test the module object it
pushed into.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

_PACKAGE = "lib.hook_utils"
_ABSENT = object()


def _package_modules() -> list[str]:
    """Every ``sys.modules`` key of the package, the package itself included."""
    return [name for name in sys.modules if name == _PACKAGE or name.startswith(_PACKAGE + ".")]


@pytest.fixture(scope="module")
def left_by_an_earlier_test() -> ModuleType:
    """The module a warning was pushed into before this test's function-scoped fixtures ran."""
    io = importlib.import_module("lib.hook_utils.io")
    io.push_warning("left behind by an earlier test")
    return io


@pytest.fixture(scope="module")
def left_in_a_reimported_module() -> Iterator[ModuleType]:
    """The same after a purge and re-import, so the list lives in a NEW module object.

    Teardown puts back every saved entry and the parent package's attribute, so no later test in
    this worker meets a changed import state.
    """
    saved = {name: sys.modules.pop(name) for name in _package_modules()}
    parent = importlib.import_module("lib")
    attribute = getattr(parent, "hook_utils", _ABSENT)

    io = importlib.import_module("lib.hook_utils.io")
    io.push_warning("left behind after a re-import")
    yield io

    for name in _package_modules():
        del sys.modules[name]
    sys.modules.update(saved)
    if attribute is _ABSENT:
        if hasattr(parent, "hook_utils"):
            delattr(parent, "hook_utils")
    else:
        setattr(parent, "hook_utils", attribute)


def test_a_warning_left_by_an_earlier_test_is_gone(left_by_an_earlier_test: ModuleType) -> None:
    assert left_by_an_earlier_test.drain_warnings() == []


def test_a_warning_left_in_a_reimported_module_is_gone(
    left_in_a_reimported_module: ModuleType,
) -> None:
    assert left_in_a_reimported_module.drain_warnings() == []
