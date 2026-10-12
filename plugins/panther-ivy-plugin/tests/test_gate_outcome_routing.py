#!/usr/bin/env python3
"""G4 and the renderer must not treat a non-run as a verdict.

G4 is dispatched by ``record/workflow-error.py``, not by
``posttooluse/gates/gate_handlers.py`` (which owns G2/G3/G5 through the
parametric runner). It fired on *every* ``ivy_verify`` result, which was the
same sentence as "on every verdict" only for as long as every result had to
be a PASS or a FAIL. The outcome contract ends that: ``VACUOUS``,
``INCOMPLETE`` and ``ERROR`` each say the run produced no verdict about the
model.

The split below is not about critic cost. ``gate_dispatched`` is a journal
event, and journalling a gate for a run that evaluated nothing records a
question that was never asked -- while ``VACUOUS`` does leave a real artifact
(a spec whose requested isolate was never reached), which is exactly what a
critic can read and explain.

The iron law ``NO_FIX_WITHOUT_VERIFY`` is satisfied by none of the three.
"""

import importlib.util
import json

import pytest

from tests.test_gate_hooks import (
    IVY_VERIFY,
    RECORD_WORKFLOW_ERROR,
    _make_workspace,
    _read_journal,
    _run,
)
from tests.test_render_tool_result import run_hook

pytestmark = pytest.mark.unit

IVY_COMPILE = IVY_VERIFY.replace("ivy_verify", "ivy_compile")


def _verify_response(status: str, reason: str | None = None, **extra) -> str:
    """One ``ivy_verify`` result dict on the wire, carrying a contract outcome.

    Args:
        status: The contract status the server derived.
        reason: The contract's closed-taxonomy reason, or None.
        **extra: Extra top-level result keys (``isolate``, ``duration_seconds``).

    Returns:
        ``structuredContent`` as the runtime delivers it -- a bare JSON string.
    """
    payload = {
        "success": status in ("PASS", "VACUOUS"),
        "outcome": {
            "status": status,
            "reason": reason,
            "detail": f"{status.lower()} detail",
            "evidence": {"evaluated": 0},
        },
    }
    payload.update(extra)
    return json.dumps(payload)


def _g4_run(tmpdir: str, response: str) -> "tuple[dict | None, list]":
    """Drive the G4 hook inside an active refine workflow."""
    ws = _make_workspace(tmpdir, workflow="refine", phase="executed")
    out = _run(
        RECORD_WORKFLOW_ERROR,
        {"tool_name": IVY_VERIFY, "tool_response": response},
        env_overrides={"IVY_WORKSPACE_ROOT": tmpdir},
    )
    return out, _read_journal(ws["journal"])


def _context(out: "dict | None") -> str:
    if out is None:
        return ""
    return out.get("hookSpecificOutput", {}).get("additionalContext", "") or ""


def _dispatched_g4(events: list) -> bool:
    return any(
        e["type"] == "gate_dispatched" and e["payload"]["gate"] == "g4" for e in events
    )


# ----- G4 routing: statuses that resolve nothing -----


@pytest.mark.parametrize(
    "status,reason",
    [("INCOMPLETE", "timeout"), ("ERROR", "tool_error")],
    ids=["incomplete", "error"],
)
def test_a_run_that_evaluated_nothing_dispatches_no_gate(tmp_path, status, reason):
    """Nothing was evaluated, so there is no artifact for a critic to falsify.

    Dispatching anyway spends three agents on an absence and, worse, writes a
    ``gate_dispatched`` event for a gate no verdict can answer.
    """
    out, events = _g4_run(str(tmp_path), _verify_response(status, reason))
    assert "[G4 verification gate] dispatched" not in _context(out)
    assert not _dispatched_g4(events)


