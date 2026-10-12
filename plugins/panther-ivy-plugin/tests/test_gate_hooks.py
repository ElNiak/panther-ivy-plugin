#!/usr/bin/env python3
"""Tests for adversarial-gate dispatch hooks (G2-G5).

Verifies the trigger-detector hooks emit the expected `additionalContext`
directive when their conditions are met and stay silent otherwise. Also
verifies they write `gate_dispatched` breadcrumbs to the workflow journal.

After PR3, G2/G3/G5 are dispatched via the parametric runner
`posttooluse/gates/run-gate.py --id g{2,3,5}` (logic in
`posttooluse/gates/gate_handlers.py`). G4 remains in
`record/workflow-error.py` (not collapsed; G4 is a verify-time gate
not part of the G2/G3/G5 pattern).
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from hooks.scripts.posttooluse.gates import gate_handlers as gh

PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)
SCRIPTS = Path(PLUGIN_ROOT) / "hooks" / "scripts"

RUN_GATE = str(SCRIPTS / "posttooluse/gates/run-gate.py")
RECORD_WORKFLOW_ERROR = str(SCRIPTS / "record/workflow-error.py")
#: The session every fixture flag is stamped with and every payload carries.
_SESSION_ID = "gate-test-1"


def _run(
    script: str,
    payload: dict,
    *,
    extra_argv: "list[str] | None" = None,
    env_overrides: "dict[str, str] | None" = None,
) -> "dict | None":
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
    env.pop("IVY_WORKSPACE_ROOT", None)
    if env_overrides:
        env.update(env_overrides)
    cmd = [sys.executable, script]
    if extra_argv:
        cmd.extend(extra_argv)
    # Every payload is this session's: a writer files by the flag its session
    # owns (journal map ticket 16), and `_make_workspace` stamps that flag.
    body = dict(payload)
    body.setdefault("session_id", _SESSION_ID)
    result = subprocess.run(
        cmd,
        input=json.dumps(body),
        capture_output=True,
        text=True,
        timeout=5,
        env=env,
    )
    assert result.returncode == 0, f"{script} exited {result.returncode}: {result.stderr}"
    if result.stdout.strip():
        return json.loads(result.stdout)
    return None


def _make_workspace(tmpdir: str, *, workflow: str, phase: str, methodology: str = "nct", scaffold_state: bool = True) -> "dict[str, str]":
    """Create an Ivy-workspace skeleton inside tmpdir.

    Layout:
      tmpdir/
        protocol-testing/
          bgp/
            .panther-ivy/
              active-workflow      (yaml)
              build-state.yaml     (yaml, if scaffold_state=True)
            bgp_stack/
              bgp_open.ivy         (placeholder layer file)
            bgp_tests/
              bgp_server_test_session.ivy  (placeholder test spec)
    """
    proto = Path(tmpdir) / "protocol-testing" / "bgp"
    state_dir = proto / ".panther-ivy"
    state_dir.mkdir(parents=True)
    with open(state_dir / "active-workflow", "w") as f:
        yaml.safe_dump(
            {"workflow": workflow, "phase": phase,
             "started": "2026-01-01T00:00:00+00:00",
             "session_id": _SESSION_ID},
            f,
        )
    if scaffold_state:
        with open(state_dir / "build-state.yaml", "w") as f:
            yaml.safe_dump(
                {"workflow": workflow, "protocol": "bgp", "methodology": methodology,
                 "started": "2026-01-01T00:00:00+00:00",
                 "layers": {"bgp_open": {"file": "bgp_stack/bgp_open.ivy", "status": "pending"}}},
                f,
            )
    layer_dir = proto / "bgp_stack"
    layer_dir.mkdir()
    layer_file = layer_dir / "bgp_open.ivy"
    layer_file.write_text("#lang ivy1.7\n")
    test_dir = proto / "bgp_tests"
    test_dir.mkdir()
    test_file = test_dir / "bgp_server_test_session.ivy"
    test_file.write_text("#lang ivy1.7\n")
    return {
        "tmpdir": tmpdir,
        "protocol_dir": str(proto),
        "layer_file": str(layer_file),
        "test_file": str(test_file),
        "journal": str(state_dir / "workflow-journal.yaml"),
    }


def _read_journal(path: str) -> "list[dict[str, Any]]":
    if not os.path.exists(path):
        return []
    with open(path) as f:
        data = yaml.safe_load(f)
    return data or []


# ----- posttooluse/gates/run-gate.py --id g2 (G2 modeling) -----

def test_g2_emits_on_layer_edit_during_build():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G2 modeling gate]" in ctx
        assert "g2_modeling.md" in ctx
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g2" for e in events)


def _is_noop_envelope(out: "dict | None") -> bool:
    """True for the strict-literal `[ivy-noop]` envelope (no additionalContext)."""
    if out is None:
        return False
    sm = out.get("systemMessage", "")
    if not sm.startswith("[ivy-noop]"):
        return False
    hook = out.get("hookSpecificOutput") or {}
    return "additionalContext" not in hook


def test_g2_silent_on_test_spec_edit():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g2_silent_when_no_workflow():
    with tempfile.TemporaryDirectory() as tmpdir:
        proto = Path(tmpdir) / "protocol-testing" / "bgp"
        (proto / "bgp_stack").mkdir(parents=True)
        layer = proto / "bgp_stack" / "bgp_open.ivy"
        layer.write_text("#lang ivy1.7\n")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": str(layer)}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


# ----- posttooluse/gates/run-gate.py --id g3 (G3 test-spec) -----

def test_g3_emits_on_test_spec_edit_during_build():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G3 test-spec gate]" in ctx
        assert "g3_testspec.md" in ctx
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g3" for e in events)


def test_g3_silent_on_layer_edit():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


# ----- G2 and G3 follow the edit, not one workflow -----

_EDIT_GATES = [
    ("g2", "layer_file", "[G2 modeling gate]"),
    ("g3", "test_file", "[G3 test-spec gate]"),
]


@pytest.mark.parametrize("gate,target,marker", _EDIT_GATES)
@pytest.mark.parametrize("workflow", ["build", "refine", "review"])
def test_an_edit_gate_fires_under_every_workflow_that_edits_model_code(
    gate, target, marker, workflow
):
    """A model edit is audited wherever it is made.

    Tied to one workflow, the gate let a fix applied during refine or review
    reach no critic. The directive names the workflow that is active, because
    the same text is delivered under three.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow=workflow, phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws[target]}},
            extra_argv=["--id", gate],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert marker in ctx
        assert f"`{workflow}` workflow is active" in ctx
        events = _read_journal(ws["journal"])
        assert any(
            e["type"] == "gate_dispatched" and e["payload"]["gate"] == gate for e in events
        )


