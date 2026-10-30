"""The parser reads the outcome contract from the reply header.

Every ivy-tools reply opens with its reply header, whose ``**Outcome**`` line
is the status the server derived from what the run evaluated. The header is
the one place the parser reads the status, so a body's heading never decides
it.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from tests._reply import reply_text

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RENDERED_RESULT = HOOK_SCRIPTS / "lib" / "hook_utils" / "rendered_result.py"


@pytest.fixture
def parse(monkeypatch: pytest.MonkeyPatch):
    """``parse_rendered_result`` over a result's reply, as the hooks receive it."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils.rendered_result import parse_rendered_result

    def _parse(payload: dict, tool: str | None = "ivy_verify"):
        return parse_rendered_result(reply_text(payload), tool=tool)

    return _parse


TIMED_OUT = {
    "success": False,
    "timed_out": True,
    "raw_output": "",
    "outcome": {
        "status": "INCOMPLETE",
        "reason": "timeout",
        "detail": "run timed out",
        "evidence": {"evaluated": 0},
        "partial": True,
    },
}

VACUOUS = {
    "success": True,
    "outcome": {
        "status": "VACUOUS",
        "reason": "empty_scope",
        "detail": "isolate 'this' was never evaluated",
        "evidence": {"evaluated": 0, "unevaluated": ["this"]},
    },
}


def test_a_timed_out_verify_is_not_reported_as_a_failure(parse):
    """THE LIVE DEFECT.

    The parser once mapped a falsy ``success`` to FAIL with no timeout
    branch, and ``timed_out`` was read nowhere in this repo.
    """
    parsed = parse(TIMED_OUT)
    assert parsed.status == "INCOMPLETE"
    assert parsed.outcome() == "incomplete"
    assert parsed.outcome() != "failed"


def test_a_vacuous_pass_is_not_reported_as_a_pass(parse):
    """"56 passed, 0 failed" while the requested isolate had no checks."""
    parsed = parse(VACUOUS)
    assert parsed.status == "VACUOUS"
    assert parsed.outcome() == "vacuous"
    assert parsed.outcome() != "passed"


def test_a_vacuous_result_carries_no_error(parse):
    """``record/workflow-error.py`` journals an ``error`` event from
    ``result.error``. A vacuous run did not fail, so its detail must not
    become one -- that would trade a false PASS for a false error event.
    """
    assert parse(VACUOUS).error is None


def test_a_timeout_keeps_the_detail_the_journal_classifies(parse):
    """``_extract_error_summary`` recognises a timeout by matching the error
    text, so INCOMPLETE must still carry it or the journal loses the
    "Operation timed out" event it writes today.
    """
    assert parse(TIMED_OUT).error == "run timed out"


def test_a_genuine_failure_is_still_a_failure(parse):
    parsed = parse(
        {
            "success": False,
            "outcome": {
                "status": "FAIL",
                "reason": "check_failed",
                "detail": "2 checks refuted",
                "evidence": {"refuted": 2},
            },
        }
    )
    assert parsed.outcome() == "failed"
    assert parsed.error == "2 checks refuted"


def test_an_environment_error_is_not_a_refuted_model(parse):
    """ERROR means the tool never got as far as saying anything about the
    model. Reproduced live: a wedged server answered 0 of 72 and advised a
    reindex, where the honest number was 54.
    """
    parsed = parse(
        {
            "success": False,
            "outcome": {
                "status": "ERROR",
                "reason": "model_not_ready",
                "detail": "model not ready",
                "evidence": {},
            },
        }
    )
    assert parsed.outcome() == "error"
    assert parsed.error == "model not ready"


def test_an_outcome_without_a_status_is_derived_by_the_writer(parse):
    """A malformed envelope does not swallow the derivation behind it.

    The header's writer derives the outcome ``safe_tool`` would when the
    result's own has no status, so the reply still states one.
    """
    parsed = parse({"success": True, "outcome": {"reason": "timeout"}})
    assert parsed.status == "PASS"


def test_the_heading_names_the_tool_never_the_status(monkeypatch: pytest.MonkeyPatch):
    """The header states the status; a ``##`` heading below it only names the tool."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils.rendered_result import parse_rendered_result

    text = reply_text(
        {"success": True, "check_results": {"failed": 0}}, "## Verification: FAIL\n"
    )
    parsed = parse_rendered_result(text)
    assert parsed.tool == "ivy_verify"
    assert parsed.status == "PASS"


def _parser_with_one_more_entry(
    monkeypatch: pytest.MonkeyPatch, table: str, key: str, value: str
):
    """``parse_rendered_result`` from a copy of the module whose ``table``
    holds one more entry, written into its literal before anything reads it.
    """
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    tree = ast.parse(RENDERED_RESULT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = node.targets
        else:
            continue
        if any(
            isinstance(target, ast.Name) and target.id == table for target in targets
        ):
            node.value.keys.append(ast.Constant(key))
            node.value.values.append(ast.Constant(value))
            break
    else:
        pytest.fail(f"{table} is not assigned at module level")
    ast.fix_missing_locations(tree)

    name = "rendered_result_with_one_more_entry"
    module = types.ModuleType(name)
    module.__file__ = str(RENDERED_RESULT)
    # `dataclass` looks its class's module up by name.
    monkeypatch.setitem(sys.modules, name, module)
    exec(compile(tree, str(RENDERED_RESULT), "exec"), module.__dict__)
    return module.parse_rendered_result


# The heading below takes the engine's form, `## <Kind>: <STATUS>`, as
# `formatters/verification.py::_format_ivy_verify` and `_format_ivy_compile`
# write it. The added kind, tool and status are stand-ins.


def test_a_kind_added_to_the_kind_table_names_the_tool_from_its_heading(
    monkeypatch: pytest.MonkeyPatch,
):
    """A heading kind is listed once, in the table that names its tool."""
    parse = _parser_with_one_more_entry(
        monkeypatch, "_HEADING_KIND_TO_TOOL", "Simulation", "ivy_simulate"
    )
    parsed = parse(reply_text({"success": True}, "## Simulation: PASS\n"))
    assert parsed.tool == "ivy_simulate"
    assert parsed.status == "PASS"
    assert parsed.outcome() == "passed"


def test_a_status_added_to_the_status_table_classifies_from_the_header(
    monkeypatch: pytest.MonkeyPatch,
):
    """A status is listed once, in the table that classifies it."""
    parse = _parser_with_one_more_entry(
        monkeypatch, "_STATUS_OUTCOMES", "PASS+WARN", "passed"
    )
    parsed = parse(
        reply_text({"outcome": {"status": "PASS+WARN", "evidence": {"evaluated": 1}}})
    )
    assert parsed.status == "PASS+WARN"
    assert parsed.outcome() == "passed"


def test_every_outcome_token_has_a_g4_status_hint(monkeypatch: pytest.MonkeyPatch):
    """``record/workflow-error.py`` indexes ``_OUTCOME_HINTS`` with
    ``outcome()``. A missing key is a KeyError inside a PostToolUse hook --
    a crash, not a mislabel -- so the vocabulary is published and pinned.
    """
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils.rendered_result import OUTCOME_TOKENS

    spec = importlib.util.spec_from_file_location(
        "record_workflow_error", HOOK_SCRIPTS / "record" / "workflow-error.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert set(module._OUTCOME_HINTS) == OUTCOME_TOKENS
