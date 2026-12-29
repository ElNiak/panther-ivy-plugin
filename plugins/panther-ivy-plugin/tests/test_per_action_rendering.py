"""A per-action result must never read as an isolate verdict (Engine Landing 67 R9).

``ivy_verify(isolate=I, action=X)`` checks one thing: that action ``X``
preserves the invariants. Initialization and properties are not checked, so a
per-action PASS is not the isolate's PASS. The engine says so in the outcome it
returns -- ``mode: "action"``, ``subject: X``, and a detail prefixed
``action X of isolate I`` -- and ``fan_out=True`` with ``isolate=I`` folds every
public action into ``mode: "action_fan_out"`` with ``subject: I``.

Map #9's 33 ruling 2: "A consumer that folds outcomes ... treats ``mode:
action`` as never a whole-isolate word; the human line names the action." The
three consumers pinned here are the parser (``lib/hook_utils/rendered_result.py``,
which read ``subject`` as "Isolate"), the verdict line (``render/tool-result.py``,
which returned the bare line on a pass, so the caveat never reached the model)
and the G4 directive (``record/workflow-error.py``, which named no mode).

The envelopes are built with the vendored contract's own ``label_action_scoped``
and ``make``, so they are the engine's shapes rather than hand-written guesses.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._reply import reply_text
from tests._shared_helpers import (
    IVY_VERIFY,
    RECORD_WORKFLOW_ERROR,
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
from lib.hook_utils.rendered_result import (  # noqa: E402
    parse_rendered_result,
    scope_phrase,
)

PASS_DETAIL = (
    "action hit of isolate c preserves the invariants; initialization and "
    "properties were not checked."
)
FOLD_PASS_DETAIL = (
    "the public actions of isolate c preserve the invariants; initialization and "
    "properties were not checked."
)


def _action_outcome(status: str, *, action="hit", isolate="c", reason=None, detail=None):
    """A per-action envelope exactly as the engine labels one."""
    evaluated = status in (oc.PASS, oc.FAIL)
    base = oc.make(
        "ivy_verify",
        status,
        reason=reason,
        detail=detail,
        evidence_=oc.evidence(
            "checks",
            evaluated=2 if evaluated else 0,
            discharged=2 if status == oc.PASS else (1 if status == oc.FAIL else 0),
            refuted=1 if status == oc.FAIL else 0,
            subjects=[isolate] if evaluated else [],
        ),
    )
    return oc.label_action_scoped(base, action=action, isolate=isolate)


def _fold_outcome(status: str, *, reason=None, detail: str):
    """The per-action fan-out's fold envelope (Slice B2's captured shape)."""
    return oc.make(
        "ivy_verify",
        status,
        reason=reason,
        detail=detail,
        evidence_=oc.evidence(
            "checks",
            evaluated=3,
            discharged=3 if status == oc.PASS else 2,
            refuted=0 if status == oc.PASS else 1,
            subjects=["a", "b", "z"] if status == oc.PASS else ["a", "b"],
            unevaluated=[] if status == oc.PASS else ["z"],
        ),
        mode="action_fan_out",
        subject="c",
    )


def _wire(outcome: dict, **extra) -> str:
    """The result as the runtime delivers it: the reply header, then no body."""
    payload = {
        "success": outcome["status"] == oc.PASS,
        "duration_seconds": 0.38,
        "check_results": {"total": 2, "passed": 2, "failed": 0, "failed_checks": []},
        "outcome": outcome,
    }
    payload.update(extra)
    return reply_text(payload)


# --- the parser ----------------------------------------------------------------


def test_a_per_action_subject_is_the_action_and_the_isolate_comes_from_the_prefix():
    """``subject`` is the action under ``mode: action``; the isolate is read from the prefix."""
    result = parse_rendered_result(_wire(_action_outcome(oc.PASS)), tool="ivy_verify")
    assert result.mode == "action"
    assert result.kv["Action"] == "hit"
    assert result.kv["Isolate"] == "c"
    assert scope_phrase(result) == "action hit of isolate c"


def test_an_error_with_only_the_bare_prefix_still_names_the_isolate():
    """An ERROR's detail carries the prefix too, so its isolate is named."""
    outcome = _action_outcome(
        oc.ERROR, action="nope", isolate="this", reason="unknown_action",
        detail="nope is not an exported action of any isolate",
    )
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert (result.kv["Action"], result.kv["Isolate"]) == ("nope", "this")