@pytest.mark.parametrize(
    "status,reason",
    [("INCOMPLETE", "timeout"), ("ERROR", "tool_error")],
    ids=["incomplete", "error"],
)
def test_a_run_that_evaluated_nothing_says_the_iron_law_is_unsatisfied(
    tmp_path, status, reason
):
    """Silence is the failure mode this contract exists to end.

    The model must be told that this result licenses no resolution claim --
    before the contract it was told the opposite, in the word FAIL.
    """
    out, _ = _g4_run(str(tmp_path), _verify_response(status, reason))
    ctx = _context(out)
    assert "NO_FIX_WITHOUT_VERIFY" in ctx
    assert status in ctx


def test_a_result_with_no_verdict_at_all_dispatches_no_gate(tmp_path):
    """``unknown`` is the legacy ``NOT_RUN`` and the headingless render.

    It dispatched with a status hint of UNKNOWN, which told the critics
    nothing about a run that claimed nothing.
    """
    out, events = _g4_run(str(tmp_path), json.dumps({"protocol": "bgp"}))
    assert not _dispatched_g4(events)
    assert "[G4 verification gate] dispatched" not in _context(out)


# ----- G4 routing: statuses that still resolve to a real artifact -----


def test_a_vacuous_pass_still_dispatches_the_gate(tmp_path):
    """VACUOUS is the state most worth a critic, not least.

    The run completed and the spec is on disk; what is wrong is the scope.
    A critic reading it can say which isolate was never reached and why --
    and this shape used to arrive disguised as a PASS, closing open
    counterexamples.
    """
    out, events = _g4_run(str(tmp_path), _verify_response("VACUOUS", "empty_scope"))
    ctx = _context(out)
    assert "[G4 verification gate]" in ctx
    assert "has returned (VACUOUS)" in ctx
    assert _dispatched_g4(events)


def test_a_pass_still_dispatches_the_gate(tmp_path):
    """Regression guard: the two statuses that were verdicts before still are."""
    out, events = _g4_run(str(tmp_path), _verify_response("PASS"))
    assert "has returned (PASS)" in _context(out)
    assert _dispatched_g4(events)


def test_a_fail_still_dispatches_the_gate(tmp_path):
    out, events = _g4_run(str(tmp_path), _verify_response("FAIL", "check_failed"))
    assert "has returned (FAIL)" in _context(out)
    assert _dispatched_g4(events)


def test_the_g4_directive_tells_critics_to_falsify_a_vacuous_result_too(tmp_path):
    """Step 4 named only PASS as a hypothesis to falsify."""
    out, _ = _g4_run(str(tmp_path), _verify_response("VACUOUS", "empty_scope"))
    assert "VACUOUS" in _context(out)


# ----- the renderer -----


def _render(tmp_path, response: str, workflow: str | None = None) -> str:
    out = run_hook(IVY_VERIFY, response, workflow=workflow, tmp_path=tmp_path)
    if out is None:
        return ""
    return out.get("hookSpecificOutput", {}).get("additionalContext", "") or ""


@pytest.mark.parametrize(
    "status,reason",
    [("VACUOUS", "empty_scope"), ("INCOMPLETE", "timeout"), ("ERROR", "tool_error")],
)
def test_the_renderer_names_a_non_verdict_instead_of_staying_silent(
    tmp_path, status, reason
):
    """These are the states a reader most needs told about.

    Rendering nothing is safe and unhelpful: the reader is left with the raw
    result and no cue that it settles nothing.
    """
    line = _render(tmp_path, _verify_response(status, reason, isolate="this"))
    assert status in line
    assert reason in line


@pytest.mark.parametrize(
    "status,reason",
    [("VACUOUS", "empty_scope"), ("INCOMPLETE", "timeout"), ("ERROR", "tool_error")],
)
def test_the_non_verdict_line_never_reads_as_a_verdict(tmp_path, status, reason):
    """The whole point. A verdict word here is the original defect back."""
    line = _render(tmp_path, _verify_response(status, reason, isolate="this"))
    assert line, "a non-verdict status rendered nothing at all"
    assert "PASS" not in line
    assert "FAIL" not in line
    assert "SUCCESS" not in line


