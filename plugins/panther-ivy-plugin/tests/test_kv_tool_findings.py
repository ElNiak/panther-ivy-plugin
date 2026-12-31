"""A key/value tool's FAIL is a finding, journalled in the tool's words and never a G6 candidate.

``ivy_quality``'s gate reads FAIL ``gate_failed`` when one of its checks did not
pass, and ``ivy_diagnostics`` reads FAIL ``diagnostic_error`` on an
error-severity diagnostic or an intra-layer collision, and ``ivy_assumptions``'
audit reads FAIL ``diagnostic_error`` when an axiom makes the generated tester
unsolvable or the model it audits does not compile. Each FAIL is the tool
working: it ran and reported something about the spec. ``record/workflow-error.py``
used to journal it as "MCP tool returned failure: <detail>", the words a tool
that broke gets, and every ``error`` row is a knowledge-capture candidate, so a
gate the spec has not met yet asked for a learning at every turn end.

Now the FAIL journals in the tool's own words from ``FINDING_PHRASES`` with
``"finding": true``, and knowledge capture skips a row carrying that marker. The
three tools' ERROR and INCOMPLETE are still tool failures and keep "MCP tool
returned failure". A verdict tool's FAIL is unchanged and stays a candidate.

Any tool's ERROR ``invalid_argument`` carries the marker too, under the words
"MCP tool returned failure": the caller named a parameter or a value the tool does
not take, and a slip in one call is nothing to learn from.

One verdict tool's INCOMPLETE is a finding too: ``ivy_iut_test``'s ``aborted``, a
run that ended without testing the implementation, in the words of
``UNTESTED_IUT_PHRASE``. Its time-outs and cancellations stay tool failures, and
so does another tool's ``aborted``.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._reply import reply_blocks

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RECORD_WORKFLOW_ERROR = str(HOOK_SCRIPTS / "record" / "workflow-error.py")
RENDER_TOOL_RESULT = str(HOOK_SCRIPTS / "render" / "tool-result.py")
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"
_TOOL_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
_SESSION_ID = "kv-finding-test-1"

QUALITY_DETAIL = "1 of 8 gate check(s) failed at level comprehensive: annotations_exist"
DIAGNOSTICS_DETAIL = "1 error diagnostic(s) in m.ivy: Unmatched closing brace"
COLLISIONS_DETAIL = "1 intra-layer collision(s): types.ivy"
AUDIT_FILE = "protocol-testing/bgp/bgp_utils/bgp_type.ivy"
AUDIT_DETAIL = (
    "2 of 3 axiom(s) make the generated tester unsolvable: "
    "bgp_type.ivy:26 total order, bgp_type.ivy:31 total order"
)
NO_SNAPSHOT_DETAIL = (
    "the model did not compile: bgp_type.ivy: line 12: error: unresolved symbol: lt"
)


@pytest.fixture
def parsed_tools(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import parsed_tools

    return parsed_tools


@pytest.fixture
def kc(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.workflow_state import knowledge_capture

    return knowledge_capture


def _result(tool: str, status: str, reason: str, detail: str, **extra: Any) -> dict:
    """A result dict as the engine attaches it, its outcome contract included."""
    return {
        **extra,
        "outcome": {"tool": tool, "status": status, "reason": reason, "detail": detail},
    }


def _audit(trusted: bool, axiom_count: int, outcome: dict) -> dict:
    """An audit-mode reply as the engine returns it: no ``success`` key."""
    axioms = [
        {"label": f"bgp_type.ivy:{26 + i}", "severity": "INFO" if trusted else "ERROR"}
        for i in range(axiom_count)
    ]
    return {
        "axioms": axioms,
        "axiom_count": axiom_count,
        "uninterpreted_sorts": ["bgp_type.asn"],
        "isolates": [],
        "trusted": trusted,
        "summary": (
            f"{axiom_count} axiom(s) reviewed; no divergent shapes found."
            if trusted
            else AUDIT_DETAIL
        ),
        "file": AUDIT_FILE,
        "mode": "audit",
        "outcome": {"tool": "ivy_assumptions", **outcome},
    }


def _error_payloads(tool: str, result: dict) -> "list[dict]":
    """Drive ``record/workflow-error.py`` once and return its ``error`` payloads."""
    with tempfile.TemporaryDirectory() as tmpdir:
        state_dir = Path(tmpdir) / "protocol-testing" / "bgp" / ".panther-ivy"
        state_dir.mkdir(parents=True)
        (state_dir / "active-workflow").write_text(
            yaml.safe_dump(
                {
                    "workflow": "review",
                    "phase": "1",
                    "started": "2026-01-01T00:00:00+00:00",
                    "session_id": _SESSION_ID,
                }
            )
        )
        run_hook_script(
            RECORD_WORKFLOW_ERROR,
            {
                "session_id": _SESSION_ID,
                "tool_name": _TOOL_PREFIX + tool,
                "tool_input": {"protocol": "bgp"},
                "tool_response": reply_blocks(result),
            },
            env={"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), "IVY_WORKSPACE_ROOT": tmpdir},
            timeout=10,
        )
        journal = state_dir / "workflow-journal.yaml"
        entries = yaml.safe_load(journal.read_text()) if journal.exists() else []
        return [e["payload"] for e in entries or [] if e["type"] == "error"]


# ---------------------------------------------------------------- the phrase table


def test_the_finding_phrases_name_four_key_value_tools(parsed_tools):
    assert dict(parsed_tools.FINDING_PHRASES) == {
        "ivy_quality": "the quality gate failed",
        "ivy_diagnostics": "diagnostics found errors",
        "ivy_assumptions": "the assumptions audit failed",
        "ivy_manifest": "the manifest validation failed",
    }
    assert set(parsed_tools.FINDING_PHRASES) <= parsed_tools.KV_SUMMARY_TOOLS
    assert not set(parsed_tools.FINDING_PHRASES) & parsed_tools.VERDICT_TOOLS


def test_a_finding_tool_stays_a_key_value_tool(parsed_tools):
    """The table is no verdict list: the digest and the parsed list are unchanged."""
    assert parsed_tools.VERDICT_TOOLS == set(parsed_tools.FAILURE_PHRASES)
    assert parsed_tools.KV_SUMMARY_TOOLS == {
        "ivy_coverage", "ivy_diagnostics", "ivy_quality", "ivy_assumptions", "ivy_manifest"
    }
    assert "ivy_coverage" not in parsed_tools.FINDING_PHRASES


def test_the_journal_writer_reads_the_table(monkeypatch, parsed_tools):
    import importlib.util

    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "record_workflow_error_findings", RECORD_WORKFLOW_ERROR
    )
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)
    assert writer.FINDING_PHRASES is parsed_tools.FINDING_PHRASES
    assert writer.UNTESTED_IUT_PHRASE is parsed_tools.UNTESTED_IUT_PHRASE


# ---------------------------------------------------------------- the journal


@pytest.mark.parametrize(
    ("tool", "result", "pattern"),
    [
        (
            "ivy_quality",
            _result("ivy_quality", "FAIL", "gate_failed", QUALITY_DETAIL, passed=False),
            f"the quality gate failed: {QUALITY_DETAIL}",
        ),
        (
            "ivy_diagnostics",
            _result("ivy_diagnostics", "FAIL", "diagnostic_error", DIAGNOSTICS_DETAIL, success=True),
            f"diagnostics found errors: {DIAGNOSTICS_DETAIL}",
        ),
        (
            "ivy_diagnostics",
            _result("ivy_diagnostics", "FAIL", "diagnostic_error", COLLISIONS_DETAIL, total_collisions=2),
            f"diagnostics found errors: {COLLISIONS_DETAIL}",
        ),
        (
            "ivy_assumptions",
            _audit(False, 3, {"status": "FAIL", "reason": "diagnostic_error", "detail": AUDIT_DETAIL}),
            f"the assumptions audit failed: {AUDIT_DETAIL}",
        ),
        (
            "ivy_assumptions",
            _result("ivy_assumptions", "FAIL", "diagnostic_error", NO_SNAPSHOT_DETAIL),
            f"the assumptions audit failed: {NO_SNAPSHOT_DETAIL}",
        ),
    ],
    ids=[
        "quality-gate",
        "diagnostics-structural",
        "diagnostics-collisions",
        "assumptions-untrusted",
        "assumptions-no-snapshot",
    ],
)
def test_a_key_value_tools_fail_journals_a_finding_in_its_words(tool, result, pattern):
    assert _error_payloads(tool, result) == [
        {"pattern": pattern, "tool": tool, "recoverable": True, "finding": True}
    ]


def test_a_finding_whose_detail_says_timed_out_is_still_a_finding():
    """The timed-out heuristic is for a tool that broke; a FAIL is never a timeout."""
    detail = "1 error diagnostic(s) in m.ivy: the handshake timed out before open"
    (payload,) = _error_payloads(
        "ivy_diagnostics", _result("ivy_diagnostics", "FAIL", "diagnostic_error", detail)
    )
    assert payload["pattern"] == f"diagnostics found errors: {detail}"
    assert payload["finding"] is True


@pytest.mark.parametrize(
    ("tool", "status", "reason", "detail"),
    [
        ("ivy_quality", "ERROR", "no_files_matched",
         "no .ivy file under root /ws matches protocol-testing/bgp/ (discovery returned 0 files)"),
        ("ivy_diagnostics", "INCOMPLETE", "resolver_unavailable",
         "no include resolver in this process; 2 includes unchecked"),
        ("ivy_diagnostics", "INCOMPLETE", "still_computing", "the semantic model is still building"),
        ("ivy_diagnostics", "ERROR", "internal_error", "the lexer layer raised: boom"),
        ("ivy_diagnostics", "ERROR", "no_files_matched", "no staged basename to check"),
    ],
)
def test_an_error_or_incomplete_is_still_a_tool_failure(tool, status, reason, detail):
    assert _error_payloads(tool, _result(tool, status, reason, detail, success=False)) == [
        {"pattern": f"MCP tool returned failure: {detail}", "tool": tool, "recoverable": True}
    ]


@pytest.mark.parametrize(
    ("status", "reason", "detail"),
    [
        ("ERROR", "internal_error", "no compile manager in this process"),
        ("ERROR", "file_not_found", "no such file: protocol-testing/bgp/missing.ivy"),
        ("INCOMPLETE", "queue_timeout", "the compile waited in the queue past its budget"),
        ("INCOMPLETE", "aborted", "the compile died: Exit code -9"),
    ],
)
def test_the_audits_error_or_incomplete_is_still_a_tool_failure(status, reason, detail):
    """The engine adds no ``success`` key to the audit's reply, so none is sent here."""
    assert _error_payloads(
        "ivy_assumptions", _result("ivy_assumptions", status, reason, detail)
    ) == [
        {
            "pattern": f"MCP tool returned failure: {detail}",
            "tool": "ivy_assumptions",
            "recoverable": True,
        }
    ]


