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

from tests import _parity
from tests._reply import lost_reply_text, refused_call_text, reply_text
from tests._shared_helpers import (
    IVY_VERIFY,
    RECORD_WORKFLOW_ERROR,
    make_workspace as _make_workspace,
    read_journal as _read_journal,
    run_gate_hook as _run,
    run_verdict_line_hook as run_hook,
)

pytestmark = pytest.mark.unit

IVY_COMPILE = IVY_VERIFY.replace("ivy_verify", "ivy_compile")


def _verify_response(status: str, reason: str | None = None, **extra) -> str:
    """One ``ivy_verify`` result dict on the wire, carrying a contract outcome.

    Args:
        status: The contract status the server derived.
        reason: The contract's closed-taxonomy reason, or None.
        **extra: Extra top-level result keys (``isolate``, ``duration_seconds``).

    Returns:
        The reply as the runtime delivers it: the reply header the engine
        writes for the result, as text.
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
    return reply_text(payload)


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
# `format_error`'s line, `**Error** -- <msg>`, carries no status, and a genuine
# verification FAIL renders through it too, so that line alone cannot tell the
# two apart. The reply header does: a call the server timed out reads INCOMPLETE
# `timeout` (`_error_result`'s status and reason), a real failure reads FAIL,
# and a reply with no header reads UNKNOWN -- never "failed". These tests pin
# the routing that follows: a transport timeout is not gated, a real FAIL is.


def _transport_error(message: str = "MCP request timed out after 120s") -> str:
    """A transport timeout as the server sends it: its header, then `format_error`'s line."""
    return reply_text(
        {
            "success": False,
            "tool": "ivy_verify",
            "message": message,
            "timeout": True,
            "outcome": {
                "status": "INCOMPLETE",
                "reason": "timeout",
                "detail": message,
                "evidence": {},
                "partial": True,
            },
        },
        f"**Error** -- {message}",
    )


def test_a_transport_timeout_is_not_gated(tmp_path):
    """A timed-out call ran no check, and its header says so: no critic is asked."""
    _, events = _g4_run(str(tmp_path), _transport_error())
    assert not _dispatched_g4(events)


def test_a_real_fail_and_a_transport_timeout_route_differently(tmp_path):
    """The measurement behind the narrowing, asserted rather than asserted-to."""
    a = tmp_path / "timeout"
    b = tmp_path / "failed"
    a.mkdir()
    b.mkdir()
    _, timeout_events = _g4_run(str(a), _transport_error())
    _, fail_events = _g4_run(str(b), _verify_response("FAIL", "check_failed"))
    assert not _dispatched_g4(timeout_events)
    assert _dispatched_g4(fail_events)


def test_an_error_render_with_no_header_is_not_gated(tmp_path):
    """A reply the hook cannot read is no verdict, so it is never a failure to audit."""
    _, events = _g4_run(str(tmp_path), "**Error** -- MCP request timed out after 120s")
    assert not _dispatched_g4(events)


def test_a_server_produced_error_status_is_still_ungated(tmp_path):
    """A status the server derived routes correctly: ERROR evaluated nothing."""
    _, events = _g4_run(str(tmp_path), _verify_response("ERROR", "tool_error"))
    assert not _dispatched_g4(events)


# ----- G4 routing: a reply lost in flight -----
#
# A delegated `ivy_verify` whose reply is lost while the engine lives reads
# INCOMPLETE `still_computing`; once the engine has ended it reads `aborted`.
# When its `recoverable` is true, the engine's own message says that retrying
# the same call within the window returns its result. Narrowing `isolate`
# changes the call, so it would start a second long run while the first may
# still be running on the engine: the guidance says to retry unchanged instead,
# and to look the call up when that reply is lost too. A lost reply that cannot
# recover (a tool that does not, or a retention of 0) stops the caller, as any
# reason does that no other call can help. The refine procedure gives the same steps.

_RETRY_UNCHANGED = (
    "The reply was lost, but the engine may still be running the call. "
    "Make the same call again, within the window when the reply names one; a narrower "
    "`isolate` starts a second run. If that reply is lost too, make the call one "
    'last time only when `ivy_status(mode="progress")` shows it in flight or '
    "`done`; else stop."
)
_LARGER_OR_NARROWER = (
    "Re-run `ivy_verify` with a larger `timeout` or a narrower `isolate`; the same "
    "call can run out again."
)
_STOP = (
    "The run gave no verdict. Stop and report the detail; call again only when the "
    "user wants another run."
)
_ONCE_MORE = (
    "The call gave no verdict. When it is the first such call, make it once more, "
    "unchanged; when it is the second, stop and report the detail."
)
#: Follows `_ONCE_MORE` for `aborted` alone: the second call is a whole new run.
_LOST_AFTER_AN_ENDED_ENGINE = (
    "Only when the Ivy engine had ended and the second reply reads "
    "`**Recoverable**: true`, make the call one last time when "
    '`ivy_status(mode="progress")` shows it in flight or `done`.'
)
_INCOMPLETE_TEXTS = {_RETRY_UNCHANGED, _LARGER_OR_NARROWER, _STOP, _ONCE_MORE}


