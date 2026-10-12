"""Cross-repo pin: ``parse_rendered_result`` reads ivy-lsp's REAL formatter output.

The ivy-lsp MCP server renders every tool result to markdown before it
leaves the server (``ivy_lsp/mcp/tools/__init__.py::_format_result`` ->
``formatters/*``), so a PostToolUse hook receives content blocks, not the
JSON dict the plugin's consumers were written against. This module is the
pin that stops the plugin's parser and the server's formatters drifting
apart: every case runs the **real** ivy-lsp formatter, wraps its output as
a content-block list, and pushes it through ``unwrap_tool_response`` ->
``parse_rendered_result``. Copies of the markdown would prove nothing.

Import side effects: importing ``ivy_lsp.mcp.tools.formatters`` executes the
parent ``ivy_lsp.mcp.tools`` package, which imports ``mcp``, ``anyio`` and
``ivy_lsp.mcp.client`` at module level. That is a *dependency* chain, not a
side effect -- no server starts, no LSP starts, no thread is spawned, and no
config is read (``get_config`` is imported lazily inside
``_truncate_if_needed``). Verified 2026-09-04: thread count is unchanged
across the import. The module therefore imports normally rather than via
``importlib`` file loading; it does require ivy-lsp's own dependencies to be
installed. Without an ivy-lsp checkout it fails, unless ``IVY_LSP_ABSENT=1``
states the absence (``tests/_parity.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "posttooluse"

# Same locator as tests/test_event_types_parity.py: ivy-lsp is a sibling
# submodule three levels above the plugin root.


@pytest.fixture(autouse=True)
def _pinned_server_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fix the two env vars that change what the server renders.

    ``IVY_LSP_NO_CONTEXT_BANNER`` suppresses the workspace blockquote for
    every case but the banner one. ``IVY_LSP_RAW_JSON`` must be *unset*:
    with it set, ``_format_result`` returns the raw dict instead of markdown
    and the whole pin silently stops testing the formatters.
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
def fmt(monkeypatch: pytest.MonkeyPatch):
    """Import ivy-lsp's real formatters from the checkout ``tests/_parity.py`` finds.

    The path entry is monkeypatch-scoped: the ivy-lsp root carries top-level
    ``tests/``, ``scripts/`` and ``build/`` packages, and leaking it into the
    rest of the session would shadow this plugin's own.
    """
    monkeypatch.syspath_prepend(str(_parity.require_engine()))
    from ivy_lsp.mcp.tools.formatters import _format_generic, format_error
    from ivy_lsp.mcp.tools.formatters.verification import (
        _format_ivy_compile,
        _format_ivy_verify,
    )

    return {
        "verify": _format_ivy_verify,
        "compile": _format_ivy_compile,
        "error": format_error,
        "generic": _format_generic,
    }


# --------------------------------------------------------------- ivy_verify


def test_verify_pass_without_isolate(parser, fmt):
    result = parser(fmt["verify"]({"success": True, "duration_seconds": 0.38}))

    assert result.tool == "ivy_verify"
    assert result.status == "PASS"
    assert result.kv["Duration"] == "0.38s"
    assert "Isolate" not in result.kv
    assert result.failed_isolates == ()
    assert result.error is None
    assert result.truncated is False


def test_verify_pass_with_isolate_strips_backticks(parser, fmt):
    result = parser(
        fmt["verify"](
            {"success": True, "duration_seconds": 1.0, "isolate": "quic_stack"}
        )
    )

    assert result.status == "PASS"
    assert result.kv["Isolate"] == "quic_stack"


def test_verify_fail_reports_every_failed_isolate_and_the_counts(parser, fmt):
    result = parser(
        fmt["verify"](
            {
                "success": False,
                "duration_seconds": 12.5,
                "check_results": {
                    "failed": 2,
                    "total": 5,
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
            }
        )
    )

    assert result.tool == "ivy_verify"
    assert result.status == "FAIL"
    assert result.failed_isolates == ("A", "B")
    assert result.failed_count == 2
    assert result.total_count == 5


def test_verify_error_summary_section_is_captured(parser, fmt):
    result = parser(
        fmt["verify"](
            {
                "success": True,
                "duration_seconds": 0.4,
                "error_summary": "line 3: unresolved symbol\nline 7: sort mismatch",
            }
        )
    )

    assert result.error_summary == "line 3: unresolved symbol\nline 7: sort mismatch"


# -------------------------------------------------------------- ivy_compile


def test_compile_success(parser, fmt):
    result = parser(
        fmt["compile"]({"success": True, "duration_seconds": 4.0, "target": "test"})
    )

    assert result.tool == "ivy_compile"
    assert result.status == "SUCCESS"
    assert result.kv["Target"] == "test"


def test_compile_fail(parser, fmt):
    result = parser(
        fmt["compile"](
            {
                "success": False,
                "duration_seconds": 2.25,
                "error_summary": "error: undefined symbol `foo`",
            }
        )
    )

    assert result.tool == "ivy_compile"
    assert result.status == "FAIL"
    assert result.error_summary == "error: undefined symbol `foo`"


# ------------------------------------------------------- error / generic / truncation


def test_format_error_has_no_heading_and_yields_the_message(parser, fmt):
    result = parser(fmt["error"]({"message": "boom"}))

    assert result.tool is None
    assert result.status is None
    assert result.error == "boom"


@pytest.mark.parametrize(
    "message",
    [
        # ivy_lsp/mcp/tools/__init__.py:687 -- the call timeout.
        "Tool timed out after 30s",
        # ivy_lsp/mcp/tools/__init__.py:566 -- the queue timeout. Note it never
        # says "timed out"; the note line below is its ONLY timeout signal.
        "Tool queued too long (>30s). Other tools may be stuck.",
    ],
)
def test_both_ivy_lsp_timeout_paths_render_the_note_line(parser, fmt, message):
    """Pins the exact text ``PostToolUseSeeds.timeout_render`` reproduces.

    ``record/workflow-error.py`` classifies a timeout from ``result.error``
    OR this note line, and the queue-timeout case is why the second half is
    needed rather than redundant.
    """
    text = fmt["error"](
        {"success": False, "message": message, "timeout": True, "tool": "ivy_verify"}
    )

    assert text == (
        f"**Error** -- {message}\n\nTool `ivy_verify` exceeded its timeout limit."
    )

    result = parser(text)
    assert result.error == message
    assert result.status is None


def test_generic_fence_is_the_only_path_back_to_a_dict(parser, fmt):
    payload = {
        "verdict": "pass",
        "test_name": "t",
        "iut_name": "picoquic",
        "output_dir": "/o",
    }

    result = parser(fmt["generic"](payload))

    assert result.fenced_json == payload


def test_truncated_result_sets_the_flag_and_loses_the_cut_fence(parser, fmt):
    """Drive the server's REAL truncation rather than hand-writing the trailer."""
    from ivy_lsp.infra.config import reset_config
    from ivy_lsp.mcp.tools import _truncate_if_needed

    import os

    previous = os.environ.get("IVY_LSP_MAX_RESULT_CHARS")
    os.environ["IVY_LSP_MAX_RESULT_CHARS"] = "60"
    reset_config()
    try:
        text = _truncate_if_needed(
            fmt["generic"](
                {
                    "verdict": "pass",
                    "test_name": "t",
                    "iut_name": "picoquic",
                    "output_dir": "/o",
                }
            )
        )
    finally:
        if previous is None:
            os.environ.pop("IVY_LSP_MAX_RESULT_CHARS", None)
        else:
            os.environ["IVY_LSP_MAX_RESULT_CHARS"] = previous
        reset_config()

    result = parser(text)

    assert result.truncated is True
    assert result.fenced_json is None