def test_a_trusted_audit_journals_nothing():
    assert _error_payloads(
        "ivy_assumptions",
        _audit(True, 0, {"status": "PASS", "reason": "", "detail": "0 axiom(s) reviewed"}),
    ) == []


def test_a_pre_contract_failure_of_a_finding_tool_is_still_a_tool_failure():
    """A dict with no outcome and a false ``success`` is a tool that broke, not a finding."""
    assert _error_payloads(
        "ivy_quality", {"success": False, "message": "protocol is required for mode='gate'"}
    ) == [
        {
            "pattern": "MCP tool returned failure: protocol is required for mode='gate'",
            "tool": "ivy_quality",
            "recoverable": True,
        }
    ]


def test_a_finding_tools_pass_journals_nothing():
    assert _error_payloads(
        "ivy_quality",
        _result("ivy_quality", "PASS", "", "all 8 gate check(s) passed at level comprehensive"),
    ) == []


def test_a_verdict_tools_fail_is_unchanged_and_no_finding():
    detail = "bgp_open.ivy: line 42: error: unresolved symbol: hold_time"
    assert _error_payloads(
        "ivy_compile",
        _result("ivy_compile", "FAIL", "diagnostic_error", detail, success=False),
    ) == [
        {"pattern": f"compilation failed: {detail}", "tool": "ivy_compile", "recoverable": True}
    ]


