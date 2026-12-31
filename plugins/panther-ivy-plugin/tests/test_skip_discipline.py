"""No skip hides a failure, and every expected failure is strict.

A skipped test reads as a pass. That is right when a fact of the machine or of
the checkout leaves nothing to test (no ``ruff``, a process table the sandbox
closes, a run as root), and wrong when the skip hides what the test is there to
find: a declared dependency that is missing, a timeout, an empty result. No
syntax tells the two apart, so every skip under ``tests/`` is named in
``MACHINE_FACTS`` with the fact it rests on, or in ``KNOWN_EXCEPTIONS`` with
what it hides. Any other skip fails the suite.

A skip is named by its file, its enclosing function or class, and its
condition: the nearest ``if`` test or ``except`` types around it, or the
argument of ``skipif`` and ``importorskip``. A condition whose text changes is a
new skip and is read again; a moved line is not.

An expected failure is a ``pytest.mark.xfail`` marker that ``pytest.ini`` makes
strict, so a repaired test turns red until its marker goes. The imperative
``pytest.xfail()`` stops the test where it stands, so it can never report a
repair: it is refused.

Limits. The check reads syntax: a marker named by a string, or a skip reached
through a variable that holds ``pytest`` or ``pytest.mark``, is not seen, and
neither is a skip in a shell script or one imported from ``_pytest``. A condition
that calls a helper or reads a variable is compared by its text alone, so what
the helper does can change unseen. A marker with ``run=False`` passes, though its
test never runs. The reason beside a name is prose that nothing checks.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import NamedTuple

import pytest

from tests._listed_files import python_files
from tests._ps import require_ps

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent

_SKIPS = {
    "pytest.skip",
    "pytest.skip.Exception",
    "pytest.importorskip",
    "pytest.mark.skip",
    "pytest.mark.skipif",
    "unittest.skip",
    "unittest.skipIf",
    "unittest.skipUnless",
    "unittest.SkipTest",
}
#: The skips whose condition is an argument, not the code around them.
_CONDITION_IN_ARGUMENT = {
    "pytest.importorskip",
    "pytest.mark.skipif",
    "unittest.skipIf",
    "unittest.skipUnless",
}


class Skip(NamedTuple):
    """One skip: its file under ``tests/``, its function or class, its condition."""

    file: str
    scope: str
    condition: str


#: Skips that rest on a fact of the machine or the checkout, each with the fact.
MACHINE_FACTS: dict[Skip, str] = {
    Skip(
        "test_shared_folders.py",
        "TestAWalkThroughASharedFolder.test_a_folder_on_a_search_path_may_hold_a_folder_of_roots",
        "len(set(refused)) < 2",
    ): "the system's folders hold either only folders of root's, or none does",
    Skip(
        "_parity.py", "engine_absent", "os.environ.get(ABSENCE_VARIABLE) == '1'"
    ): "the run states that the engine is absent; an unstated absence fails",
    Skip(
        "_ps.py", "require_ps", "not _ps_sees_own_process()"
    ): "ps cannot be read here: it does not run, or does not find its own caller",
    Skip(
        "test_agent_dispatch_hook.py",
        "TestAGapTicketRefusesTheGatesReRun"
        ".test_a_tickets_folder_it_cannot_list_lets_the_critic_through_and_says_so",
        "os.geteuid() == 0",
    ): "root lists every folder, so one that cannot be listed by its mode cannot be staged",
    Skip(
        "test_clear_held_claims_hook.py",
        "test_a_tickets_folder_that_cannot_be_listed_qualifies_the_answer",
        "os.geteuid() == 0",
    ): "root lists every folder, so one that cannot be listed by its mode cannot be staged",
    Skip(
        "test_contract_check.py",
        "test_an_unreadable_contract_is_reported",
        "os.getuid() == 0",
    ): "root reads every file, so an unreadable one cannot be staged",
    Skip(
        "test_gate_hooks.py",
        "test_a_file_spelled_in_another_case_is_still_the_protocols",
        "not other_case.exists()",
    ): "this disk tells two spellings apart, so there is no second one to test",
    Skip(
        "test_log_dir_parity.py", "_laid_out", "not link.is_symlink()"
    ): "this disk tells two spellings apart, so there is no second one to test",
    Skip(
        "test_shared_folders.py",
        "TestAWalkThroughASharedFolder"
        ".test_a_folder_on_a_search_path_that_cannot_be_listed_is_refused",
        "os.geteuid() == 0",
    ): "root lists every folder, so one that cannot be listed by its mode cannot be staged",
    Skip(
        "test_hooks_json_contract.py",
        "TestEveryRegisteredScriptIsTracked"
        ".test_committed_hooks_json_registers_no_untracked_script",
        "except (OSError, subprocess.CalledProcessError)",
    ): (
        "git is not installed, or the plugin is a copy with no history; it also "
        "hides a last commit that holds no hooks.json"
    ),
    Skip(
        "test_owed_gates.py",
        "test_a_tickets_folder_that_cannot_be_listed_is_not_a_home_with_no_tickets",
        "os.geteuid() == 0",
    ): "root lists every folder, so one that cannot be listed by its mode cannot be staged",
    Skip(
        "test_owed_gates_script.py",
        "test_a_tickets_folder_that_cannot_be_listed_is_not_a_clean_answer",
        "os.geteuid() == 0",
    ): "root lists every folder, so one that cannot be listed by its mode cannot be staged",
    Skip(
        "test_shared_folders.py",
        "TestAWalkThroughASharedFolder.test_python_and_the_shell_give_one_answer",
        "os.getuid() == 0 and (case.link == '/usr' or case.stranger or case.owner)",
    ): "root's folder is no other user's when root runs the test",
    Skip(
        "test_shared_folders.py",
        "not_as_root",
        "os.getuid() == 0",
    ): "a real folder of root's counts for every user, so none of another user can be staged",
    Skip(
        "test_freshness.py",
        "test_a_marker_that_another_user_may_have_put_there_is_passed_over_as_in_the_engine",
        "os.getuid() == 0",
    ): "a real folder of root's counts for every user, so none of another user can be staged",
    Skip(
        "test_log_dir_parity.py",
        "test_the_shell_passes_over_a_temporary_folder_that_is_none",
        "os.geteuid() == 0 and named in ('read-only', 'no-way-in')",
    ): "root writes to every folder, so one that its mode closes cannot be staged",
    Skip(
        "test_start_ivy_server.py",
        "test_a_session_folder_that_cannot_be_written_stops_no_server",
        "os.geteuid() == 0",
    ): "root writes to every folder, so one that its mode closes cannot be staged",
    Skip(
        "test_start_python.py",
        "test_uv_gets_no_temporary_folder_that_it_cannot_use",
        "os.geteuid() == 0",
    ): "root writes to every folder, so one that its mode closes cannot be staged",
    Skip(
        "test_start_serena.py",
        "test_a_session_folder_that_cannot_be_written_sends_the_log_where_no_session_does",
        "os.geteuid() == 0",
    ): "root writes to every folder, so one that its mode closes cannot be staged",
    Skip(
        "test_post_edit_python_format.py",
        "TestAutoFixCount",
        "shutil.which('ruff') is None",
    ): "ruff is an optional tool of the user's machine",
    Skip(
        "test_post_write_ivy_lint.py",
        "TestActivityIsMarkedOnlyForAFileThatWasRead",
        "os.geteuid() == 0",
    ): "root reads every file, so an unreadable one cannot be staged",
    Skip(
        "test_session_snapshot.py",
        "test_engine_cli_marker_holds_the_real_start_of_a_live_process",
        "started is None",
    ): "ps gives no start time here, as in a sandbox, or did not answer in time",
    Skip(
        "test_statusline_renderer_suite.py",
        "test_renderer_suite_passes_from_outside_the_plugin_root",
        "shutil.which('jq') is None",
    ): "jq is a tool of the user's machine",
    Skip(
        "test_statusline_write_outcome_hooks.py",
        "TestTheBarAfterSessionStart",
        "shutil.which('jq') is None",
    ): "jq is a tool of the user's machine",
    Skip(
        "test_wire_probe_cli.py", "_gated", "os.environ.get(SLEEP_GATE) != '1'"
    ): "a case that sleeps runs only when the run asks for it",
    Skip(
        "test_wire_probe_record.py",
        "TestTheRepositoryRoot"
        ".test_a_submodule_checkout_reaches_its_outermost_superproject",
        "sup.returncode != 0 or not sup.stdout.strip()",
    ): "the plugin is not checked out as a submodule",
}

#: Skips that can hide a failure and stay for now, each with what it hides.
KNOWN_EXCEPTIONS: dict[Skip, str] = {}


class _Reader(ast.NodeVisitor):
    """Collects one file's skips and its expected failures that are not strict."""

    def __init__(self, file: str) -> None:
        self.file = file
        self.skips: set[Skip] = set()
        self.lax_xfails: list[str] = []
        self._names: dict[str, str] = {}
        self._scope: list[str] = []
        self._condition = "always"

    def read(self, source: str) -> _Reader:
        tree = ast.parse(source, filename=self.file)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    name = alias.asname or top
                    self._names[name] = alias.name if alias.asname else top
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    full = f"{node.module}.{alias.name}"
                    self._names[alias.asname or alias.name] = full
        self.visit(tree)
        return self

    def _dotted(self, node: ast.AST) -> str | None:
        """Return the imported name an expression spells, or None."""
        if isinstance(node, ast.Name):
            return self._names.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr == "skipTest":
                return "unittest.skip"
            base = self._dotted(node.value)
            return f"{base}.{node.attr}" if base else None
        return None

    def _under(self, condition: str, nodes: list[ast.stmt]) -> None:
        outer, self._condition = self._condition, condition
        for node in nodes:
            self.visit(node)
        self._condition = outer

    def _add_skip(self, condition: str) -> None:
        scope = ".".join(self._scope) or "<module>"
        self.skips.add(Skip(self.file, scope, condition))

    def _add_lax_xfail(self, node: ast.AST, problem: str) -> None:
        scope = ".".join(self._scope) or "<module>"
        self.lax_xfails.append(f"{self.file}:{node.lineno} {scope}: {problem}")

    def _visit_definition(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ) -> None:
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    visit_FunctionDef = _visit_definition
    visit_AsyncFunctionDef = _visit_definition
    visit_ClassDef = _visit_definition

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        test = ast.unparse(node.test)
        self._under(test, node.body)
        self._under(f"else of: {test}", node.orelse)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        # The types are not visited: catching a skip is not skipping.
        types = f"except {ast.unparse(node.type)}" if node.type else "except"
        self._under(types, node.body)

    def visit_Call(self, node: ast.Call) -> None:
        name = self._dotted(node.func)
        if name in _CONDITION_IN_ARGUMENT:
            named = ("condition", "modname")
            given = node.args[:1] + [k.value for k in node.keywords if k.arg in named]
            self._add_skip(" or ".join(map(ast.unparse, given)))
        elif name == "pytest.mark.xfail":
            for keyword in node.keywords:
                strict = isinstance(keyword.value, ast.Constant) and keyword.value.value
                if keyword.arg in ("strict", None) and strict is not True:
                    self._add_lax_xfail(node, "strict is not True")
        else:
            self.visit(node.func)
        for argument in (*node.args, *node.keywords):
            self.visit(argument)

    def _visit_name(self, node: ast.Name | ast.Attribute) -> None:
        name = self._dotted(node)
        if name in _SKIPS:
            self._add_skip(self._condition)
        elif name == "pytest.xfail":
            self._add_lax_xfail(node, "pytest.xfail() is never strict")
        else:
            self.generic_visit(node)

    visit_Name = _visit_name
    visit_Attribute = _visit_name