def test_review_gets_the_same_status_line_as_everyone(tmp_path):
    """The line is workflow-neutral; `review` no longer gets a table row.

    Presentation (a table, if review wants one) is the review overlay's
    (style-composition map, ticket 07). The status word still leads.
    """
    line = _render(
        tmp_path,
        _verify_response("INCOMPLETE", "timeout", isolate="this"),
        workflow="review",
    )
    assert line.startswith("INCOMPLETE: this (")
    assert "PASS" not in line and "FAIL" not in line


def test_a_verdict_still_renders_as_a_verdict(tmp_path):
    """Regression guard for the PASS path the renderer already had."""
    line = _render(tmp_path, _verify_response("PASS", isolate="this"))
    assert line.startswith("PASS: this")


def test_a_result_with_no_verdict_at_all_says_unknown(tmp_path):
    """``unknown`` is not a claim that nothing was evaluated -- nor a verdict.

    Until 2026-09-23 this rendered nothing ("there is nothing to report but
    noise"). Style-composition ticket 07 ruled the other way: the model is told
    the result carried no readable status, so it cannot treat the call as
    either outcome. It is still never a failure.
    """
    line = _render(tmp_path, json.dumps({"protocol": "bgp"}))
    assert line.startswith("UNKNOWN: ")
    assert "PASS" not in line and "FAIL" not in line


# ----- the vocabulary is single-sourced -----


def test_the_status_words_come_from_one_table(hook_scripts_dir, monkeypatch):
    """Two consumers spelling the same six tokens by hand is the drift bug.

    ``record/workflow-error.py`` and ``render/tool-result.py`` both turn an
    outcome token into a display word. A second hand-maintained dict is how
    ``_OUTCOME_HINTS`` came to raise KeyError on the first timed-out verify.
    """
    monkeypatch.syspath_prepend(str(hook_scripts_dir))
    from lib.hook_utils.rendered_result import OUTCOME_LABELS, OUTCOME_TOKENS

    assert set(OUTCOME_LABELS) == OUTCOME_TOKENS