def test_an_unreadable_prefix_takes_the_isolate_from_the_call():
    """R9: "with the isolate taken from the detail prefix or the call's input"."""
    outcome = dict(_action_outcome(oc.PASS), detail="something else entirely")
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert "Isolate" not in result.kv
    assert scope_phrase(result, "c") == "action hit of isolate c"
    assert scope_phrase(result, None) == "action hit of isolate ?"


def test_a_prefix_naming_another_action_is_not_trusted_for_the_isolate():
    """A prefix about a different action than ``subject`` names no isolate."""
    outcome = dict(_action_outcome(oc.PASS), detail="action other of isolate d: x")
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert "Isolate" not in result.kv
    assert scope_phrase(result, "c") == "action hit of isolate c"


def test_a_fold_names_the_public_actions_of_its_isolate():
    """A fold's ``subject`` is its isolate, and it names no single action."""
    outcome = _fold_outcome(oc.PASS, detail=FOLD_PASS_DETAIL)
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert result.mode == "action_fan_out"
    assert result.kv["Isolate"] == "c"
    assert "Action" not in result.kv
    assert scope_phrase(result) == "the public actions of isolate c"


def test_a_whole_isolate_result_has_no_scope_phrase():
    """A run with no per-action mode keeps the isolate rendering it always had."""
    outcome = oc.make(
        "ivy_verify", oc.PASS,
        evidence_=oc.evidence("checks", evaluated=2, discharged=2, subjects=["c"]),
    )
    result = parse_rendered_result(_wire(outcome), tool="ivy_verify")
    assert result.mode is None
    assert scope_phrase(result, "c") is None


# --- the verdict line ------------------------------------------------------------


def _line(outcome: dict, *, tool_input: dict | None = None, **extra) -> str:
    out = run_hook(IVY_VERIFY, _wire(outcome, **extra), tool_input=tool_input)
    return out["hookSpecificOutput"]["additionalContext"]


def test_a_per_action_pass_keeps_the_caveat():
    """Today a PASS returns the bare line, so the caveat never reached the model."""
    assert _line(_action_outcome(oc.PASS)) == (
        f"PASS: action hit of isolate c (0.38s) -- {PASS_DETAIL}"
    )


def test_a_per_action_pass_without_a_detail_still_says_it_is_not_an_isolate_verdict():
    """With no detail to quote, the line says the caveat in its own words."""
    outcome = dict(_action_outcome(oc.PASS), detail="")
    line = _line(outcome, tool_input={"isolate": "c", "action": "hit"})
    assert line.startswith("PASS: action hit of isolate c (0.38s) -- ")
    assert "not an isolate verdict" in line
    assert "initialization and properties were not checked" in line


def test_a_per_action_fail_names_the_action_and_the_isolate():
    """A per-action FAIL quotes the engine's detail, which names the action."""
    outcome = _action_outcome(oc.FAIL, reason="check_failed", detail="1 of 2 check(s) refuted")
    line = _line(outcome, success=False)
    assert line == (
        "FAIL: action hit of isolate c (0.38s) -- "
        "action hit of isolate c: 1 of 2 check(s) refuted"
    )


def test_a_per_action_error_names_the_action_and_licenses_nothing():
    """ERROR ``unknown_action`` names the action and licenses no claim."""
    outcome = _action_outcome(
        oc.ERROR, action="nope", isolate="this", reason="unknown_action",
        detail="nope is not an exported action of any isolate",
    )
    line = _line(outcome, success=False)
    assert line.startswith("ERROR: action nope of isolate this (0.38s) -- unknown_action: ")
    assert "action nope of isolate this: nope is not an exported action" in line
    assert "no resolution claim is licensed" in line


def test_an_unreadable_prefix_names_the_isolate_from_the_calls_input():
    """The call's ``isolate=`` names the isolate when the prefix cannot."""
    outcome = dict(_action_outcome(oc.PASS), detail="something else entirely")
    line = _line(outcome, tool_input={"relative_path": "f.ivy", "isolate": "c", "action": "hit"})
    assert line.startswith("PASS: action hit of isolate c (0.38s) -- ")