@pytest.fixture(scope="module")
def readings() -> list[_Reader]:
    """Every Python file under ``tests/``, read once."""
    return [
        _Reader(path.relative_to("tests").as_posix()).read(
            (_PLUGIN_ROOT / path).read_text(encoding="utf-8")
        )
        for path in python_files(_PLUGIN_ROOT, ("tests",))
    ]


def _lines(skips: set[Skip]) -> str:
    return "\n  ".join(f"{s.file} {s.scope}: {s.condition}" for s in sorted(skips))


def test_every_skip_rests_on_a_named_fact(readings: list[_Reader]) -> None:
    found = {skip for reading in readings for skip in reading.skips}
    unnamed = found - MACHINE_FACTS.keys() - KNOWN_EXCEPTIONS.keys()
    assert not unnamed, (
        "these skips are not named. Where one hides a missing dependency, a "
        "timeout or an empty result, make the test fail instead; where a fact of "
        "the machine leaves nothing to test, add it to MACHINE_FACTS:\n  "
        + _lines(unnamed)
    )


def test_every_named_skip_is_still_there(readings: list[_Reader]) -> None:
    found = {skip for reading in readings for skip in reading.skips}
    gone = (MACHINE_FACTS.keys() | KNOWN_EXCEPTIONS.keys()) - found
    assert not gone, (
        f"these skips are gone or changed; remove or renew them here:\n  {_lines(gone)}"
    )