def test_every_outcome_is_either_gated_or_guided(hook_scripts_dir, monkeypatch):
    """The routing split must partition the vocabulary, not merely cover it.

    ``_NO_VERDICT_GUIDANCE`` is *subscripted* for every token the gate check
    rejects, so a seventh member of ``OUTCOME_TOKENS`` that nobody adds here
    raises KeyError inside a PostToolUse hook -- the same crash-not-mislabel
    failure ``_OUTCOME_HINTS`` produced, one dict over. Disjointness matters
    too: a token in both tables means the guidance is unreachable and the
    reader is told nothing.
    """
    monkeypatch.syspath_prepend(str(hook_scripts_dir))
    from lib.hook_utils.rendered_result import OUTCOME_TOKENS

    spec = importlib.util.spec_from_file_location(
        "record_workflow_error_routing",
        hook_scripts_dir / "record" / "workflow-error.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    gated = set(module._GATED_OUTCOMES)
    guided = set(module._NO_VERDICT_GUIDANCE)
    assert not gated & guided, f"routed two ways: {sorted(gated & guided)}"
    assert gated | guided == OUTCOME_TOKENS, (
        f"unrouted tokens: {sorted(OUTCOME_TOKENS - (gated | guided))}"
    )


def test_a_compile_that_evaluated_nothing_also_renders_a_non_verdict(tmp_path):
    """``ivy_compile`` shares the branch and says SUCCESS where verify says PASS."""
    out = run_hook(
        IVY_COMPILE,
        _verify_response("INCOMPLETE", "timeout", target="bgp_stack"),
        tmp_path=tmp_path,
    )
    line = out["hookSpecificOutput"]["additionalContext"]
    assert line.startswith("INCOMPLETE: bgp_stack (")
    assert "timeout" in line
    assert "SUCCESS" not in line


# ----- G4 routing: the TRANSPORT path (03-I) -----
#
# 03-I asked for a test of G4's transport path, with a named prerequisite: read
# `format_error` in ivy-lsp and establish whether its render carries a status
# heading, because that decides whether a queue timeout reaches
# `_GATED_OUTCOMES` as "failed".
#
# Read 2026-09-11. It does not: `format_error` emits `**Error** -- <msg>` and no
# `##` heading. So `outcome()` finds no status, falls to
# `if self.error is not None: return "failed"`, and the result IS gated.
#
# The obvious repair -- treat "no status + an error" as a non-run and decline the
# gate -- is NOT AVAILABLE, and the plugin already knew why:
# `ivy_lsp/mcp/tools/__init__.py:378` routes ANY result whose `success` is falsy
# through `format_error` before the per-tool formatter runs, and `run_ivy_check`
# always sets that key. A genuine verification FAIL therefore arrives in exactly
# the same shape as a transport timeout -- no heading, an error string -- which
# `test_g4_reports_fail_on_the_shape_the_current_server_sends` in
# `tests/test_gate_hooks.py` has pinned all along.
#
# So at this layer the two are INDISTINGUISHABLE, and a narrowing keyed on the
# absent status would silence G4 on every real failure to avoid one spurious
# fan-out. That trade is plainly the wrong way round: G4 exists to audit
# failures. Separating them needs a distinguishable response shape from the
# server -- an ivy-lsp change, outside this plugin and outside wave 2.
#
# These tests pin the behaviour as it is, and the reason, so the next reader does
# not re-derive the "fix" and ship it.


def _transport_error(message: str = "MCP request timed out after 120s") -> str:
    """A transport failure as `format_error` renders it: no heading, no status."""
    return f"**Error** -- {message}"


def test_a_transport_timeout_is_gated_because_it_looks_like_a_fail(tmp_path):
    """Pins the conflation, deliberately, with its reason in the name.

    A timed-out call gates G4: three critics are asked to audit a verification
    that never ran. That is a real cost and a real defect -- but it is the
    SERVER's response shape that causes it, and the cheaper-looking fix here
    would suppress G4 on genuine failures instead.
    """
    _, events = _g4_run(str(tmp_path), _transport_error())
    assert _dispatched_g4(events), (
        "G4 stopped gating a no-status error render. If that was deliberate, "
        "check tests/test_gate_hooks.py::"
        "test_g4_reports_fail_on_the_shape_the_current_server_sends first: a "
        "real verification FAIL arrives in this same shape, so this change very "
        "likely just silenced the gate on every failure it exists to audit."
    )


def test_a_real_fail_and_a_transport_timeout_are_indistinguishable_here(tmp_path):
    """The measurement behind the decision above, asserted rather than asserted-to.

    If this ever fails, the server has started distinguishing them and 03-I's
    narrowing becomes available. That is the trigger to revisit it.
    """
    a = tmp_path / "timeout"
    b = tmp_path / "failed"
    a.mkdir()
    b.mkdir()
    _, timeout_events = _g4_run(str(a), _transport_error())
    _, fail_events = _g4_run(str(b), _transport_error("check failed: inv_x"))
    assert _dispatched_g4(timeout_events) == _dispatched_g4(fail_events), (
        "a transport timeout and a failing check now route differently — "
        "re-read 03-I; the narrowing it wanted may now be safe"
    )


def test_a_server_produced_error_status_is_still_ungated(tmp_path):
    """The path that DOES work: a status the server derived routes correctly.

    Kept next to the two above so the boundary is legible — the problem is
    confined to results that reach the hook with no status at all.
    """
    _, events = _g4_run(str(tmp_path), _verify_response("ERROR", "tool_error"))
    assert not _dispatched_g4(events)
