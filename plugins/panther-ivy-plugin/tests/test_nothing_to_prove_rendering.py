"""What the hooks say about a unit Ivy found nothing to prove in.

Ivy enters such an isolate -- it prints the ``Isolate X:`` header -- and lists no
property, invariant or assertion, as for bgp's ``*_serdes.iso`` isolates, which
hold native-code serializers only. The engine names such units under
``outcome.evidence.witness.no_obligations`` (the contract's
``WITNESS_NO_OBLIGATIONS``): an isolate fan-out, a per-action fan-out (by
action) and a whole-file run alike. A fold over them is PASS over the units
that discharged checks, VACUOUS ``no_obligations`` only when every unit is
empty, and its ``detail`` ends with one clause naming every empty unit.

Three consumers are pinned here:

* the parser (``lib/hook_utils/rendered_result.py``) reads the witness names;
* the verdict line (``render/tool-result.py``) names them on any PASS, and
  never prints more than three of them, cutting the engine's full clause
  wherever the line quotes the engine's detail;
* the G4 directive (``record/workflow-error.py``) gives VACUOUS
  ``no_obligations`` its own fifth step, keeps ``empty_scope``'s verbatim, and
  names a PASS's empty units with the question the critics must ask of each.

Expected lines are written out in full, never rebuilt with the contract's own
clause builder, so a wording drift on either side fails here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._reply import reply_text
from tests._shared_helpers import (
    IVY_VERIFY,
    RECORD_WORKFLOW_ERROR,
    assert_numbered_without_a_gap as _assert_numbered_without_a_gap,
    make_workspace as _make_workspace,
    read_journal as _read_journal,
    run_gate_hook as _run,
    run_verdict_line_hook as run_hook,
)

pytestmark = pytest.mark.unit

HOOK_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

import lib.outcome_contract as oc  # noqa: E402
from lib.hook_utils.rendered_result import parse_rendered_result  # noqa: E402

SERDES = "bgp_open_message_serdes.iso"
FIVE = ["a.iso", "b.iso", "c.iso", "d.iso", "e.iso"]
FIVE_CLAUSE = "5 isolate(s) held nothing to prove: a.iso, b.iso, c.iso, d.iso, e.iso"
FIVE_CUT = "5 isolate(s) held nothing to prove: a.iso, b.iso, c.iso, +2 more"
CAVEAT = (
    "the public actions of isolate c preserve the invariants; initialization and "
    "properties were not checked."
)
NO_CLAIM = "Nothing was verified, so no resolution claim is licensed."


def _outcome(
    status: str,
    *,
    empty: list[str] | None,
    detail: str,
    reason: str | None = None,
    subjects: tuple[str, ...] = ("idx.iso", "m.iso"),
    unevaluated: tuple[str, ...] = ("this",),
    mode: str | None = "fan_out",
    subject: str | None = None,
) -> dict:
    """An outcome envelope built by the vendored contract, as the engine builds one."""
    evaluated = 4 if subjects else 0
    return oc.make(
        "ivy_verify",
        status,
        reason=reason,
        detail=detail,
        evidence_=oc.evidence(
            "checks",
            evaluated=evaluated,
            discharged=evaluated if status == oc.PASS else max(evaluated - 1, 0),
            refuted=1 if status == oc.FAIL else 0,
            subjects=list(subjects),
            unevaluated=list(unevaluated),
            witness={oc.WITNESS_NO_OBLIGATIONS: empty} if empty else None,
        ),
        mode=mode,
        subject=subject,
    )


def _wire(outcome: dict, **extra) -> str:
    """The result as the runtime delivers it: the reply header, then no body."""
    payload = {
        "success": outcome["status"] == oc.PASS,
        "duration_seconds": 0.38,
        "check_results": {"total": 4, "passed": 4, "failed": 0, "failed_checks": []},
        "outcome": outcome,
    }
    payload.update(extra)
    return reply_text(payload)


def _line(outcome: dict, **extra) -> str:
    out = run_hook(IVY_VERIFY, _wire(outcome, **extra))
    return out["hookSpecificOutput"]["additionalContext"]


# --- the parser ----------------------------------------------------------------


def test_the_witness_names_are_read_from_the_structured_result():
    outcome = _outcome(oc.PASS, empty=[SERDES, "this"], detail="", mode=None)
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert result.no_obligations == (SERDES, "this")


def test_a_result_with_no_witness_names_none():
    outcome = _outcome(oc.PASS, empty=None, detail="", mode=None)
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert result.status == "PASS"
    assert result.no_obligations == ()


@pytest.mark.parametrize(
    "line",
    ["**No obligations**: a.iso", "**No obligations**: "],
    ids=["names-not-in-backticks", "no-names"],
)
def test_a_malformed_no_obligations_line_names_none(line):
    outcome = _outcome(oc.PASS, empty=None, detail="", mode=None)
    text = _wire(outcome).replace("**Contract**:", f"{line}\n**Contract**:", 1)
    result = parse_rendered_result(text, tool="ivy_verify")
    assert result.status == "PASS"
    assert result.no_obligations == ()


def test_a_reply_with_no_header_names_none_and_reads_unknown():
    result = parse_rendered_result("## Verification: PASS\n\n**Isolate**: `c`\n")
    assert result.status is None
    assert result.outcome() == "unknown"
    assert result.no_obligations == ()


# --- the verdict line ------------------------------------------------------------


def test_an_isolate_fold_pass_names_three_empty_isolates_and_counts_the_rest():
    outcome = _outcome(oc.PASS, empty=FIVE, detail=FIVE_CLAUSE)
    assert _line(outcome) == f"PASS: * (0.38s) -- {FIVE_CUT}"


def test_an_isolate_fold_pass_with_three_empty_isolates_names_all_three():
    detail = "3 isolate(s) held nothing to prove: a.iso, b.iso, c.iso"
    outcome = _outcome(oc.PASS, empty=FIVE[:3], detail=detail)
    assert _line(outcome) == f"PASS: * (0.38s) -- {detail}"


def test_a_whole_file_pass_names_its_empty_entries_this_included():
    outcome = _outcome(oc.PASS, empty=[SERDES, "this"], detail="", mode=None, unevaluated=())
    assert _line(outcome) == (
        f"PASS: * (0.38s) -- 2 isolate(s) held nothing to prove: {SERDES}, this"
    )


def test_an_action_fold_pass_keeps_the_caveat_and_cuts_the_engines_clause():
    detail = f"{CAVEAT} 5 action(s) held nothing to prove: a, b, d, e, f"
    outcome = _outcome(
        oc.PASS, empty=["a", "b", "d", "e", "f"], detail=detail,
        subjects=("g",), unevaluated=(), mode="action_fan_out", subject="c",
    )
    assert _line(outcome) == (
        "PASS: the public actions of isolate c (0.38s) -- "
        f"{CAVEAT} 5 action(s) held nothing to prove: a, b, d, +2 more"
    )


def test_an_all_empty_isolate_fold_is_vacuous_cut_and_licenses_nothing():
    outcome = _outcome(
        oc.VACUOUS, reason="no_obligations", empty=FIVE, detail=FIVE_CLAUSE, subjects=(),
    )
    assert _line(outcome) == (
        f"VACUOUS: * (0.38s) -- no_obligations: {FIVE_CUT}. {NO_CLAIM}"
    )


def test_an_all_empty_action_fold_is_vacuous_cut_and_licenses_nothing():
    detail = "the public actions of isolate c: 4 action(s) held nothing to prove: a, b, d, e"
    outcome = _outcome(
        oc.VACUOUS, reason="no_obligations", empty=["a", "b", "d", "e"], detail=detail,
        subjects=(), unevaluated=(), mode="action_fan_out", subject="c",
    )
    assert _line(outcome) == (
        "VACUOUS: the public actions of isolate c (0.38s) -- no_obligations: "
        "the public actions of isolate c: 4 action(s) held nothing to prove: "
        f"a, b, d, +1 more. {NO_CLAIM}"
    )


def test_an_incomplete_fold_with_five_empty_isolates_cuts_the_clause():
    detail = f"x.iso: timeout; {FIVE_CLAUSE}"
    outcome = _outcome(
        oc.INCOMPLETE, reason="timeout", empty=FIVE, detail=detail,
        unevaluated=("x.iso", "this"),
    )
    assert _line(outcome, success=False) == (
        f"INCOMPLETE: * (0.38s) -- timeout: x.iso: timeout; {FIVE_CUT}. {NO_CLAIM}"
    )


def test_an_action_fold_fail_cuts_the_clause_in_the_quoted_detail():
    detail = (
        "the public actions of isolate c: g: check_failed; "
        "4 action(s) held nothing to prove: a, b, d, e"
    )
    outcome = _outcome(
        oc.FAIL, reason="check_failed", empty=["a", "b", "d", "e"], detail=detail,
        subjects=("g",), unevaluated=(), mode="action_fan_out", subject="c",
    )
    assert _line(outcome, success=False) == (
        "FAIL: the public actions of isolate c (0.38s) -- "
        "the public actions of isolate c: g: check_failed; "
        "4 action(s) held nothing to prove: a, b, d, +1 more"
    )


def test_a_single_run_on_an_empty_isolate_quotes_the_engines_reading():
    """Green before this change too: the line already quotes a VACUOUS run's detail."""
    detail = (
        f"isolate {SERDES!r} holds nothing to prove: Ivy checked it and found no "
        "property, invariant or assertion"
    )
    outcome = _outcome(
        oc.VACUOUS, reason="no_obligations", empty=[SERDES], detail=detail,
        subjects=(), unevaluated=(), mode=None, subject=SERDES,
    )
    assert _line(outcome) == (
        f"VACUOUS: {SERDES} (0.38s) -- no_obligations: {detail}. {NO_CLAIM}"
    )