# ------------------------------------------------------------------- banner


def test_heading_is_found_under_the_workspace_banner(parser, fmt, monkeypatch):
    """``format_tool_result`` prepends a blockquote, so ``##`` is not on line 1.

    The autouse fixture sets the suppression variable; this case is the one
    that removes it, so the banner the parser must see through is real.
    """
    monkeypatch.delenv("IVY_LSP_NO_CONTEXT_BANNER", raising=False)
    from ivy_lsp.mcp.tools.formatters import format_tool_result

    text = format_tool_result(
        "ivy_verify",
        {
            "success": True,
            "duration_seconds": 0.38,
            "_context": {"workspace": "bgp", "layers": ["l1"]},
        },
    )
    assert text.startswith("> **Workspace**:")

    result = parser(text)

    assert result.tool == "ivy_verify"
    assert result.status == "PASS"
    assert result.kv["Duration"] == "0.38s"
    # The banner's pairs are NOT kv: `_kv` writes at column 0, the banner is a
    # hand-written blockquote that packs several pairs onto one line.
    assert "Workspace" not in result.kv


# -------------------------------------- what the server ACTUALLY sends on failure


@pytest.mark.parametrize(
    ("tool_name", "data"),
    [
        (
            "ivy_verify",
            {"success": False, "duration_seconds": 12.5, "error_summary": "bad"},
        ),
        (
            "ivy_compile",
            {"success": False, "duration_seconds": 2.25, "error_summary": "bad"},
        ),
    ],
)
def test_a_failing_run_reaches_the_hook_as_its_own_formatter(
    parser, fmt, tool_name, data
):
    """A domain failure renders as its own tool's report, not as a bare error.

    This case has now pinned three different behaviours, and the progression is
    the point:

    1. It asserted ``error == "Unknown error"`` -- a defect written down as a
       contract. ``format_error`` read only ``message``/``error``, and a
       verify/compile failure carries neither; it carries ``error_summary``.
    2. ivy-lsp ``0e0d5d2`` put ``error_summary`` in that chain, so the one field
       surviving the short-circuit finally said something.
    3. The short-circuit itself was the deeper defect. ``success: False``
       conflated an error envelope ("Docker setup failed") with a domain failure
       (a verification that ran and found errors), and routing both to
       ``format_error`` made ``_format_ivy_verify``'s whole failure path dead
       code -- ``## Verification: FAIL``, Diagnostics, Failed Checks and
       Counterexample appear only on a failure, and no failure reached them.

    So a consumer keying off ``status == "FAIL"`` now sees one, which is what it
    always expected to see. The envelope case below keeps the other half honest.
    """
    from ivy_lsp.mcp.tools import _format_result

    result = parser(_format_result(tool_name, data))

    assert result.tool == tool_name
    assert result.status == "FAIL"
    assert result.error_summary == "bad", "the summary must reach the hook"