# ---------------------------------------------------------------- a refused argument


@pytest.mark.parametrize(
    ("tool", "detail"),
    [
        ("ivy_quality", "Unknown gate_level 'strict'. Valid levels: ['minimal', 'standard']"),
        ("ivy_verify", "Invalid 'isolate' 'nope': Ivy finds no isolate of that name."),
        ("ivy_compile", "Invalid 'target' 'x': ivyc takes the target impl, gen or test."),
        ("ivy_iut_test", "Invalid 'timeout': 0 s leaves ivy_iut_test no time to run."),
        ("ivy_coverage", "Invalid 'relative_path': Path escapes workspace root: ../x"),
        ("ivy_manifest", "rfc_source is required for mode='refresh'"),
    ],
)
def test_a_refused_argument_is_journalled_and_is_no_lesson(tool, detail):
    """The caller's own slip: the row stays, marked so that knowledge capture skips it.

    One detail names ``timeout``, which the timed-out heuristic matches: a refused
    ``timeout`` is a refusal, never a call that ran out of time.
    """
    result = _result(tool, "ERROR", "invalid_argument", detail, success=False)
    assert _error_payloads(tool, result) == [
        {
            "pattern": f"MCP tool returned failure: {detail}",
            "tool": tool,
            "recoverable": True,
            "finding": True,
        }
    ]