# --- the G4 directive ------------------------------------------------------------

EMPTY_SCOPE_STEP = (
    "5. A `VACUOUS` status is the second hypothesis to falsify, and the harder one: "
    "the run completed, so the spec on disk is real, but the requested isolate was "
    "never evaluated. Establish WHICH isolate went unevaluated and why the scope "
    "excluded it — an over-constrained generator precondition and a mis-named "
    "isolate look identical from the status alone. Before the outcome contract this "
    "shape reached the gate as PASS and closed open counterexamples, so lean against "
    "SOUND unless the scope is explained.\n"
)


def _g4(tmp_path: Path, outcome: dict, **extra) -> tuple[str, list]:
    ws = _make_workspace(str(tmp_path), workflow="refine", phase="executed")
    out = _run(
        RECORD_WORKFLOW_ERROR,
        {"tool_name": IVY_VERIFY, "tool_response": _wire(outcome, **extra)},
        env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
    )
    ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "") or ""
    return ctx, _read_journal(ws["journal"])


def test_an_empty_scope_directive_keeps_its_fifth_step_verbatim(tmp_path):
    """Green before this change too: ``empty_scope`` keeps today's text."""
    outcome = _outcome(
        oc.VACUOUS, reason="empty_scope", empty=None,
        detail="isolate 'x' was never evaluated", subjects=(), unevaluated=("x",),
        mode=None, subject="x",
    )
    ctx, events = _g4(tmp_path, outcome)
    assert EMPTY_SCOPE_STEP in ctx
    assert "nothing to prove" not in ctx
    assert any(e["type"] == "gate_dispatched" for e in events)