def test_every_expected_failure_is_strict(
    readings: list[_Reader], pytestconfig: pytest.Config
) -> None:
    lax = [line for reading in readings for line in reading.lax_xfails]
    assert not lax, "expected failures that are not strict:\n  " + "\n  ".join(lax)
    assert pytestconfig.getini("xfail_strict") is True, (
        "pytest.ini must set xfail_strict = true: without it a marker whose test "
        "passes again stays green"
    )


@pytest.mark.parametrize(
    ("source", "scope", "condition"),
    [
        (
            "import pytest\ndef test_a(out):\n    if out is None:\n"
            "        pytest.skip('nothing')\n",
            "test_a",
            "out is None",
        ),
        (
            "import pytest\ndef test_a(out):\n    if out:\n        pass\n"
            "    else:\n        pytest.skip('nothing')\n",
            "test_a",
            "else of: out",
        ),
        (
            "import pytest, subprocess\nclass TestA:\n    def test_a(self):\n"
            "        try:\n            run()\n"
            "        except subprocess.TimeoutExpired:\n"
            "            raise pytest.skip.Exception('slow')\n",
            "TestA.test_a",
            "except subprocess.TimeoutExpired",
        ),
        ("import pytest as pt\nyaml = pt.importorskip('yaml')\n", "<module>", "'yaml'"),
        (
            "from pytest import mark\n@mark.skipif(not HAS, reason='r')\n"
            "class TestA: pass\n",
            "TestA",
            "not HAS",
        ),
        (
            "import pytest\n@pytest.mark.skip\ndef test_a(): pass\n",
            "test_a",
            "always",
        ),
        ("from pytest import skip\nleave = skip\n", "<module>", "always"),
        (
            "import unittest\nclass TestA(unittest.TestCase):\n"
            "    def test_a(self):\n        self.skipTest('r')\n",
            "TestA.test_a",
            "always",
        ),
    ],
    ids=[
        "empty-result",
        "else-branch",
        "timeout",
        "importorskip",
        "class-marker",
        "bare-marker",
        "alias",
        "unittest",
    ],
)
def test_the_reader_names_a_skip(source: str, scope: str, condition: str) -> None:
    assert _Reader("f.py").read(source).skips == {Skip("f.py", scope, condition)}


