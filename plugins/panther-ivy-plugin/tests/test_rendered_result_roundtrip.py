"""Cross-repo pin: ``parse_rendered_result`` reads ivy-lsp's REAL replies.

The ivy-lsp MCP server renders every tool result to markdown that opens with
its reply header (``ivy_lsp/mcp/tools/__init__.py::_format_result`` ->
``formatters/format_reply``), and sends no ``structuredContent`` on stdio, so
a PostToolUse hook receives that reply as content blocks. This module is the
pin that stops the plugin's parser and the server's renderer drifting apart:
every case runs the **real** ivy-lsp rendering, wraps its output as a
content-block list, and pushes it through ``unwrap_tool_response`` ->
``parse_rendered_result``. Copies of the markdown would prove nothing.

Import side effects: importing ``ivy_lsp.mcp.tools`` imports ``mcp``, ``anyio`` and
``ivy_lsp.mcp.client`` at module level. No server starts, no LSP starts, no
thread is spawned (verified 2026-09-04: thread count is unchanged across the
import) and the engine's configuration is not read: the parser session the
package imports reads its lock timeout from ``get_config()`` when a session is
built, not when it is imported. So a case's configuration is built at its
first engine call, from the environment the case set. The module imports
normally rather than via ``importlib`` file loading; it does require ivy-lsp's
own dependencies to be installed. Without an ivy-lsp checkout it fails,
unless ``IVY_LSP_ABSENT=1`` states the absence (``tests/_parity.py``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "posttooluse"


@pytest.fixture(autouse=True)
def _pinned_server_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fix the two env vars that change what the server renders.

    ``IVY_LSP_NO_CONTEXT_BANNER`` suppresses the workspace blockquote for
    every case but the banner one. ``IVY_LSP_RAW_JSON`` must be *unset*:
    with it set, ``_format_result`` returns the raw dict instead of markdown
    and the whole pin silently stops testing the renderer.
    """
    monkeypatch.setenv("IVY_LSP_NO_CONTEXT_BANNER", "1")
    monkeypatch.delenv("IVY_LSP_RAW_JSON", raising=False)


