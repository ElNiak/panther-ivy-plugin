"""The .ivy lint hook reads structure as the engine's structural lint does.

``hooks/scripts/posttooluse/lint/ivy.py`` checks a written ``.ivy`` file for its
``#lang`` header and its braces without importing the engine (no hook imports
it), so its rules are a second implementation of
``ivy_lsp/core/structural_lint.py::check_structural_issues``. One table,
``tests/fixtures/ivy_structure_cases.json``, holds them together: each case is
written to a file and the hook run on it here, as for a subagent's write, and it
is read through the engine, found the way
``tests/_parity.py`` finds it.

The session summary's ``render/summary/helpers.py::check_lint`` is the third
reader of the table. It takes the header rule and the non-code pattern from the
hook, so it must give the hook's header and brace verdicts, in its own words.

A case's ``header`` and ``braces`` say whether the hook reports a missing header
and a brace imbalance. The engine must agree, except on the check a case names
in ``engine_differs``, where it must disagree, for the reason given. A case that
stops differing fails, so the table is updated with the change that ends the
difference. The hook's "File is empty" finding has no engine twin and is not
compared.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((PLUGIN_ROOT / "tests" / "fixtures" / "ivy_structure_cases.json").read_text())["cases"]

#: The engine's diagnostic code for each check the table names.
ENGINE_CODES = {"header": "ivy.syntax.missingLangHeader", "braces": "ivy.syntax.unmatchedBrace"}


def _ids(case: dict[str, Any]) -> str:
    return case["name"]


@pytest.fixture
def hook_check(run_hook, tmp_path: Path):
    """The findings the hook reports on a subagent's write of a text."""
    hook = PLUGIN_ROOT / "hooks" / "scripts" / "posttooluse" / "lint" / "ivy.py"
    written = tmp_path / "case.ivy"

    def check(text: str) -> list[str]:
        written.write_text(text, encoding="utf-8", newline="")
        out = run_hook(hook, {
            "session_id": "ivy-structure-parity",
            "agent_id": "a50c0ffee50c0ffee",
            "agent_type": "panther-ivy-plugin:ivy-builder-agent",
            "tool_name": "Write",
            "tool_input": {"file_path": str(written)},
        })
        context = (out.get("hookSpecificOutput") or {}).get("additionalContext")
        if context is None:
            assert "case.ivy structurally clean" in out["systemMessage"], out
            return []
        return [line[2:] for line in context.splitlines() if line.startswith("- ")]

    return check


@pytest.fixture
def engine_check(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    return _parity.import_engine("ivy_lsp.core.structural_lint").check_structural_issues


@pytest.fixture
def summary_check(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(PLUGIN_ROOT / "hooks" / "scripts"))
    from render.summary.helpers import check_lint

    return check_lint


def _hook_verdict(findings: list[str]) -> dict[str, bool]:
    return {
        "header": any(f.startswith("Missing #lang") for f in findings),
        "braces": any(f.startswith("Unbalanced braces") for f in findings),
    }


@pytest.mark.parametrize("case", CASES, ids=_ids)
def test_the_hook_reads_each_case_as_the_table_says(case: dict[str, Any], hook_check) -> None:
    verdict = _hook_verdict(hook_check(case["text"]))
    assert verdict == {"header": case["header"], "braces": case["braces"]}, case["text"]


@pytest.mark.parametrize("case", CASES, ids=_ids)
def test_the_engine_reads_each_case_as_the_table_says(case: dict[str, Any], engine_check) -> None:
    codes = {d.code for d in engine_check(case["text"], "case.ivy")}
    verdict = {check: code in codes for check, code in ENGINE_CODES.items()}
    expected = {"header": case["header"], "braces": case["braces"]}
    differs = case.get("engine_differs")
    if differs:
        expected[differs["check"]] = not expected[differs["check"]]
    assert verdict == expected, (differs or {}).get("reason", case["text"])


def _summary_verdict(issues: list[str]) -> dict[str, bool]:
    return {
        "header": any(i.startswith("missing #lang") for i in issues),
        "braces": any(i.startswith("unbalanced braces") for i in issues),
    }


@pytest.mark.parametrize("case", CASES, ids=_ids)
def test_the_summary_reads_each_case_as_the_table_says(
    case: dict[str, Any], summary_check
) -> None:
    verdict = _summary_verdict(summary_check(case["text"]))
    assert verdict == {"header": case["header"], "braces": case["braces"]}, case["text"]


def test_the_table_holds_cases() -> None:
    assert len(CASES) >= 20, "an empty or truncated table would pass every case test vacuously"


def test_every_case_that_differs_names_a_check_and_a_reason() -> None:
    for case in CASES:
        differs = case.get("engine_differs")
        if differs:
            assert differs["check"] in ENGINE_CODES, case["name"]
            assert differs["reason"].strip(), case["name"]
