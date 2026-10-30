"""Tests for render/tool-result.py PostToolUse hook.

Every ivy-tools seed here is a content-block list carrying an ivy-lsp reply,
its reply header first, under the FULL MCP tool name PostToolUse actually
delivers: a frozen fixture the engine rendered, or the header the vendored
writer builds for a result dict. The old seeds were ``json.dumps`` of dicts
the server has never sent, under bare tool names the runtime has never used,
so they agreed with the hook and with nothing else.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests import _parity
from tests._reply import reply_blocks

pytestmark = pytest.mark.unit

SCRIPT = str(
    Path(__file__).resolve().parent.parent / "hooks" / "scripts" / "render/tool-result.py"
)
PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)

IVY_TOOLS = "mcp__plugin_panther-ivy-plugin_ivy-tools__"


def run_hook(
    tool_name: str,
    tool_response: object,
    workflow: str | None = None,
    phase: str | None = None,
    tmp_path: Path | None = None,
    tool_input: dict | None = None,
) -> dict | None:
    """Run the hook with given tool result, return parsed JSON or None.

    A dict ``tool_response`` is a result: it is sent as the reply the engine
    writes for it, its reply header as a text block (``tests/_reply.py``).
    Anything else is sent as given.

    ``tool_input`` is the call's arguments, sent only when given: a per-action
    line takes its isolate from it when the detail prefix cannot be read
    (Engine Landing 67 R9).
    """
    if isinstance(tool_response, dict):
        tool_response = reply_blocks(tool_response, tool=tool_name.rsplit("__", 1)[-1])
    # session_id as the runtime always sends it: without one the outcome
    # record's "not written" WARN leads the line (hook-review ticket 44).
    body = {
        "session_id": "render-tool-result-test",
        "tool_name": tool_name,
        "tool_response": tool_response,
    }
    if tool_input is not None:
        body["tool_input"] = tool_input
    input_data = json.dumps(body)
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT

    if workflow and tmp_path:
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir(parents=True, exist_ok=True)
        state_dir = proto_dir / ".panther-ivy"
        state_dir.mkdir(exist_ok=True)
        state = {"workflow": workflow}
        if phase:
            state["phase"] = phase
        (state_dir / "active-workflow").write_text(yaml.safe_dump(state))
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    elif tmp_path:
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir(parents=True, exist_ok=True)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, SCRIPT],
        input=input_data,
        capture_output=True,
        text=True,
        timeout=5,
        env=env,
    )
    assert result.returncode == 0, f"Hook exited {result.returncode}: {result.stderr}"
    if result.stdout.strip():
        return json.loads(result.stdout)
    return None


def _is_noop(out: "dict | None") -> bool:
    """True for the strict-literal `[ivy-noop]` envelope (no additionalContext)."""
    if out is None:
        return False
    if not out.get("systemMessage", "").startswith("[ivy-noop]"):
        return False
    return "additionalContext" not in (out.get("hookSpecificOutput") or {})


class TestToolMatching:
    def test_bare_tool_name_is_not_an_ivy_tools_result(
        self, posttooluse_seeds, tmp_path
    ):
        """PostToolUse delivers the full MCP name; a bare one is not a match."""
        out = run_hook(
            "ivy_verify",
            posttooluse_seeds.payload("ivy_verify_pass")["tool_response"],
            tmp_path=tmp_path,
        )
        assert _is_noop(out)
        assert "unrecognized tool" in out["systemMessage"]

    def test_serena_same_named_tool_is_not_an_ivy_tools_result(
        self, posttooluse_seeds, tmp_path
    ):
        """Serena exposes ``ivy_diagnostics`` too, and renders something else."""
        out = run_hook(
            "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics",
            posttooluse_seeds.payload("ivy_diagnostics_full")["tool_response"],
            tmp_path=tmp_path,
        )
        assert _is_noop(out)
        assert "unrecognized tool" in out["systemMessage"]

    def test_non_rendered_tool_emits_noop(self, tmp_path):
        # Strict-literal scope: every hook invocation emits a status line.
        # Unrecognised tool names produce an [ivy-noop] systemMessage with no
        # additionalContext (nothing for the model to consume).
        out = run_hook("Read", "file contents", tmp_path=tmp_path)
        assert _is_noop(out)


class TestIvyVerifyFormatting:
    def test_verify_pass_default(self, posttooluse_seeds, tmp_path):
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("PASS:")
        assert "0.38s" in ctx

    @pytest.mark.parametrize(
        "workflow", [None, "build", "refine", "review", "triage", "experiment"]
    )
    def test_verify_pass_is_the_same_line_in_every_workflow(
        self, posttooluse_seeds, tmp_path, workflow
    ):
        """The verdict line is data; how a workflow shows it is its overlay's.

        Style-composition map, ticket 07: until 2026-09-23 this line had a
        phrasing per workflow (``Layer verified: … PASS`` under build, a
        table row under review, ``ivy_verify: OK`` under triage).
        """
        text = posttooluse_seeds.text("ivy_verify_pass").replace(
            "**Duration**: 0.38s",
            "**Duration**: 0.38s\n**Isolate**: `bgp_connection`",
        )
        out = run_hook(
            f"{IVY_TOOLS}ivy_verify",
            posttooluse_seeds.blocks(text),
            workflow=workflow,
            tmp_path=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx == "PASS: bgp_connection (0.38s)"

    def test_verify_fail_reports_the_failed_isolates_and_counts(
        self, posttooluse_seeds, tmp_path
    ):
        payload = posttooluse_seeds.payload("ivy_verify_fail_checks")
        out = run_hook(
            payload["tool_name"],
            payload["tool_response"],
            workflow="refine",
            tmp_path=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("FAIL: bgp_connection")
        assert "2/5 checks failed" in ctx
        assert "bgp_open" in ctx

    def test_an_error_envelope_reads_error_not_fail(
        self, posttooluse_seeds, tmp_path
    ):
        """A tool that broke has refuted nothing, and its reply header says so.

        ``_format_result`` routes a falsy ``success`` with a message to
        ``format_error``, and ``safe_tool`` derives ERROR ``internal_error``
        for it, so the line reads ``ERROR``, never ``FAIL``.
        """
        out = run_hook(
            f"{IVY_TOOLS}ivy_verify",
            posttooluse_seeds.blocks(posttooluse_seeds.error_render()),
            workflow="triage",
            tmp_path=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx == (
            "ERROR: * (?) -- internal_error: Unknown error. Nothing was verified, "
            "so no resolution claim is licensed."
        )

    def test_verify_with_neither_verdict_nor_error_says_unknown(self, tmp_path):
        """Unknown is neither pass nor fail -- and it is said, not left silent.

        The model is told it cannot treat the call as either outcome (ticket
        07's ruling; until 2026-09-23 this path emitted nothing).
        """
        out = run_hook(
            f"{IVY_TOOLS}ivy_verify",
            [{"type": "text", "text": "## Something Else\nno verdict here"}],
            tmp_path=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx == "UNKNOWN: * -- the result carried no status the hook could read."
        assert "PASS" not in ctx and "FAIL" not in ctx


class TestIvyCompileFormatting:
    def test_compile_failure_is_the_same_line_in_every_workflow(
        self, posttooluse_seeds, tmp_path
    ):
        payload = posttooluse_seeds.payload("ivy_compile_fail")
        lines = {
            workflow: run_hook(
                payload["tool_name"],
                payload["tool_response"],
                workflow=workflow,
                tmp_path=tmp_path / (workflow or "none"),
            )["hookSpecificOutput"]["additionalContext"]
            for workflow in (None, "build", "refine", "triage")
        }
        assert len(set(lines.values())) == 1, lines

    def test_compile_failure_quotes_the_error_summary(
        self, posttooluse_seeds, tmp_path
    ):
        payload = posttooluse_seeds.payload("ivy_compile_fail")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("FAIL: test (")
        assert "unresolved symbol: hold_time" in ctx

    def test_compile_success_says_pass_not_success(self, posttooluse_seeds, tmp_path):
        """One status, one token: the header's PASS, whatever the heading says.

        ``_format_ivy_compile`` heads a passing compile ``## Compilation:
        SUCCESS``; the verdict line reads the reply header's ``**Outcome**``,
        which the engine's ``_compile_outcome`` derives.
        """
        verification = _parity.import_engine("ivy_lsp.mcp.tools.verification")
        result = {
            "success": True,
            "diagnostics": [],
            "diagnostic_count": 0,
            "target": "test",
            "duration_seconds": 2.25,
        }
        result["outcome"] = verification._compile_outcome(result)
        out = run_hook(
            f"{IVY_TOOLS}ivy_compile",
            reply_blocks(result, "## Compilation: SUCCESS\n**Target**: `test`"),
            workflow="triage",
            tmp_path=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("PASS: test (")


class TestKeyValueSummaryTools:
    """`ivy_coverage` / `ivy_diagnostics` / `ivy_quality` share one path.

    The parser models no verdict for them, so the hook reduces each to a
    one-line digest of the reply header's hook-read values, emitted as the
    user-visible status line with nothing added for the model (the server's
    markdown already reached it). The body's prose (``**Found**``) is the
    formatter's and is not a header value.
    """

    def test_diagnostics_summarises_its_key_value_pairs(
        self, posttooluse_seeds, tmp_path
    ):
        payload = posttooluse_seeds.payload("ivy_diagnostics_full")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        assert out["systemMessage"] == (
            "[ivy-render] ivy_diagnostics: "
            "File=protocol-testing/bgp/bgp_stack/bgp_connection.ivy"
        )
        assert "additionalContext" not in (out.get("hookSpecificOutput") or {})

    def test_quality_summarises_its_key_value_pairs(
        self, posttooluse_seeds, tmp_path
    ):
        """``gate_outcome`` names the protocol as the outcome's subject.

        The parser labels a subject outside the per-action modes ``Isolate``,
        so a quality gate's digest says ``Isolate=bgp`` beside
        ``Protocol=bgp``. Recorded as observed, not endorsed: no reply carried
        the gate's outcome to a hook before the header did.
        """
        payload = posttooluse_seeds.payload("ivy_quality_gate")
        out = run_hook(
            payload["tool_name"],
            payload["tool_response"],
            workflow="review",
            tmp_path=tmp_path,
        )
        assert out["systemMessage"] == (
            "[ivy-render] ivy_quality: Protocol=bgp, Isolate=bgp"
        )

    def test_coverage_stats_renders_no_key_value_pair_at_all(
        self, posttooluse_seeds, tmp_path
    ):
        """A real behaviour drop, recorded deliberately.

        ``_format_coverage_stats`` writes a percentage bar and a prose line;
        it emits no ``**Key**: value`` at column 0, so there is nothing for a
        digest to carry and the hook no-ops.
        """
        payload = posttooluse_seeds.payload("ivy_coverage_stats")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        assert _is_noop(out)


class TestTheShapeTheRuntimeActuallyDelivers:
    """The digest reads the reply the runtime delivers: header values only.

    The reply header carries the values a digest reads, ``file`` and
    ``protocol`` among them, for every tool, and these fixtures are the
    engine's replies for captured dicts.
    """

    @pytest.mark.parametrize(
        "fixture,expected",
        [
            (
                "ivy_diagnostics_structural",
                "[ivy-render] ivy_diagnostics: "
                "File=protocol-testing/bgp/bgp_utils/bgp_time.ivy",
            ),
            (
                "ivy_quality_gate_minimal",
                "[ivy-render] ivy_quality: Protocol=bgp, Isolate=bgp",
            ),
        ],
    )
    def test_a_captured_result_digests_its_header_values(
        self, posttooluse_seeds, tmp_path, fixture, expected
    ):
        payload = posttooluse_seeds.payload(fixture)
        out = run_hook(
            payload["tool_name"],
            payload["tool_response"],
            workflow="review",
            tmp_path=tmp_path,
        )
        assert out["systemMessage"] == expected

    def test_coverage_stats_no_ops(self, posttooluse_seeds, tmp_path):
        """The deliberate drop above is a property of the result.

        A coverage result carries no ``file``/``protocol``/``isolate``/
        ``target``, so its header has no value to digest.
        """
        payload = posttooluse_seeds.payload("ivy_coverage_stats_zero")
        out = run_hook(payload["tool_name"], payload["tool_response"], tmp_path=tmp_path)
        assert _is_noop(out)

    def test_a_compile_failures_real_message_reaches_the_line(
        self, posttooluse_seeds, tmp_path
    ):
        """The header carries what ``format_error``'s line structurally cannot.

        A compile failure names its cause in ``error_summary`` rather than
        ``message``/``error``. The reply header's ``**Detail**`` carries it,
        here ``ping_application.ivy:5: unknown type: ip.endpoint`` from one
        captured ``ivy_compile`` call, and the verdict line quotes it.
        """
        payload = posttooluse_seeds.payload("ivy_compile_error")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx == (
            "FAIL: test (1.20s) -- ping_application.ivy:5: unknown type: ip.endpoint"
        )

    def test_full_diagnostics_digests_the_file_but_not_the_computed_found(
        self, posttooluse_seeds, tmp_path
    ):
        """The header carries the result's own fields, not the formatter's prose.

        ``**Found**: 8 hints`` is composed by the formatter from
        ``error_count``/``warning_count``/``hint_count`` in the body; the
        digest reads header values, so it carries ``File`` alone.
        """
        payload = posttooluse_seeds.payload("ivy_diagnostics_full_hints")
        out = run_hook(
            payload["tool_name"], payload["tool_response"], tmp_path=tmp_path
        )
        assert out["systemMessage"] == (
            "[ivy-render] ivy_diagnostics: "
            "File=protocol-testing/bgp/bgp_utils/bgp_time.ivy"
        )


class TestMalformedInput:
    def test_bad_json_exits_cleanly(self):
        result = subprocess.run(
            [sys.executable, SCRIPT],
            input="not json",
            capture_output=True,
            text=True,
            timeout=5,
            env=os.environ.copy(),
        )
        assert result.returncode == 0

    def test_empty_tool_response_emits_noop(self, tmp_path):
        out = run_hook(f"{IVY_TOOLS}ivy_verify", [], tmp_path=tmp_path)
        assert _is_noop(out)

class TestTimeoutNamesTheIsolate:
    """A timed-out verify must name the isolate it stalled on.

    ``run_ivy_check`` emits no top-level ``isolate`` key. The requested one is
    carried at ``outcome.subject``, which the contract sets exactly on the
    paths where ``evidence`` cannot say what the caller asked about. A reader
    of the top-level key alone names every timeout ``unknown``; the reply
    header carries ``outcome.subject`` as its ``**Subject**`` line.
    """

    @staticmethod
    def _timed_out_payload(isolate: str) -> dict:
        """A timed-out ``run_ivy_check`` result with its real outcome block.

        Built through the vendored contract rather than hand-written, so this
        cannot drift from what the server sends.
        """
        sys.path.insert(0, str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from lib.outcome_contract import compute_verify_outcome

        result = {
            "success": False,
            "diagnostics": [],
            "diagnostic_count": 0,
            "error_summary": "Timed out after 60s",
            "check_results": {
                "total": 0,
                "passed": 0,
                "failed": 0,
                "isolate_summary": [],
                "failed_checks": [],
            },
            "raw_output": "",
            "duration_seconds": 60.0,
            "timed_out": True,
        }
        result["outcome"] = compute_verify_outcome(result, isolate)
        return result

    def test_the_payload_carries_no_top_level_isolate(self):
        """Pin the premise: reading ``isolate`` here can only ever fail."""
        payload = self._timed_out_payload("this")

        assert "isolate" not in payload
        assert payload["outcome"]["subject"] == "this"

    def test_timeout_names_the_requested_isolate(self, tmp_path):
        payload = self._timed_out_payload("this")

        out = run_hook(f"{IVY_TOOLS}ivy_verify", payload, tmp_path=tmp_path)

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("INCOMPLETE: this (")
        assert "unknown" not in ctx

    def test_a_run_that_names_no_isolate_renders_the_journals_sentinel(
        self, tmp_path
    ):
        """With no subject anywhere, the line reads ``*``, not ``unknown``.

        ``*`` is how the journal's ``verify_result`` rows spell "no single
        isolate" (``journaling-writers.md`` §3). The renderer spelled the
        same state ``unknown``, so a reader holding the line beside the row
        saw two vocabularies for one fact.
        """
        payload = self._timed_out_payload("")

        out = run_hook(f"{IVY_TOOLS}ivy_verify", payload, tmp_path=tmp_path)

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("INCOMPLETE: * ("), f"got: {ctx!r}"
        assert "unknown" not in ctx

    def test_timeout_still_licenses_no_resolution_claim(self, tmp_path):
        payload = self._timed_out_payload("bgp_connection")

        out = run_hook(f"{IVY_TOOLS}ivy_verify", payload, tmp_path=tmp_path)

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "bgp_connection" in ctx
        assert "timeout" in ctx
        assert "no resolution claim is licensed" in ctx


class TestVerdictNamesTheEvaluatedIsolate:
    """A verdict names the one isolate the run evaluated, never ``*`` for it.

    The contract leaves ``outcome.subject`` off a completed PASS or FAIL on
    purpose: the isolates whose checks ran are in ``evidence.subjects``, and
    repeating one in ``subject`` would put one fact in two places. The
    renderer read ``subject`` alone, so ``ivy_verify(isolate="this")`` that
    passed reached the model as ``PASS: * (…)`` -- the journal's spelling
    of "no single isolate", for a run that named exactly one.

    The label comes from what the run evaluated, never from what the call
    asked for, and only from ``checks`` evidence: a load failure's evidence
    lists the files the loader complained about, which are not isolates.
    """

    @staticmethod
    def _payload(
        summary: list[dict],
        isolate: str = "",
        *,
        diagnostics: list[dict] | None = None,
    ) -> dict:
        """A completed ``run_ivy_check`` result with its real outcome block.

        Built through the vendored contract, as the timeout payloads above
        are, so it cannot drift from what the server sends.

        Args:
            summary: ``isolate_summary`` entries (``name``, ``passed``,
                ``failed``).
            isolate: The call's ``isolate=``; empty for an un-narrowed run.
            diagnostics: Error diagnostics, for a run the model failed to
                load.
        """
        sys.path.insert(0, str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from lib.outcome_contract import compute_verify_outcome

        passed = sum(e["passed"] for e in summary)
        failed = sum(e["failed"] for e in summary)
        result = {
            "success": failed == 0 and not diagnostics,
            "diagnostics": diagnostics or [],
            "diagnostic_count": len(diagnostics or []),
            "error_summary": f"{passed}/{passed + failed} checks passed",
            "check_results": {
                "total": passed + failed,
                "passed": passed,
                "failed": failed,
                "isolate_summary": summary,
                "failed_checks": [],
            },
            "raw_output": "",
            "duration_seconds": 0.62,
            "timed_out": False,
        }
        result["outcome"] = compute_verify_outcome(result, isolate or None)
        return result

    @staticmethod
    def _line(payload: dict, tmp_path: Path, isolate: str = "") -> str:
        out = run_hook(
            f"{IVY_TOOLS}ivy_verify",
            payload,
            tmp_path=tmp_path,
            tool_input={"isolate": isolate} if isolate else None,
        )
        return out["hookSpecificOutput"]["additionalContext"]

    def test_the_contract_names_the_isolate_only_in_the_evidence(self):
        """Pin the premise: ``subject`` is absent, ``evidence`` has the name."""
        outcome = self._payload([{"name": "this", "passed": 2, "failed": 0}], "this")[
            "outcome"
        ]

        assert "subject" not in outcome
        assert outcome["evidence"]["subjects"] == ["this"]

    def test_a_pass_of_the_requested_isolate_names_it(self, tmp_path):
        """A PASS of the one isolate the call named and the run checked names it."""
        payload = self._payload([{"name": "this", "passed": 2, "failed": 0}], "this")

        line = self._line(payload, tmp_path, "this")

        assert line == "PASS: this (0.62s)", f"got: {line!r}"

    def test_a_failure_of_the_requested_isolate_names_it_and_keeps_the_counts(
        self, tmp_path
    ):
        """A FAIL names the isolate too, and still says how many checks failed."""
        payload = self._payload([{"name": "this", "passed": 1, "failed": 1}], "this")

        line = self._line(payload, tmp_path, "this")

        assert line.startswith("FAIL: this (0.62s) -- "), f"got: {line!r}"
        assert "1/2 checks failed" in line

    def test_an_unnarrowed_run_that_evaluated_one_isolate_names_it(self, tmp_path):
        """The journal's row for this run names the isolate, so the line does too."""
        payload = self._payload([{"name": "this", "passed": 2, "failed": 0}])

        line = self._line(payload, tmp_path)

        assert line == "PASS: this (0.62s)", f"got: {line!r}"

    def test_an_unnarrowed_run_over_several_isolates_keeps_the_sentinel(
        self, tmp_path
    ):
        """Several evaluated isolates are no single one, so the line reads ``*``."""
        payload = self._payload(
            [
                {"name": "this", "passed": 2, "failed": 0},
                {"name": "other", "passed": 1, "failed": 0},
            ]
        )

        line = self._line(payload, tmp_path)

        assert line == "PASS: * (0.62s)", f"got: {line!r}"

    def test_a_load_failure_names_no_file_as_the_isolate(self, tmp_path):
        """A load failure's evidence names files; none of them is an isolate."""
        payload = self._payload(
            [],
            diagnostics=[
                {
                    "file": "tiny.ivy",
                    "line": 3,
                    "severity": "error",
                    "message": "cannot find module",
                }
            ],
        )
        assert payload["outcome"]["evidence"]["kind"] == "diagnostics"
        assert payload["outcome"]["evidence"]["subjects"] == ["tiny.ivy"]

        line = self._line(payload, tmp_path)

        assert line.startswith("FAIL: * ("), f"got: {line!r}"
        assert "tiny.ivy (" not in line


class TestIvyIutTestFormatting:
    """`ivy_iut_test` results reached the model as nothing at all.

    The tool was absent from both VERDICT_FORMATTERS and KV_SUMMARY_TOOLS, so
    the hook no-opped on every IUT run: a conformance failure against a real
    implementation produced no line whatsoever.

    Payloads here are built through ivy-lsp's own ``_verdict_outcome``, the
    function the server actually calls, so they cannot drift from the wire
    shape. No real ivy_iut_test run has ever been captured as a fixture --
    the Docker images are not built -- which is exactly why deriving the
    payload from the producer matters more than usual here.
    """

    @staticmethod
    def _payload(verdict: str, error: str | None = None) -> dict:
        iut_testing = _parity.import_engine("ivy_lsp.mcp.tools.iut_testing")
        _verdict_outcome = iut_testing._verdict_outcome

        payload = {
            "verdict": verdict,
            "test_name": "quic_server_test_stream",
            "iut_name": "picoquic",
            "protocol": "quic",
            "test_stdout": "",
            "test_stderr": "",
            "iut_logs": "",
            "duration_seconds": 12.5,
            "output_dir": "outputs/ivy-iut-1",
            "experiment_summary": {},
            "error": error,
        }
        payload["outcome"] = _verdict_outcome(payload)
        return payload

    def test_a_pass_names_the_test_and_the_implementation(self, tmp_path):
        out = run_hook(
            f"{IVY_TOOLS}ivy_iut_test", self._payload("pass"), tmp_path=tmp_path
        )

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("PASS:")
        assert "quic_server_test_stream" in ctx
        assert "picoquic" in ctx

    def test_a_failure_is_reported_rather_than_dropped(self, tmp_path):
        out = run_hook(
            f"{IVY_TOOLS}ivy_iut_test",
            self._payload("fail"),
            workflow="experiment",
            tmp_path=tmp_path,
        )

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("FAIL:")
        assert "quic_server_test_stream" in ctx

    def test_the_conformance_caveat_lives_in_the_experiment_overlay(self):
        """A verdict belongs to the model-and-environment pair, not the model.

        The renderer said so on an experiment-workflow FAIL until 2026-09-23;
        presentation is now the overlay's (style-composition map, ticket 07),
        so the caveat moved to the experiment overlay and must not be lost.
        """
        overlay = Path(PLUGIN_ROOT) / "styles" / "overlays" / "experiment.md"
        assert "Analyse the trace before concluding the model is wrong" in (
            overlay.read_text()
        )

    def test_a_timeout_names_the_test_and_licenses_nothing(self, tmp_path):
        out = run_hook(
            f"{IVY_TOOLS}ivy_iut_test",
            self._payload("timeout", error="killed after 600s"),
            tmp_path=tmp_path,
        )

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("INCOMPLETE: quic_server_test_stream against picoquic (")
        assert "no resolution claim is licensed" in ctx

    def test_an_error_is_a_non_verdict_too(self, tmp_path):
        out = run_hook(
            f"{IVY_TOOLS}ivy_iut_test",
            self._payload("error", error="docker not running"),
            tmp_path=tmp_path,
        )

        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert ctx.startswith("ERROR: quic_server_test_stream against picoquic (")
        assert "no resolution claim is licensed" in ctx

    def test_triage_gets_the_same_line_as_everyone(self, tmp_path):
        lines = {
            workflow: run_hook(
                f"{IVY_TOOLS}ivy_iut_test",
                self._payload("pass"),
                workflow=workflow,
                tmp_path=tmp_path / (workflow or "none"),
            )["hookSpecificOutput"]["additionalContext"]
            for workflow in (None, "triage", "experiment")
        }
        assert len(set(lines.values())) == 1, lines
        assert lines[None].startswith("PASS: quic_server_test_stream against picoquic (")