@pytest.mark.parametrize(
    ("tool", "reason", "detail"),
    [
        ("ivy_verify", "file_not_found", "File not found: protocol-testing/bgp/gone.ivy"),
        ("ivy_verify", "ivy_crashed", "KeyError: 'bgp_open'"),
        ("ivy_compile", "ivy_crashed", "RecursionError: maximum recursion depth exceeded"),
        ("ivy_compile", "internal_error", "Internal error in ivy_compile: boom"),
    ],
)
def test_a_missing_file_a_crash_and_a_server_fault_are_still_lessons(tool, reason, detail):
    """Only the refused argument is set apart; the other ERROR rows stay candidates."""
    assert _error_payloads(tool, _result(tool, "ERROR", reason, detail)) == [
        {"pattern": f"MCP tool returned failure: {detail}", "tool": tool, "recoverable": True}
    ]


# ---------------------------------------------------------------- an untested run


@pytest.mark.parametrize(
    "cause",
    [
        "The tester was still running when graded",
        "The tester exited 124 after test_completed: its run timeout cut it off",
        "the implementation timed out before the tester's first message",
    ],
)
def test_an_iut_run_that_tested_nothing_journals_a_finding(cause):
    """A cause that mentions a time-out is still the run's cause, never the call's."""
    result = _result("ivy_iut_test", "INCOMPLETE", "aborted", cause)
    assert _error_payloads("ivy_iut_test", result) == [
        {
            "pattern": f"the run did not test the implementation: {cause}",
            "tool": "ivy_iut_test",
            "recoverable": True,
            "finding": True,
        }
    ]


@pytest.mark.parametrize(
    ("tool", "status", "reason", "detail", "pattern"),
    [
        ("ivy_iut_test", "INCOMPLETE", "timeout", "Timeout exceeded",
         "Operation timed out"),
        ("ivy_iut_test", "INCOMPLETE", "cancelled", "cancelled by user",
         "MCP tool returned failure: cancelled by user"),
        ("ivy_iut_test", "ERROR", "internal_error", "no grade and no tester output",
         "MCP tool returned failure: no grade and no tester output"),
        ("ivy_iut_test", "FAIL", "check_failed", "t failed against frr_bgp",
         "the run failed against the implementation: t failed against frr_bgp"),
        ("ivy_compile", "INCOMPLETE", "aborted", "the compile died",
         "MCP tool returned failure: the compile died"),
    ],
)
def test_no_other_ending_is_an_untested_implementation(
    tool, status, reason, detail, pattern
):
    assert _error_payloads(tool, _result(tool, status, reason, detail)) == [
        {"pattern": pattern, "tool": tool, "recoverable": True}
    ]


# ---------------------------------------------------------------- knowledge capture


def _row(ts: str, **payload: Any) -> dict:
    return {"ts": ts, "type": "error", "payload": payload}


def test_a_finding_row_is_never_a_candidate(kc):
    journal = [
        _row(
            "2026-05-05T12:00:10Z",
            pattern=f"the quality gate failed: {QUALITY_DETAIL}",
            tool="ivy_quality",
            recoverable=True,
            finding=True,
        )
    ]
    assert kc.extract_candidates(journal, since_ts="", until_ts="2026-05-05T12:01:00Z") == []


def test_a_row_without_the_marker_is_still_a_candidate(kc):
    """The skip keys on the marker: neither the tool nor the pattern decides it."""
    journal = [
        _row(
            "2026-05-05T12:00:10Z",
            pattern="compilation failed: bgp_open.ivy: line 42: unresolved symbol",
            tool="ivy_compile",
            recoverable=True,
        ),
        _row(
            "2026-05-05T12:00:20Z",
            pattern="MCP tool returned failure: no staged basename to check",
            tool="ivy_diagnostics",
            recoverable=True,
        ),
    ]
    cands = kc.extract_candidates(journal, since_ts="", until_ts="2026-05-05T12:01:00Z")
    assert [c["summary"] for c in cands] == [
        "compilation failed: bgp_open.ivy: line 42: unresolved symbol",
        "MCP tool returned failure: no staged basename to check",
    ]