def test_a_timed_out_run_parses_as_not_run_and_is_neither_pass_nor_fail(parser):
    """A timeout verified nothing, so it must not read as a failure.

    Two of the four distinct real failure shapes in the observability archive
    are 900 s timeouts, and until ivy-lsp ``bb5d549`` they rendered
    `## Verification: FAIL` -- asserting a failure the run never produced, while
    the same payload carried "nothing verified (timed out)".

    `outcome()` lands on "unknown" by construction rather than by a special
    case: NOT_RUN is not in `_PASS_STATUSES`, is not "FAIL", and carries no
    `**Error**` line. The plugin's G4 directive maps "unknown" to an UNKNOWN
    status hint, so the gate still dispatches -- it just stops claiming a
    verdict.
    """
    _format_result = _parity.import_engine("ivy_lsp.mcp.tools")._format_result

    result = parser(
        _format_result(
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
    assert result.status == "NOT_RUN"
    assert result.outcome() == "unknown", "a timeout is not a failure"
    assert result.error_summary == "Timed out after 900.0s"


@pytest.mark.parametrize("tool_name", ["ivy_verify", "ivy_compile"])
def test_an_error_envelope_still_reaches_the_hook_as_format_error(parser, tool_name):
    """An envelope has no per-tool shape, so `format_error` stays right for it.

    The discriminator is the payload, not the tool: `core/verification.py`
    builds a real result with no `message`, while the error paths set one.
    """
    _format_result = _parity.import_engine("ivy_lsp.mcp.tools")._format_result

    result = parser(
        _format_result(
            tool_name, {"success": False, "message": "Docker setup failed (exit 1)"}
        )
    )

    assert result.tool is None
    assert result.status is None
    assert result.error == "Docker setup failed (exit 1)"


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
