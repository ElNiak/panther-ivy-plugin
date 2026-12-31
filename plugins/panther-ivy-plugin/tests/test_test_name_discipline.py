"""No test file, function or class is named after a unit of work.

A name that carries a ticket or task number says where a test came from, not
what it holds: once the tracker moves on, the number points nowhere and a
reader has to open the body to learn the behaviour. Test names say what they
assert instead.

Only the words ``ticket`` and ``task`` followed by a number are refused. The
plugin's own numbered terms -- gates (``g4``), tiers (``t3``) and the
refine-ops workflow phases (``phase_6``) -- name the product, so they stay.
"""

import ast
import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

TESTS_DIR = pathlib.Path(__file__).parent

WORK_NUMBER = re.compile(r"(ticket|task)_?\d", re.IGNORECASE)


def _work_named(path: pathlib.Path) -> list[str]:
    names = []
    if WORK_NUMBER.search(path.stem):
        names.append(path.name)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if WORK_NUMBER.search(node.name):
                names.append(f"{path.name}:{node.lineno} {node.name}")
    return names


def test_no_test_is_named_after_a_unit_of_work():
    offenders = [
        name
        for path in sorted(TESTS_DIR.rglob("test_*.py"))
        for name in _work_named(path)
    ]
    message = "rename these after the behaviour they assert: " + ", ".join(offenders)
    assert offenders == [], message