def test_the_reader_leaves_a_caught_skip_alone() -> None:
    source = (
        "import pytest\ntry:\n    call()\nexcept pytest.skip.Exception as exc:\n"
        "    print(exc)\n"
    )
    assert _Reader("f.py").read(source).skips == set()


@pytest.mark.parametrize(
    ("line", "lax"),
    [
        ("pytest.xfail('later')", 1),
        ("pytest.mark.xfail(strict=False)", 1),
        ("pytest.mark.xfail(reason='r', strict=STRICT)", 1),
        ("pytest.mark.xfail(**options)", 1),
        ("pytest.mark.xfail(reason='r')", 0),
        ("pytest.mark.xfail(reason='r', strict=True)", 0),
        ("pytest.mark.xfail", 0),
    ],
)
def test_the_reader_finds_an_expected_failure_that_is_not_strict(
    line: str, lax: int
) -> None:
    reading = _Reader("f.py").read(f"import pytest\n{line}\n")
    assert len(reading.lax_xfails) == lax


@pytest.mark.parametrize(
    ("ps", "skipped"),
    [
        (f'[ "$*" = "-p {os.getpid()}" ]', False),
        ("exit 1", True),
        (None, True),
    ],
    ids=["finds-its-caller", "fails", "absent"],
)
def test_the_process_table_skip_follows_what_ps_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ps: str | None, skipped: bool
) -> None:
    """A probe that is wrong would skip every test that asks it, on any machine."""
    if ps is not None:
        (tmp_path / "ps").write_text(f"#!/bin/sh\n{ps}\n", "utf-8")
        (tmp_path / "ps").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    try:
        require_ps()
    except pytest.skip.Exception:
        assert skipped
    else:
        assert not skipped