def test_the_hooks_rows_reach_knowledge_capture_as_written(kc):
    """End to end: findings and a refused argument are skipped, a FAIL and a crash kept."""
    journal = [
        {"ts": f"2026-05-05T12:00:{10 + i}Z", "type": "error", "payload": payload}
        for i, payload in enumerate(
            _error_payloads(
                "ivy_quality",
                _result("ivy_quality", "FAIL", "gate_failed", QUALITY_DETAIL),
            )
            + _error_payloads(
                "ivy_assumptions",
                _audit(False, 3, {"status": "FAIL", "reason": "diagnostic_error", "detail": AUDIT_DETAIL}),
            )
            + _error_payloads(
                "ivy_iut_test",
                _result("ivy_iut_test", "INCOMPLETE", "aborted", "The compile failed"),
            )
            + _error_payloads(
                "ivy_verify",
                _result("ivy_verify", "ERROR", "invalid_argument", "Invalid 'isolate' 'x'"),
            )
            + _error_payloads(
                "ivy_verify",
                _result("ivy_verify", "ERROR", "ivy_crashed", "KeyError: 'x'"),
            )
            + _error_payloads(
                "ivy_compile",
                _result("ivy_compile", "FAIL", "diagnostic_error", "x.ivy: line 1: error"),
            )
        )
    ]
    cands = kc.extract_candidates(journal, since_ts="", until_ts="2026-05-05T12:01:00Z")
    assert [c["summary"] for c in cands] == [
        "MCP tool returned failure: KeyError: 'x'",
        "compilation failed: x.ivy: line 1: error",
    ]


# ---------------------------------------------------------------- the hook registration


def test_the_parsed_tools_matcher_runs_on_the_audit():
    """The three parsed-tool hooks share one matcher, and the audit must reach it."""
    import re

    entries = json.loads(HOOKS_JSON.read_text())["hooks"]["PostToolUse"]
    (matcher,) = [
        entry["matcher"]
        for entry in entries
        if any(h["command"].endswith('/record/workflow-error.py"') for h in entry["hooks"])
    ]
    assert re.fullmatch(matcher, _TOOL_PREFIX + "ivy_assumptions")
    assert re.fullmatch(matcher, _TOOL_PREFIX + "ivy_compile")


# ---------------------------------------------------------------- the digest


def _digest(result: dict) -> "str | None":
    """Drive ``render/tool-result.py`` once and return its status line."""
    out = run_hook_script(
        RENDER_TOOL_RESULT,
        {
            "session_id": _SESSION_ID,
            "tool_name": _TOOL_PREFIX + "ivy_assumptions",
            "tool_input": {"relative_path": AUDIT_FILE, "mode": "audit"},
            "tool_response": reply_blocks(result),
        },
        env={"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)},
        timeout=10,
    )
    return out.get("systemMessage")


def test_the_digest_names_an_untrusted_audit():
    """``trusted`` is read by presence: a false one is shown, not dropped."""
    result = _audit(
        False, 2, {"status": "FAIL", "reason": "diagnostic_error", "detail": AUDIT_DETAIL}
    )
    assert _digest(result) == (
        f"[ivy-render] ivy_assumptions: File={AUDIT_FILE}, Trusted=False, Axioms=2"
    )


def test_the_digest_shows_a_zero_axiom_count():
    """``axiom_count`` is read by presence: an audit of no axiom shows zero."""
    result = _audit(True, 0, {"status": "PASS", "reason": "", "detail": "0 axiom(s) reviewed"})
    assert _digest(result) == (
        f"[ivy-render] ivy_assumptions: File={AUDIT_FILE}, Trusted=True, Axioms=0"
    )


def test_a_list_reply_names_its_axioms_and_no_trust():
    """List mode returns no ``trusted`` key, so the digest names no trust."""
    result = _audit(True, 3, {"status": "PASS", "reason": "", "detail": "3 axiom(s)"})
    del result["trusted"], result["summary"]
    result["mode"] = "list"
    assert _digest(result) == f"[ivy-render] ivy_assumptions: File={AUDIT_FILE}, Axioms=3"