def test_a_fold_pass_keeps_the_caveat():
    """Even an all-PASS fold is not the isolate's PASS (map #9's 33 ruling 5)."""
    line = _line(_fold_outcome(oc.PASS, detail=FOLD_PASS_DETAIL))
    assert line == f"PASS: the public actions of isolate c (0.38s) -- {FOLD_PASS_DETAIL}"


def test_a_fold_fail_names_the_refuted_action():
    """A fold's FAIL quotes the detail that names each refuted action."""
    detail = "the public actions of isolate c: b: check_failed; z: timeout"
    line = _line(_fold_outcome(oc.FAIL, reason="check_failed", detail=detail), success=False)
    assert line == f"FAIL: the public actions of isolate c (0.38s) -- {detail}"


def test_a_whole_isolate_pass_is_still_the_bare_line():
    """Unchanged: a whole-isolate PASS is the bare verdict line."""
    outcome = oc.make(
        "ivy_verify", oc.PASS,
        evidence_=oc.evidence("checks", evaluated=2, discharged=2, subjects=["c"]),
        subject="c",
    )
    assert _line(outcome) == "PASS: c (0.38s)"


# --- the G4 directive ------------------------------------------------------------


def _g4(tmp_path: Path, outcome: dict, **extra) -> tuple[dict, list]:
    ws = _make_workspace(str(tmp_path), workflow="refine", phase="executed")
    out = _run(
        RECORD_WORKFLOW_ERROR,
        {
            "tool_name": IVY_VERIFY,
            "tool_input": {"relative_path": "f.ivy", "isolate": "c", "action": "hit"},
            "tool_response": _wire(outcome, **extra),
        },
        env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
    )
    return out, _read_journal(ws["journal"])


def _ctx(out: dict) -> str:
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_the_g4_directive_names_a_per_action_mode(tmp_path):
    """The directive names the mode and that a SOUND licenses no isolate claim."""
    out, _ = _g4(tmp_path, _action_outcome(oc.PASS))
    ctx = _ctx(out)
    assert "- Mode: action -- action hit of isolate c" in ctx
    assert "licenses no claim about isolate c" in ctx
    assert "(PASS, mode action, action hit of isolate c)" in out["systemMessage"]


def test_the_g4_directive_names_the_fold_mode(tmp_path):
    """The fold's mode is named, with the same caveat for the critics."""
    out, _ = _g4(tmp_path, _fold_outcome(oc.PASS, detail=FOLD_PASS_DETAIL))
    ctx = _ctx(out)
    assert "- Mode: action_fan_out -- the public actions of isolate c" in ctx
    assert "licenses no claim about isolate c" in ctx


def test_a_per_action_error_names_the_mode_and_dispatches_nothing(tmp_path):
    """A per-action ERROR dispatches no gate, and its context names the mode."""
    outcome = _action_outcome(
        oc.ERROR, action="hit", isolate="c", reason="unknown_action",
        detail="hit is not an exported action of any isolate",
    )
    out, events = _g4(tmp_path, outcome, success=False)
    ctx = _ctx(out)
    assert "NOT dispatched" in ctx
    assert "Mode: action -- action hit of isolate c" in ctx
    assert not any(e["type"] == "gate_dispatched" for e in events)


def test_a_whole_isolate_directive_carries_no_mode_line(tmp_path):
    """A result with no mode leaves the directive and its line unchanged."""
    outcome = oc.make(
        "ivy_verify", oc.PASS,
        evidence_=oc.evidence("checks", evaluated=2, discharged=2, subjects=["c"]),
    )
    out, _ = _g4(tmp_path, outcome)
    assert "- Mode:" not in _ctx(out)
    assert "after ivy_verify (PASS) on protocol=bgp" in out["systemMessage"]


def test_an_isolate_fan_out_directive_is_unchanged(tmp_path):
    """R9 names the two per-action modes; the isolate fan-out's directive is untouched.

    ``mode: "fan_out"`` folds whole-isolate runs, so it is an isolate-level
    verdict like any other and carries no per-action caveat.
    """
    outcome = oc.make(
        "ivy_verify", oc.PASS,
        evidence_=oc.evidence("checks", evaluated=2, discharged=2, subjects=["a", "b"]),
        mode="fan_out",
    )
    out, _ = _g4(tmp_path, outcome)
    assert "- Mode:" not in _ctx(out)
    assert "after ivy_verify (PASS) on protocol=bgp" in out["systemMessage"]