def test_a_no_obligations_directive_asks_whether_the_isolate_should_hold_properties(
    tmp_path,
):
    detail = (
        f"isolate {SERDES!r} holds nothing to prove: Ivy checked it and found no "
        "property, invariant or assertion"
    )
    outcome = _outcome(
        oc.VACUOUS, reason="no_obligations", empty=[SERDES], detail=detail,
        subjects=(), unevaluated=(), mode=None, subject=SERDES,
    )
    ctx, events = _g4(tmp_path, outcome)
    assert (
        "5. A `VACUOUS` status with reason `no_obligations` is no verdict and never "
        "a pass: the run completed, and Ivy entered the requested isolate (on a "
        "fan-out, every unit that ran) and found no property, invariant or assertion "
        "in it, so there was nothing to prove. Named: 1 isolate(s) held nothing to "
        f"prove: {SERDES}. Before SOUND, the critics ask whether that isolate SHOULD "
        "hold properties: an isolate of native-code serializers legitimately holds "
        "none, while a protocol isolate whose invariants went missing does not. Lean "
        "against SOUND unless the emptiness is explained.\n"
    ) in ctx
    assert "has returned (VACUOUS)" in ctx
    assert "the requested isolate was never evaluated" not in ctx
    assert any(e["type"] == "gate_dispatched" for e in events)
    _assert_numbered_without_a_gap(ctx)


def test_an_all_empty_fold_directive_names_every_empty_isolate(tmp_path):
    outcome = _outcome(
        oc.VACUOUS, reason="no_obligations", empty=FIVE, detail=FIVE_CLAUSE, subjects=(),
    )
    ctx, _ = _g4(tmp_path, outcome)
    assert f"Named: {FIVE_CLAUSE}. Before SOUND" in ctx
    assert "+2 more" not in ctx


def test_a_pass_with_empty_isolates_names_them_all_for_the_critics(tmp_path):
    outcome = _outcome(oc.PASS, empty=FIVE, detail=FIVE_CLAUSE)
    ctx, _ = _g4(tmp_path, outcome)
    assert (
        f"- Nothing to prove: {FIVE_CLAUSE}. Those isolates carry no verdict, and "
        "this PASS is not theirs. Of each, the critics ask whether it SHOULD hold "
        "properties: an isolate of native-code serializers legitimately holds none, "
        "while a protocol isolate whose invariants went missing does not.\n"
    ) in ctx
    assert EMPTY_SCOPE_STEP in ctx
    _assert_numbered_without_a_gap(ctx)


def test_an_action_fold_pass_with_empty_actions_names_them_as_actions(tmp_path):
    detail = f"{CAVEAT} 2 action(s) held nothing to prove: a, b"
    outcome = _outcome(
        oc.PASS, empty=["a", "b"], detail=detail, subjects=("g",), unevaluated=(),
        mode="action_fan_out", subject="c",
    )
    ctx, _ = _g4(tmp_path, outcome)
    assert (
        "- Nothing to prove: 2 action(s) held nothing to prove: a, b. Those actions "
        "carry no verdict, and this PASS is not theirs."
    ) in ctx


def test_a_pass_with_no_empty_unit_carries_no_nothing_to_prove_line(tmp_path):
    outcome = _outcome(oc.PASS, empty=None, detail="")
    ctx, _ = _g4(tmp_path, outcome)
    assert "has returned (PASS)" in ctx
    assert "- Nothing to prove:" not in ctx
