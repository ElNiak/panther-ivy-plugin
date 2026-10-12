"""The result parser must read the JSON shape Claude Code actually delivers.

``rendered_result.py`` was pinned to the markdown ivy-lsp's formatters
render (``tests/test_rendered_result_roundtrip.py``). On the wire that
markdown never arrives: ivy-lsp attaches the raw result dict as
``structuredContent`` on every dict-returning tool
(``ivy_lsp/mcp/tools/__init__.py:627-634``, since 2026-03-31), and Claude
Code (2.1.260 through 2.1.263) prefers ``structuredContent`` -- it serialises
the dict and drops the text blocks -- so the model and every PostToolUse hook
receive JSON. Observed 2026-09-07 (session ``5d0b8986``): a failing
``ivy_verify`` produced a G4 status hint of UNKNOWN, no ``error`` journal
event, and ``render/tool-result.py`` reported "neither a verdict nor an
error", while the ivy-mcp log showed the server had sent both the
``**Error**`` render and the dict.

These tests feed the parser the three envelope shapes a hook can receive for a
structured result and pin the outcome to what ivy-lsp's own formatters would
have said about the same dict. The shape the runtime actually delivers is the
bare JSON text -- captured 2026-09-07 in session ``f2102acf`` and recorded in
the fixture's provenance note. The ``{content: <json text>, type:
"structuredContent"}`` object the converter builds is kept as a constructed
case because that object does exist upstream (``Ys()`` in the 2.1.263 binary);
only its ``.content`` string reaches a hook. The bare dict covers a caller that
hands the parser an already-decoded result.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
FIXTURE_DIR = PLUGIN_ROOT / "tests" / "fixtures" / "posttooluse"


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
def fmt(monkeypatch: pytest.MonkeyPatch):
    """ivy-lsp's real ``_format_result`` pipeline, from the checkout
    ``tests/_parity.py`` finds."""
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    from ivy_lsp.mcp.tools.formatters import format_error, format_tool_result

    def _render(tool: str, data: dict) -> str:
        # Mirrors ivy_lsp/mcp/tools/__init__.py::_format_result's dispatch.
        if not data.get("success", True):
            return format_error(data)
        return format_tool_result(tool, data)

    return _render


OBSERVED_ERROR = json.loads(
    json.loads(
        (FIXTURE_DIR / "ivy_verify_error_structured.transcript.json").read_text()
    )["tool_response"]
)

VERIFY_PASS = {
    "success": True,
    "isolate": "bgp_connection",
    "duration_seconds": 12.5,
    "check_results": {
        "total": 5,
        "passed": 5,
        "failed": 0,
        "isolate_summary": [{"isolate": "bgp_connection", "status": "PASS"}],
        "failed_checks": [],
    },
}

# ``ivy_verify`` sets ``success`` from ivy_check's exit code
# (``ivy_lsp/mcp/tools/verification.py:358``), so a run with failed checks
# arrives as ``success: false`` and ``_format_result`` routes it to the error
# render -- the ``Failed Checks`` section below is reachable only through the
# dict, never through the markdown a hook could have seen.
VERIFY_FAILED_CHECKS = {
    "success": False,
    "duration_seconds": 12.5,
    "check_results": {
        "total": 5,
        "passed": 3,
        "failed": 2,
        "isolate_summary": [],
        "failed_checks": [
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
        ],
    },
}

COMPILE_PASS = {"success": True, "target": "test", "duration_seconds": 3.25}


def _envelope(data: dict) -> dict:
    return {"content": json.dumps(data), "type": "structuredContent"}


# ------------------------------------------------- the observed failing verify


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(_envelope(OBSERVED_ERROR), id="converter-envelope"),
        pytest.param(json.dumps(OBSERVED_ERROR), id="bare-json-text"),
        pytest.param(OBSERVED_ERROR, id="bare-dict"),
    ],
)
def test_observed_verify_error_is_a_failure_with_its_real_message(parse, shape):
    result = parse(shape, tool="ivy_verify")
    assert result.outcome() == "failed"
    assert result.tool == "ivy_verify"
    assert result.status == "FAIL"
    assert result.error == "ping_application.ivy:5: unknown type: ip.endpoint"
    assert result.error_summary == "ping_application.ivy:5: unknown type: ip.endpoint"
    assert result.kv["Duration"] == "1.09s"
    assert result.failed_isolates == ()
    assert result.fenced_json == OBSERVED_ERROR
    assert result.truncated is False


def test_tool_is_inferred_from_check_results_without_a_hint(parse):
    result = parse(_envelope(OBSERVED_ERROR))
    assert result.tool == "ivy_verify"
    assert result.outcome() == "failed"


# ------------------------------------------------------------ other outcomes


def test_passing_verify_dict_reads_as_pass_with_its_kv(parse):
    result = parse(_envelope(VERIFY_PASS), tool="ivy_verify")
    assert result.outcome() == "passed"
    assert result.status == "PASS"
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
    parse, kind, subjects, expected
):
    """With no ``outcome.subject``, ``Isolate`` is the single checks subject.

    The contract carries ``subject`` only where ``evidence`` cannot say what
    was asked; on a completed run the evaluated isolates are in
    ``evidence.subjects``. Only ``checks`` evidence names isolates, and only
    one name is a single isolate.
    """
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

    result = parse(_envelope(data), tool="ivy_verify")

    assert result.kv.get("Isolate") == expected


def test_failed_checks_populate_isolates_and_counts(parse):
    """The dict keeps the isolates the error render drops."""
    result = parse(_envelope(VERIFY_FAILED_CHECKS), tool="ivy_verify")
    assert result.outcome() == "failed"
    assert result.error == "Unknown error"
    assert result.failed_isolates == ("bgp_connection", "bgp_open")
    assert result.failed_count == 2
    assert result.total_count == 5


def test_compile_hint_uses_the_compile_vocabulary(parse):
    result = parse(_envelope(COMPILE_PASS), tool="ivy_compile")
    assert result.tool == "ivy_compile"
    assert result.status == "SUCCESS"
    assert result.outcome() == "passed"
    assert result.kv["Target"] == "test"


def test_error_response_without_a_message_reads_unknown_error(parse):
    result = parse(_envelope({"success": False}), tool="ivy_verify")
    assert result.outcome() == "failed"
    assert result.error == "Unknown error"


def test_markdown_content_blocks_still_parse_as_before(parse):
    blocks = [{"type": "text", "text": "## Verification: PASS\n**Duration**: 0.38s"}]
    result = parse(blocks)
    assert result.tool == "ivy_verify"
    assert result.outcome() == "passed"
    assert result.fenced_json is None


# ------------------------------------- agreement with ivy-lsp's own formatters


@pytest.mark.parametrize(
    ("tool", "data"),
    [
        pytest.param("ivy_verify", OBSERVED_ERROR, id="verify-error"),
        pytest.param("ivy_verify", VERIFY_PASS, id="verify-pass"),
        pytest.param("ivy_verify", VERIFY_FAILED_CHECKS, id="verify-failed-checks"),
        pytest.param("ivy_compile", COMPILE_PASS, id="compile-pass"),
    ],
)
def test_json_path_agrees_with_the_markdown_path_on_outcome(parse, fmt, tool, data):
    """Same verdict from the dict as from the markdown the server would render.

    Only the outcome is compared: on a failure the markdown route is the error
    render, which carries no isolates, while the dict still does.
    """
    via_json = parse(_envelope(data), tool=tool)
    via_markdown = parse([{"type": "text", "text": fmt(tool, data)}])
    assert via_json.outcome() == via_markdown.outcome()