@pytest.fixture
def parser(monkeypatch: pytest.MonkeyPatch):
    """Import the plugin-side parser pair from ``hooks/scripts/lib``."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import unwrap_tool_response
    from lib.hook_utils.rendered_result import parse_rendered_result

    def _roundtrip(text: str):
        """Wrap ``text`` the way the MCP runtime does, then parse it back."""
        return parse_rendered_result(
            unwrap_tool_response([{"type": "text", "text": text}])
        )

    return _roundtrip


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch):
    """ivy-lsp's reply for a result, as the server renders it.

    The handler's outcome first -- ``compute_verify_outcome`` for a verify with
    check results, ``_compile_outcome`` for a compile, else ``safe_tool``'s
    ``default_outcome`` -- then ``_format_result``, which puts the reply header
    on the formatted, cut body. The path entry is monkeypatch-scoped: the
    ivy-lsp root carries top-level ``tests/``, ``scripts/`` and ``build/``
    packages, and leaking it into the rest of the session would shadow this
    plugin's own.
    """
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    from ivy_lsp.mcp import outcome as oc
    from ivy_lsp.mcp.tools import _format_result
    from ivy_lsp.mcp.tools.verification import _compile_outcome

    def _render(tool: str, data: dict) -> str:
        data = dict(data)
        if "outcome" not in data:
            if tool == "ivy_verify" and "check_results" in data:
                data["outcome"] = oc.compute_verify_outcome(data, data.get("isolate"))
            elif tool == "ivy_compile":
                data["outcome"] = _compile_outcome(data)
            else:
                data["outcome"] = oc.default_outcome(tool, data)
        return _format_result(tool, data)

    return _render


_ERROR_DIAGNOSTIC = {"file": "x.ivy", "line": 3, "severity": "error", "message": "bad"}


# --------------------------------------------------------------- ivy_verify


def test_verify_pass_without_isolate(parser, server):
    result = parser(server("ivy_verify", {"success": True, "duration_seconds": 0.38}))

    assert result.tool == "ivy_verify"
    assert result.status == "PASS"
    assert result.kv["Duration"] == "0.38s"
    assert "Isolate" not in result.kv
    assert result.failed_isolates == ()
    assert result.error is None
    assert result.truncated is False


def test_verify_pass_with_isolate(parser, server):
    result = parser(
        server(
            "ivy_verify",
            {"success": True, "duration_seconds": 1.0, "isolate": "quic_stack"},
        )
    )

    assert result.status == "PASS"
    assert result.kv["Isolate"] == "quic_stack"


def test_verify_fail_reports_every_failed_isolate_and_the_counts(parser, server):
    result = parser(
        server(
            "ivy_verify",
            {
                "success": False,
                "duration_seconds": 12.5,
                "check_results": {
                    "failed": 2,
                    "total": 5,
                    "isolate_summary": [
                        {"name": "A", "passed": 1, "failed": 1},
                        {"name": "B", "passed": 2, "failed": 1},
                    ],
                    "failed_checks": [
                        {
                            "isolate": "A",
                            "action_context": None,
                            "checks": [
                                {"file": "x.ivy", "line": 3, "type": "invariant"}
                            ],
                        },
                        {
                            "isolate": "B",
                            "action_context": "ext:recv",
                            "checks": [
                                {"file": "y.ivy", "line": 9, "type": "assertion"},
                                {"file": "y.ivy", "line": 11, "type": "invariant"},
                            ],
                        },
                    ],
                },
            },
        )
    )

    assert result.tool == "ivy_verify"
    assert result.status == "FAIL"
    assert result.failed_isolates == ("A", "B")
    assert result.failed_count == 2
    assert result.total_count == 5


def test_verify_error_summary_section_is_captured(parser, server):
    result = parser(
        server(
            "ivy_verify",
            {
                "success": True,
                "duration_seconds": 0.4,
                "error_summary": "line 3: unresolved symbol\nline 7: sort mismatch",
            },
        )
    )

    assert result.error_summary == "line 3: unresolved symbol\nline 7: sort mismatch"


# -------------------------------------------------------------- ivy_compile


def test_compile_success(parser, server):
    result = parser(
        server(
            "ivy_compile",
            {"success": True, "diagnostics": [], "duration_seconds": 4.0, "target": "test"},
        )
    )

    assert result.tool == "ivy_compile"
    assert result.status == "PASS"
    assert result.kv["Target"] == "test"


def test_compile_fail(parser, server):
    """The summary reaches the hook as the header's Detail, not as a body section.

    The body's ``### Error Summary`` would repeat the header's ``**Detail**``,
    so the engine prints it only when no other field states the summary. Here the outcome's detail does, so ``error`` carries it
    and ``error_summary`` is None.
    """
    result = parser(
        server(
            "ivy_compile",
            {
                "success": False,
                "diagnostics": [_ERROR_DIAGNOSTIC],
                "duration_seconds": 2.25,
                "error_summary": "error: undefined symbol `foo`",
            },
        )
    )

    assert result.tool == "ivy_compile"
    assert result.status == "FAIL"
    assert result.error == "error: undefined symbol `foo`"
    assert result.error_summary is None, "the body must not repeat the header's Detail"


# --------------------------------------------------------------- ivy_iut_test


def test_an_untested_iut_run_reads_incomplete_aborted_with_its_cause(parser, server):
    """``record/workflow-error.py`` tells this row from a time-out by its reason."""
    from ivy_lsp.mcp.tools.iut_testing import _verdict_outcome

    cause = "The tester was still running when graded"
    data = {
        "verdict": "incomplete",
        "test_name": "t",
        "iut_name": "picoquic",
        "protocol": "quic",
        "output_dir": "/o",
        "error": cause,
    }
    result = parser(server("ivy_iut_test", {**data, "outcome": _verdict_outcome(data)}))

    assert (result.status, result.reason) == ("INCOMPLETE", "aborted")
    assert result.error == cause


# ------------------------------------------------- error / timeout / truncation


@pytest.mark.parametrize(
    "message",
    [
        # ivy_lsp/mcp/tools/__init__.py -- the call timeout.
        "Tool timed out after 30s",
        # ivy_lsp/mcp/tools/__init__.py -- the queue timeout. Note it never
        # says "timed out"; the note line below is its ONLY timeout signal.
        "Tool queued too long (>30s). Other tools may be stuck.",
    ],
)
def test_both_ivy_lsp_timeout_paths_render_the_note_line(parser, message):
    """Pins the exact text ``PostToolUseSeeds.timeout_render`` reproduces.

    ``_error_result`` sends the reply header (INCOMPLETE ``timeout``) then
    ``format_error``'s two lines. ``record/workflow-error.py`` classifies a
    timeout from ``result.error`` OR this note line, and the queue-timeout case
    is why the second half is needed rather than redundant.
    """
    tools = _parity.import_engine("ivy_lsp.mcp.tools")
    reply = tools._error_result(
        {"success": False, "message": message, "timeout": True, "tool": "ivy_verify"},
        status="INCOMPLETE",
        reason="timeout",
    )
    text = reply.content[0].text

    assert reply.structuredContent is None
    assert text.endswith(
        f"\n\n**Error** -- {message}\n\nTool `ivy_verify` exceeded its timeout limit."
    )

    result = parser(text)
    assert result.error == message
    assert result.status == "INCOMPLETE"
    assert result.reason == "timeout"


def test_a_truncated_reply_keeps_its_header_whole(
    parser, server, monkeypatch, posttooluse_seeds
):
    """Drive the server's REAL cut rather than hand-writing its closing line.

    ``_format_result`` cuts the body only and puts the header on after the
    cut, so a reply far over ``max_result_chars`` still states every value a
    hook reads, an ``ivy_iut_test`` result's fields among them. No session
    resolves here, so the closing line is the one ``PostToolUseSeeds.truncate``
    builds: this pins that copy against ``_cut_and_close``.
    """
    from ivy_lsp.infra.config import reset_config

    monkeypatch.setenv("IVY_LSP_MAX_RESULT_CHARS", "60")
    reset_config()
    try:
        text = server(
            "ivy_iut_test",
            {
                "verdict": "pass",
                "test_name": "t",
                "iut_name": "picoquic",
                "protocol": "quic",
                "output_dir": "/o",
                "test_stdout": "x" * 500,
                "error": None,
            },
        )
    finally:
        monkeypatch.delenv("IVY_LSP_MAX_RESULT_CHARS")
        reset_config()

    result = parser(text)

    assert result.truncated is True
    assert result.header is not None
    assert result.header["output_dir"] == "/o"
    assert result.kv["Test"] == "t"
    assert result.kv["IUT"] == "picoquic"

    # The seed builder's closing line, for a body as long as the server's.
    closing = re.search(r"\n\n---\n\*Cut at 60 of (\d+) characters\. ", text)
    assert closing is not None, text[-300:]
    header = text.split("\n\n", 1)[0]
    rebuilt = posttooluse_seeds.truncate(
        header + "\n\n" + "x" * int(closing.group(1)), at=60
    )
    assert text[closing.start() :] == rebuilt[len(header) + 2 + 60 :]


# ------------------------------------------------------------------- banner


def test_the_banner_rides_the_header_and_is_not_kv(parser, monkeypatch):
    """The context banner is a header line after the outcome lines, not line 1.

    The autouse fixture sets the suppression variable; this case is the one
    that removes it, so the banner the parser must see through is real.
    """
    monkeypatch.delenv("IVY_LSP_NO_CONTEXT_BANNER", raising=False)
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    from ivy_lsp.mcp.tools.formatters import format_tool_result

    text = format_tool_result(
        "ivy_verify",
        {
            "success": True,
            "duration_seconds": 0.38,
            "_context": {"workspace": "bgp", "layers": ["l1"]},
        },
    )
    assert text.startswith("**Outcome**: PASS\n")
    assert "\n> **Workspace**:" in text.split("\n\n", 1)[0]

    result = parser(text)

    assert result.tool == "ivy_verify"
    assert result.status == "PASS"
    assert result.kv["Duration"] == "0.38s"
    # The banner's pairs are the header's `banner`, NOT kv: the digest and the
    # verdict line read hook values, and the banner is context.
    assert "Workspace" not in result.kv
    assert result.header["banner"]["Workspace"].startswith("bgp")


# -------------------------------------- what the server ACTUALLY sends on failure


@pytest.mark.parametrize(
    ("tool_name", "data"),
    [
        (
            "ivy_verify",
            {
                "success": False,
                "diagnostics": [_ERROR_DIAGNOSTIC],
                "duration_seconds": 12.5,
                "error_summary": "bad",
                "check_results": {
                    "total": 0,
                    "passed": 0,
                    "failed": 0,
                    "isolate_summary": [],
                    "failed_checks": [],
                },
            },
        ),
        (
            "ivy_compile",
            {
                "success": False,
                "diagnostics": [_ERROR_DIAGNOSTIC],
                "duration_seconds": 2.25,
                "error_summary": "bad",
            },
        ),
    ],
)
def test_a_failing_run_reaches_the_hook_as_its_own_formatter(
    parser, server, tool_name, data
):
    """A domain failure renders as its own tool's report, not as a bare error.

    This case has pinned four different behaviours, and the progression is
    the point:

    1. It asserted ``error == "Unknown error"`` -- a defect written down as a
       contract. ``format_error`` read only ``message``/``error``, and a
       verify/compile failure carries neither; it carries ``error_summary``.
    2. ivy-lsp ``0e0d5d2`` put ``error_summary`` in that chain, so the one field
       surviving the short-circuit finally said something.
    3. The short-circuit itself was the deeper defect. ``success: False``
       conflated an error envelope ("File not found: x.ivy") with a domain failure
       (a verification that ran and found errors), and routing both to
       ``format_error`` made ``_format_ivy_verify``'s whole failure path dead
       code.
    4. The reply header states the FAIL the handler derived, so a consumer
       keying off ``status == "FAIL"`` reads it from the header, whatever the
       body's heading says.
    5. The body's ``### Error Summary`` repeated the header's ``**Detail**``,
       so the engine prints it only when no other field states the summary. The summary reaches the hook as ``error``
       (the Detail), and ``error_summary`` is None.
    """
    result = parser(server(tool_name, data))

    assert result.tool == tool_name
    assert result.status == "FAIL"
    assert result.error == "bad", "the summary must reach the hook"
    assert result.error_summary is None, "the body must not repeat the header's Detail"


def test_a_timed_out_run_is_incomplete_and_neither_pass_nor_fail(parser, server):
    """A timeout verified nothing, so it must not read as a failure.

    Two of the four distinct real failure shapes in the observability archive
    are 900 s timeouts, and until ivy-lsp ``bb5d549`` they rendered
    `## Verification: FAIL` -- asserting a failure the run never produced, while
    the same payload carried "nothing verified (timed out)". The reply header
    states INCOMPLETE ``timeout``, and its ``**Detail**`` is the only place
    the summary is stated: the body's
    ``### Error Summary`` repeated it, so the engine prints that section only
    when no other field states the summary.
    """
    result = parser(
        server(
            "ivy_verify",
            {
                "success": False,
                "timed_out": True,
                "duration_seconds": 900.14,
                "error_summary": "Timed out after 900.0s",
            },
        )
    )

    assert result.tool == "ivy_verify"
    assert result.status == "INCOMPLETE"
    assert result.outcome() == "incomplete", "a timeout is not a failure"
    assert result.error == "Timed out after 900.0s"
    assert result.error_summary is None, "the body must not repeat the header's Detail"


@pytest.mark.parametrize("tool_name", ["ivy_verify", "ivy_compile"])
def test_an_error_envelope_reaches_the_hook_as_error(parser, server, tool_name):
    """An envelope has no per-tool shape, so `format_error` stays right for it.

    The discriminator is the payload, not the tool: `mcp/tools/verification.py`
    builds a real result with no `message`, while the error paths set one.
    The header says ERROR: the tool broke, it refuted nothing.
    """
    data = {"success": False, "message": "File not found: x.ivy"}
    tools = _parity.import_engine("ivy_lsp.mcp.tools")
    result = parser(
        tools._format_result(
            tool_name, dict(data, outcome=tools._outcome.default_outcome(tool_name, data))
        )
    )

    assert result.tool is None
    assert result.status == "ERROR"
    assert result.error == "File not found: x.ivy"


# ----------------------------------------------------------------- fixtures


@pytest.mark.parametrize(
    ("name", "expected_tool", "expected_status"),
    [
        ("ivy_verify_pass.transcript.json", "ivy_verify", "PASS"),
        ("ivy_compile_fail.transcript.json", "ivy_compile", "FAIL"),
    ],
)
def test_captured_posttooluse_fixtures_parse(
    parser, name, expected_tool, expected_status
):
    payload = json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))

    assert payload["hook_event_name"] == "PostToolUse"
    assert payload["tool_name"].startswith(
        "mcp__plugin_panther-ivy-plugin_ivy-tools__"
    )
    assert payload["_provenance"]

    from lib.hook_utils import unwrap_tool_response
    from lib.hook_utils.rendered_result import parse_rendered_result

    result = parse_rendered_result(unwrap_tool_response(payload["tool_response"]))

    assert result.tool == expected_tool
    assert result.status == expected_status


# ------------------------------------------- the first-run case's coverage strings

#: The recorded replies ``tests/test_first_run_case.py`` feeds the reviewer, and which of the
#: first-run case's turn-4 strings each holds: every one on a tagged minip; only the manifest's
#: when the tag's one witness is ``require true``; none on an untagged scope, or in the gaps
#: reply, which names no manifest.
FIRST_RUN_REPLIES = [
    ("ivy_coverage_stats_minip_covered", "all"),
    ("ivy_coverage_stats_minip_trivial_tag", "manifest"),
    ("ivy_coverage_stats_minip_untagged", "none"),
    ("ivy_coverage_gaps_minip_covered", "none"),
]


def _turn_four_strings() -> list[str]:
    """The strings the first-run case's turn-4 "reviewed" ending wants in one ``ivy_coverage`` result."""
    case_file = PLUGIN_ROOT / "scripts" / "probe" / "cases" / "first-run.json"
    case = json.loads(case_file.read_text(encoding="utf-8"))
    for turn in case["expect"]["turns"]:
        for branch in turn.get("any_of", []):
            if turn["message"] == 4 and branch["name"] == "reviewed":
                return next(
                    entry["contains"]
                    for entry in branch["tool_results"]
                    if entry["tool"] == "ivy_coverage"
                )
    raise AssertionError("first-run.json has no turn-4 'reviewed' ending reading ivy_coverage")


@pytest.mark.parametrize(
    ("name", "holds"), FIRST_RUN_REPLIES, ids=[name for name, _ in FIRST_RUN_REPLIES]
)
def test_the_first_run_cases_coverage_strings_read_todays_reply(server, name, holds):
    """The case's turn-4 strings are in the stats reply today's engine renders, and only there.

    Engine Landing 154 moved this reply to markdown, and the case kept JSON fragments no reply
    could hold (Workflow Navigation Landing 38). Each recorded ``_result`` is rendered again with
    today's engine, so a formatter change that drops the bar line or the Manifests bullet fails
    here, offline, and not at the go/no-go's paid run; the recorded text the first-run test reads
    must agree with that render.
    """
    payload = json.loads((FIXTURE_DIR / f"{name}.transcript.json").read_text(encoding="utf-8"))
    strings = _turn_four_strings()
    wanted = {
        "all": set(strings),
        "manifest": {s for s in strings if "minip1_requirements.yaml" in s},
        "none": set(),
    }[holds]
    rendered = server("ivy_coverage", payload["_result"])
    recorded = "\n".join(block["text"] for block in payload["tool_response"])

    assert {s for s in strings if s in rendered} == wanted, rendered
    assert {s for s in strings if s in recorded} == wanted, recorded