def _engine_timeout_reply() -> str:
    """A call the engine timed out, its message the engine's own."""
    recovery = _parity.import_engine("ivy_lsp.mcp.tools.recovery")
    return _transport_error(recovery.timeout_message(TimeoutError(), 900.0))


def test_a_lost_verify_that_recovers_is_told_to_retry_the_same_call(tmp_path):
    """``recoverable`` true: retry unchanged, never narrow; still no gate."""
    out, events = _g4_run(
        str(tmp_path), lost_reply_text("ivy_verify", recoverable=True)
    )
    ctx = _context(out)
    assert {text for text in _INCOMPLETE_TEXTS if text in ctx} == {_RETRY_UNCHANGED}
    assert "NO_FIX_WITHOUT_VERIFY" in ctx
    assert not _dispatched_g4(events)


def test_a_lost_verify_that_cannot_recover_stops_the_caller(tmp_path):
    """``recoverable`` false (no recovery, or a retention of 0): no second run."""
    out, _ = _g4_run(str(tmp_path), lost_reply_text("ivy_verify", recoverable=False))
    ctx = _context(out)
    assert {text for text in _INCOMPLETE_TEXTS if text in ctx} == {_STOP}


def test_a_verify_whose_engine_ended_is_made_once_more(tmp_path):
    """No run is left to come back to, so the look at the progress table is no help."""
    recovery = _parity.import_engine("ivy_lsp.mcp.tools.recovery")
    message = recovery.ended_message("ivy_verify", 30.0)
    outcome = {"status": "INCOMPLETE", "reason": "aborted", "detail": message}
    reply = reply_text({"success": False, "message": message, "outcome": outcome})
    out, events = _g4_run(str(tmp_path), reply)
    ctx = _context(out)
    assert message in ctx
    assert {text for text in _INCOMPLETE_TEXTS if text in ctx} == {_ONCE_MORE}
    assert f"{_ONCE_MORE} {_LOST_AFTER_AN_ENDED_ENGINE}" in ctx
    assert not _dispatched_g4(events)


def test_a_timed_out_verify_is_told_to_change_the_call(tmp_path):
    """A timeout is INCOMPLETE ``timeout``, never a lost reply."""
    out, _ = _g4_run(str(tmp_path), _engine_timeout_reply())
    ctx = _context(out)
    assert {text for text in _INCOMPLETE_TEXTS if text in ctx} == {_LARGER_OR_NARROWER}


@pytest.mark.parametrize(
    ("reason", "text"),
    [("aborted", _ONCE_MORE), ("queue_timeout", _ONCE_MORE), ("cancelled", _STOP)],
)
def test_any_other_unfinished_verify_is_told_what_its_reason_allows(
    tmp_path, reason, text
):
    out, events = _g4_run(str(tmp_path), _verify_response("INCOMPLETE", reason))
    ctx = _context(out)
    assert {known for known in _INCOMPLETE_TEXTS if known in ctx} == {text}
    assert (_LOST_AFTER_AN_ENDED_ENGINE in ctx) is (reason == "aborted")
    assert not _dispatched_g4(events)


# ----- a refused call: the caller corrects it, and no tool is broken -----


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("invalid_argument", "Invalid 'isolate' 'nope': Ivy finds no isolate of that name."),
        ("file_not_found", "File not found: protocol-testing/bgp/gone.ivy"),
    ],
)
def test_a_refused_verify_is_told_to_correct_the_call(tmp_path, reason, message):
    """The value or the path is wrong, so the text sends nobody to fix the tool."""
    out, events = _g4_run(str(tmp_path), refused_call_text("ivy_verify", reason, message))
    ctx = _context(out)
    assert message in ctx
    assert "Correct the value or the path the detail names" in ctx
    assert "once the cause is repaired" not in ctx
    assert "NO_FIX_WITHOUT_VERIFY" in ctx
    assert not _dispatched_g4(events)


def test_a_misspelt_action_is_told_to_correct_the_call(tmp_path):
    """Ivy refuses the name when the check runs; the caller can write it right."""
    out, _ = _g4_run(str(tmp_path), _verify_response("ERROR", "unknown_action"))
    ctx = _context(out)
    assert "Correct the value or the path the detail names" in ctx
    assert "once the cause is repaired" not in ctx


@pytest.mark.parametrize("reason", ["internal_error", "ivy_crashed"])
def test_a_broken_tool_stops_the_caller(tmp_path, reason):
    out, _ = _g4_run(str(tmp_path), _verify_response("ERROR", reason))
    ctx = _context(out)
    assert "Stop and report the detail; re-run `ivy_verify` once the cause is repaired" in ctx
    assert "Correct the value or the path" not in ctx


def test_the_refused_reasons_are_error_reasons_of_the_contract(
    hook_scripts_dir, monkeypatch
):
    monkeypatch.syspath_prepend(str(hook_scripts_dir))
    from lib.hook_utils.rendered_result import REFUSED_CALL_REASONS
    from lib.outcome_contract import ERROR, REASONS_BY_STATUS

    assert REFUSED_CALL_REASONS == {"invalid_argument", "file_not_found", "unknown_action"}
    assert REFUSED_CALL_REASONS <= REASONS_BY_STATUS[ERROR]
