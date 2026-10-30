"""The result parser reads the reply Claude Code actually delivers: its reply header.

ivy-lsp sends no ``structuredContent`` on stdio, so the model and every
PostToolUse hook receive the reply's markdown, opening with the reply header
(observed on Claude Code 2.1.312). These tests feed the parser replies rendered
by ivy-lsp's own ``_format_result`` for real result dicts, and pin what the
hooks read from them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests import _parity
from tests._reply import reply_text

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"


@pytest.fixture(autouse=True)
def _pinned_server_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IVY_LSP_NO_CONTEXT_BANNER", "1")
    monkeypatch.delenv("IVY_LSP_RAW_JSON", raising=False)


@pytest.fixture
def parse(monkeypatch: pytest.MonkeyPatch):
    """``unwrap_tool_response`` then ``parse_rendered_result``, as the hooks do."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import unwrap_tool_response
    from lib.hook_utils.rendered_result import parse_rendered_result

    def _parse(raw, tool: str | None = None):
        return parse_rendered_result(unwrap_tool_response(raw), tool=tool)

    return _parse


@pytest.fixture
def reply(monkeypatch: pytest.MonkeyPatch):
    """ivy-lsp's real ``_format_result``, after ``safe_tool``'s outcome default."""
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    from ivy_lsp.mcp import outcome as oc
    from ivy_lsp.mcp.tools import _format_result

    def _render(tool: str, data: dict) -> list[dict]:
        data = dict(data)
        data.setdefault("outcome", oc.default_outcome(tool, data))
        return [{"type": "text", "text": _format_result(tool, data)}]

    return _render


def _verify(summary: list[dict], isolate: str | None = None, **extra) -> dict:
    """A completed ``run_ivy_check`` result with the outcome the engine computes."""
    from lib.outcome_contract import compute_verify_outcome

    passed = sum(e["passed"] for e in summary)
    failed = sum(e["failed"] for e in summary)
    result = {
        "success": failed == 0,
        "diagnostics": [],
        "diagnostic_count": 0,
        "check_results": {
            "total": passed + failed,
            "passed": passed,
            "failed": failed,
            "isolate_summary": summary,
            "failed_checks": [],
        },
        "duration_seconds": 12.5,
        **extra,
    }
    result["outcome"] = compute_verify_outcome(result, isolate)
    return result


def test_observed_verify_error_is_a_failure_with_its_real_message(
    parse, posttooluse_seeds
):
    payload = posttooluse_seeds.payload("ivy_verify_error_structured")
    result = parse(payload["tool_response"], tool="ivy_verify")
    assert result.outcome() == "failed"
    assert result.tool == "ivy_verify"
    assert (result.status, result.reason) == ("FAIL", "diagnostic_error")
    assert result.error == "ping_application.ivy:5: unknown type: ip.endpoint"
    assert result.error_summary == "ping_application.ivy:5: unknown type: ip.endpoint"
    assert result.kv["Duration"] == "1.09s"
    assert result.failed_isolates == ()
    assert result.header is not None
    assert result.truncated is False


def test_the_tool_is_named_by_the_heading_without_a_hint(parse, posttooluse_seeds):
    result = parse(
        posttooluse_seeds.payload("ivy_verify_error_structured")["tool_response"]
    )
    assert result.tool == "ivy_verify"
    assert result.outcome() == "failed"


def test_a_passing_verify_reads_as_pass_with_its_values(parse, reply, monkeypatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    data = _verify(
        [{"name": "bgp_connection", "passed": 5, "failed": 0}], "bgp_connection"
    )
    result = parse(reply("ivy_verify", data), tool="ivy_verify")
    assert result.outcome() == "passed"
    assert result.kv["Isolate"] == "bgp_connection"
    assert result.kv["Duration"] == "12.50s"
    assert result.error is None
    assert result.failed_count is None


@pytest.mark.parametrize(
    ("kind", "subjects", "expected"),
    [
        pytest.param("checks", ["this"], "this", id="one-evaluated-isolate"),
        pytest.param("checks", ["this", "other"], None, id="several-isolates"),
        pytest.param("diagnostics", ["tiny.ivy"], None, id="load-failure-files"),
    ],
)
def test_the_isolate_comes_from_the_one_isolate_the_checks_evaluated(
    parse, monkeypatch, kind, subjects, expected
):
    """With no ``outcome.subject``, ``Isolate`` is the single checks subject.

    The contract carries ``subject`` only where ``evidence`` cannot say what
    was asked; on a completed run the evaluated isolates are in
    ``evidence.subjects``. Only ``checks`` evidence names isolates, and only
    one name is a single isolate.
    """
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib import outcome_contract as oc

    status = oc.FAIL if kind == "diagnostics" else oc.PASS
    outcome = oc.make(
        "ivy_verify",
        status,
        reason="diagnostic_error" if status == oc.FAIL else None,
        evidence_=oc.evidence(
            kind,
            evaluated=2,
            discharged=0 if status == oc.FAIL else 2,
            refuted=2 if status == oc.FAIL else 0,
            subjects=subjects,
        ),
    )
    data = {"success": status == oc.PASS, "duration_seconds": 0.62, "outcome": outcome}

    result = parse(reply_text(data), tool="ivy_verify")

    assert result.kv.get("Isolate") == expected


def test_failed_checks_populate_isolates_and_counts(parse, reply, monkeypatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    data = _verify(
        [
            {"name": "bgp_connection", "passed": 2, "failed": 1},
            {"name": "bgp_open", "passed": 1, "failed": 1},
        ]
    )
    data["check_results"]["failed_checks"] = [
        {
            "isolate": "bgp_connection",
            "action_context": None,
            "checks": [{"file": "bgp_connection.ivy", "line": 42, "type": "invariant"}],
        },
        {
            "isolate": "bgp_open",
            "action_context": "ext:recv",
            "checks": [{"file": "bgp_open.ivy", "line": 17, "type": "assertion"}],
        },
    ]
    result = parse(reply("ivy_verify", data), tool="ivy_verify")
    assert result.outcome() == "failed"
    assert result.error == "2 of 5 check(s) refuted"
    assert result.failed_isolates == ("bgp_connection", "bgp_open")
    assert result.failed_count == 2
    assert result.total_count == 5


def test_a_compile_pass_reads_pass_with_its_target(parse, reply):
    result = parse(
        reply(
            "ivy_compile", {"success": True, "target": "test", "duration_seconds": 3.25}
        ),
        tool="ivy_compile",
    )
    assert result.tool == "ivy_compile"
    assert result.status == "PASS"
    assert result.outcome() == "passed"
    assert result.kv["Target"] == "test"


def test_a_result_that_broke_without_a_message_reads_error(parse, reply):
    """A falsy ``success`` asserts the tool broke, not that the model failed."""
    result = parse(reply("ivy_verify", {"success": False}), tool="ivy_verify")
    assert result.outcome() == "error"
    assert result.error == "unknown error"