@pytest.mark.parametrize("gate,target,marker", _EDIT_GATES)
@pytest.mark.parametrize("workflow", ["triage", "experiment", "scaffold"])
def test_an_edit_gate_skips_outside_the_edit_path_workflows(gate, target, marker, workflow):
    """Outside build, refine and review the gate records nothing and says why.

    Triage and experiment author no model code. ``scaffold`` is not a workflow
    name, so a flag that still carries it gates nothing.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow=workflow, phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws[target]}},
            extra_argv=["--id", gate],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert workflow in out["systemMessage"], out["systemMessage"]
        assert not any(e["type"] == "gate_dispatched" for e in _read_journal(ws["journal"]))


# ----- posttooluse/gates/run-gate.py --id g5 (G5 trace-analysis) -----

IVY_VERIFY = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify"
IVY_COMPILE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile"
IVY_IUT_TEST = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test"
SERENA_DIAGNOSTICS = "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics"


@pytest.mark.parametrize("delivery", ["wire", "markdown"])
def test_g5_emits_on_iut_test_completion(posttooluse_seeds, delivery):
    """G5 must fire on both shapes a hook can receive for an ivy_iut_test result.

    ``wire`` is what the runtime actually delivers: ivy-lsp attaches the
    result dict as ``structuredContent`` and Claude Code hands hooks
    ``JSON.stringify`` of it, dropping the text blocks (captured 2026-09-07,
    session ``f2102acf``). ``markdown`` is the fenced render a server without
    ``structuredContent`` would send, which ``_first_json_object`` still has
    to decode. Both reach ``parse_g5`` through ``fenced_json``, so the gate's
    artifacts must come out identical -- this case is what pins that, since
    every other G5 test drives the markdown path alone.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        output_dir = str(Path(tmpdir) / "outputs" / "run-001")
        if delivery == "wire":
            tool_response = posttooluse_seeds.wire(
                "ivy_iut_test_fail", output_dir=output_dir
            )
        else:
            tool_response = posttooluse_seeds.blocks(
                posttooluse_seeds.fence("ivy_iut_test_fail", output_dir=output_dir)
            )
        out = _run(
            RUN_GATE,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": tool_response},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G5 trace-analysis gate]" in ctx
        assert "g5_trace.md" in ctx
        assert "must NOT invoke `ivy_iut_test`" in ctx
        events = _read_journal(ws["journal"])
        g5 = [e for e in events
              if e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g5"]
        assert g5
        assert g5[0]["payload"]["artifact"] == str(Path(tmpdir) / "outputs" / "run-001")
        assert g5[0]["payload"]["artifacts"]["verdict"] == "fail"
        assert g5[0]["payload"]["artifacts"]["test_name"] == "bgp_server_test_session"
        assert g5[0]["payload"]["artifacts"]["iut_name"] == "frr_bgp"


def test_g5_survives_a_non_dict_experiment_summary(capsys):
    """A scalar where a dict was expected must not crash the directive.

    ``experiment_summary`` comes from the tool's own output, so its shape
    is not guaranteed. The read happens *after* the ``gate_dispatched``
    journal append, so an AttributeError here would leave a recorded gate
    dispatch with no directive telling anyone to run it.
    """
    gh.dispatch_g5(
        {
            "artifacts": {
                "output_dir": "/tmp/run-001",
                "protocol": "bgp",
                "test_name": "bgp_server_test_session",
                "iut_name": "frr_bgp",
                "verdict": "fail",
                "experiment_summary": "test_passed=True",
            },
            "protocol_dir": "",
            "workflow_ctx": None,
        }
    )

    out = json.loads(capsys.readouterr().out)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "test_passed=<unknown>" in ctx


def test_g5_noop_names_the_truncation_and_writes_nothing(posttooluse_seeds):
    """A fence the server cut mid-object leaves G5 nothing to dispatch on.

    ``ivy_iut_test`` has no formatter, so its dict reaches a hook only as a
    JSON fence — and that fence carries up to 10 KB of captured log blobs
    against an 8000-char default cap. When the cut lands inside the fence
    the gate must say so rather than emit a generic skip.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        text = posttooluse_seeds.truncate(
            posttooluse_seeds.text("ivy_iut_test_fail"), at=60
        )
        out = _run(
            RUN_GATE,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": posttooluse_seeds.blocks(text)},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "truncat" in out["systemMessage"].lower(), out["systemMessage"]
        assert not _read_journal(ws["journal"])


def test_g5_silent_on_other_tools(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        out = _run(
            RUN_GATE,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.payload(
                 "ivy_verify_pass")["tool_response"]},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g5_ignores_a_bare_tool_name(posttooluse_seeds):
    """PostToolUse delivers the FULL MCP name; a bare one is not an ivy call.

    Asserted on the noop *reason*, not merely on noop-ness: an unfixed
    ``run-gate.py`` also no-ops here, but only because ``parse_input``
    returned ``None`` after failing to JSON-parse the content blocks. The
    watched-tools check is what must reject it.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        out = _run(
            RUN_GATE,
            {"tool_name": "ivy_iut_test",
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.text("ivy_iut_test_fail"))},
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched by g5" in out["systemMessage"], out["systemMessage"]


# ----- record/workflow-error.py G4 branch -----

def test_g4_emits_with_pass_status_hint_on_the_verify_fixture(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "[G4 verification gate]" in ctx
        assert "g4_verification.md" in ctx
        assert "has returned (PASS)" in ctx
        assert "(PASS)" in out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                   for e in events)


def test_g4_reports_fail_on_the_shape_the_current_server_sends(posttooluse_seeds):
    """A failing verify reaches the hook as ``format_error``, not as ``FAIL``.

    ``ivy_lsp/mcp/tools/__init__.py:378`` routes any result whose ``success``
    is falsy to ``format_error`` before the per-tool formatter runs, and
    ``run_ivy_check`` always sets that key. So the heading never appears and
    a status hint keyed on ``status == "FAIL"`` alone would read UNKNOWN.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.error_render())},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "has returned (FAIL)" in ctx
        assert "(FAIL)" in out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                   for e in events)
        errors = [e for e in events if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == (
            "MCP tool returned failure: Unknown error"
        )


def test_g4_reports_fail_on_the_structured_content_shape_the_runtime_delivers(
    posttooluse_seeds,
):
    """The shape that actually reaches the hook is the result dict, not markdown.

    ivy-lsp attaches the raw dict as ``structuredContent`` and Claude Code
    (2.1.260-263) hands hooks that JSON instead of the text block, so the
    ``**Error**`` render of the test above never arrives on the wire. Observed
    2026-09-07: this exact failing verify produced a G4 hint of UNKNOWN and no
    ``error`` event. The fixture carries the dict verbatim from the ivy-mcp
    log; the hint must be FAIL and the error event must carry the real
    ``error_summary``, which the markdown path never had.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_error_structured")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_input": payload["tool_input"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert out is not None
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "has returned (FAIL)" in ctx
        assert "(FAIL)" in out["systemMessage"]
        events = _read_journal(ws["journal"])
        assert any(e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4"
                   for e in events)
        errors = [e for e in events if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == (
            "MCP tool returned failure: ping_application.ivy:5: unknown type: ip.endpoint"
        )


def _iut_failure_payload(posttooluse_seeds, **outcome_changes) -> dict:
    """The structured failed-run seed, its outcome edited by ``outcome_changes``."""
    payload = posttooluse_seeds.payload("ivy_iut_test_fail_structured")
    result = json.loads(payload["tool_response"])
    result["outcome"].update(outcome_changes)
    payload["tool_response"] = json.dumps(result)
    return payload


def _journalled_patterns(posttooluse_seeds, payload: dict) -> "list[str]":
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="experiment", phase="2")
        _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_input": payload["tool_input"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        return [e["payload"]["pattern"] for e in _read_journal(ws["journal"])
                if e["type"] == "error"]


def test_a_failed_iut_run_is_journalled_in_its_own_words(posttooluse_seeds):
    """A run the implementation failed is a refuted check, not a tool that broke.

    On the shape the runtime delivers, a FAIL fills ``error`` from the
    outcome's detail, so the journal used to read ``MCP tool returned
    failure: <test> failed against <iut>`` -- the prefix a tool that raised
    gets too.
    """
    patterns = _journalled_patterns(
        posttooluse_seeds, posttooluse_seeds.payload("ivy_iut_test_fail_structured")
    )
    assert patterns == [
        "the run failed against the implementation: "
        "bgp_speaker_test_update failed against frr_bgp"
    ]


def test_an_iut_run_that_raised_is_still_a_tool_failure(posttooluse_seeds):
    """The contract's ERROR means the tool broke before reaching a verdict."""
    payload = _iut_failure_payload(
        posttooluse_seeds,
        status="ERROR",
        reason="internal_error",
        detail="the run raised before reaching a verdict",
    )
    assert _journalled_patterns(posttooluse_seeds, payload) == [
        "MCP tool returned failure: the run raised before reaching a verdict"
    ]


def test_a_failed_run_whose_detail_mentions_a_timeout_is_still_a_failure(posttooluse_seeds):
    """A contract FAIL is never a timeout; a timeout is INCOMPLETE."""
    payload = _iut_failure_payload(
        posttooluse_seeds,
        detail="bgp_speaker_test_update failed against frr_bgp: hold timer timed out",
    )
    assert _journalled_patterns(posttooluse_seeds, payload) == [
        "the run failed against the implementation: "
        "bgp_speaker_test_update failed against frr_bgp: hold timer timed out"
    ]


def test_g4_silent_when_no_workflow(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        proto = Path(tmpdir) / "protocol-testing" / "bgp"
        proto.mkdir(parents=True)
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)


def test_g4_silent_on_other_tools(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="compiled")
        payload = posttooluse_seeds.payload("ivy_compile_fail")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"],
             "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        # ivy_compile is in WATCHED_TOOLS but G4 directive is gated on ivy_verify only.
        if out is not None:
            ctx = out["hookSpecificOutput"].get("additionalContext", "")
            assert "[G4 verification gate]" not in ctx


def test_a_passing_iut_run_whose_logs_say_timed_out_journals_nothing(
    posttooluse_seeds,
):
    """Captured evidence is not a diagnosis.

    ``ivy_iut_test`` reaches the hook as a JSON fence embedding
    ``test_stdout`` / ``test_stderr`` / ``iut_logs``. BGP logs say "hold timer
    expired" and "connection timed out" on entirely healthy runs, so a
    timeout search over the whole render turns a PASS into a durable
    ``error`` event in the workflow journal.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="experiment", phase="iut-pass")
        text = posttooluse_seeds.fence(
            "ivy_iut_test_fail",
            verdict="pass",
            iut_logs="bgpd: hold timer expired, connection timed out\n",
        )
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_IUT_TEST,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert not [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]


def test_a_compile_failure_mentioning_a_timeout_is_still_a_compile_failure(
    posttooluse_seeds,
):
    """The Error Summary is evidence about the failure, not its classification."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="compile")
        text = posttooluse_seeds.text("ivy_compile_fail").replace(
            "bgp_open_message.ivy: line 42: error: unresolved symbol: hold_time",
            "z3 timed out while solving the isolate",
        )
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_COMPILE,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        errors = [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == "compilation failed"


def test_a_real_timeout_render_is_journalled_as_a_timeout(posttooluse_seeds):
    """Both of ivy-lsp's timeout paths, including the one that never says so."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        text = posttooluse_seeds.timeout_render(
            "Tool queued too long (>30s). Other tools may be stuck.", "ivy_verify"
        )
        _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": IVY_VERIFY,
             "tool_response": posttooluse_seeds.blocks(text)},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        errors = [e for e in _read_journal(ws["journal"]) if e["type"] == "error"]
        assert errors and errors[0]["payload"]["pattern"] == "Operation timed out"


def test_workflow_error_ignores_a_bare_tool_name(posttooluse_seeds):
    """Same as the G5 case: the bare name is what the May refactor left behind.

    Asserted on the noop reason so the test cannot pass for the wrong
    reason — an unfixed hook also no-ops, but with the *same* message, so
    this one discriminates only together with its full-name twin above.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": "ivy_verify",
             "tool_response": posttooluse_seeds.payload(
                 "ivy_verify_pass")["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched for errors" in out["systemMessage"], out["systemMessage"]


def test_workflow_error_ignores_serenas_same_named_tool(posttooluse_seeds):
    """Serena also exposes ``ivy_diagnostics``; its result is not ivy-lsp markdown.

    This case is GREEN before and after B3b — the unfixed hook rejects every
    full MCP name, Serena's included. It is a regression guard against a
    base-name-only match, not evidence of the bug being fixed; the positive
    evidence is the ivy-tools twin above.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": SERENA_DIAGNOSTICS,
             "tool_response": posttooluse_seeds.blocks(
                 posttooluse_seeds.error_render())},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        assert _is_noop_envelope(out)
        assert "not watched for errors" in out["systemMessage"], out["systemMessage"]
        assert not _read_journal(ws["journal"])


# ---------------------------------------------------------------------------
# A deferred gate's ABSTAIN holds its protocol; nothing re-dispatches
# ---------------------------------------------------------------------------
# G2, G3, G4 and G5 are drained by the orchestrator, and for them every vote
# that is not SOUND ends with the loop's reading of the dissent and the user's
# accept or fix. The directive each gate's hook writes says so, and no longer
# asks for a second round of critics or a re-run.

_HELD = "ask the user accept or fix"


def _assert_held_routing(ctx: str) -> None:
    abstain = ctx[ctx.index("On VERDICT_ABSTAIN"):]
    assert _HELD in abstain
    assert "the gate is held" in abstain
    assert "Re-dispatch" not in abstain
    assert "ABSTAIN cycles" not in abstain


def test_g2_abstain_holds_the_gate():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["layer_file"]}},
            extra_argv=["--id", "g2"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        _assert_held_routing(out["hookSpecificOutput"]["additionalContext"])


def test_g3_abstain_holds_the_gate():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws = _make_workspace(tmpdir, workflow="build", phase="write")
        out = _run(
            RUN_GATE,
            {"tool_name": "Edit", "tool_input": {"file_path": ws["test_file"]}},
            extra_argv=["--id", "g3"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        _assert_held_routing(out["hookSpecificOutput"]["additionalContext"])


def test_g4_abstain_holds_the_gate(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="executed")
        payload = posttooluse_seeds.payload("ivy_verify_pass")
        out = _run(
            RECORD_WORKFLOW_ERROR,
            {"tool_name": payload["tool_name"], "tool_response": payload["tool_response"]},
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        _assert_held_routing(ctx)
        assert "NOT authoritative" in ctx[ctx.index("On VERDICT_ABSTAIN"):]


def test_g5_abstain_holds_the_gate(posttooluse_seeds):
    with tempfile.TemporaryDirectory() as tmpdir:
        _make_workspace(tmpdir, workflow="refine", phase="iut-pass")
        output_dir = str(Path(tmpdir) / "outputs" / "run-001")
        out = _run(
            RUN_GATE,
            {
                "tool_name": IVY_IUT_TEST,
                "tool_response": posttooluse_seeds.wire("ivy_iut_test_fail", output_dir=output_dir),
            },
            extra_argv=["--id", "g5"],
            env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]
        _assert_held_routing(ctx)
        assert "never licenses reporting the run as clean" in ctx
