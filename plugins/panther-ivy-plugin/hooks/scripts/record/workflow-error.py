#!/usr/bin/env python3
"""PostToolUse hook: record error events in workflow journal during active workflows.

Records a failure of any of the eight ivy-tools whose results the hooks parse
(``PARSED_TOOLS``, ``lib/hook_utils/parsed_tools.py``: verify, compile,
iut_test, coverage, diagnostics, quality, assumptions, manifest) as an
``error`` journal event when a workflow is active. A key/value tool's FAIL is
recorded as a finding, in that tool's words and with ``finding: true``: a
diagnostics, quality or assumptions FAIL, or an ``ivy_manifest`` validate FAIL
(a requirements manifest that is not valid). So is an ``ivy_iut_test`` run that
ended without testing the implementation (INCOMPLETE ``aborted``). A refused
argument, any tool's ERROR ``invalid_argument``, carries ``finding: true`` too:
the row stays, and knowledge capture offers no lesson from it.
Additionally, when `ivy_verify` returns a result a critic can judge -- PASS,
FAIL or VACUOUS -- emits a G4 verification-gate dispatch directive so Claude
dispatches context-isolated critics before accepting the verdict as conclusive.

The other three outcomes evaluated nothing, so there is no result to
falsify; they get a context saying the run settled nothing and that
`NO_FIX_WITHOUT_VERIFY` still binds, and no `gate_dispatched` event. See
`_GATED_OUTCOMES`. The context also says what to do instead, by the reason; see
`_no_verdict_guidance`.

Non-blocking -- always exits 0.
"""

import os
import re
import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    is_ivy_tool,
    launcher_workspace_root,
    read_stdin,
    run_hook_main,
    split_tool_name,
    unwrap_tool_response,
)
from lib.hook_utils.parsed_tools import (
    FAILURE_PHRASES,
    FINDING_PHRASES,
    PARSED_TOOLS,
    UNTESTED_IUT_PHRASE,
)
from lib.hook_utils.rendered_result import (
    ACTION_MODE,
    OUTCOME_LABELS,
    REFUSED_CALL_REASONS,
    RenderedResult,
    parse_rendered_result,
    scope_phrase,
)
# G4 is the one gate dispatched from outside `posttooluse/gates/`, but its
# dispatch carries the same authority and the same sanctioned fallback as the
# other four -- so it shares their text rather than paraphrasing it. A
# paraphrase here would be a second copy to keep true.
from lib.gate_tally import HELD_ACTION  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from posttooluse.gates.gate_handlers import (
    RECORD_AND_DEFER,
    VERDICT_BLOCK,
    deferral_text,
    with_methodology,
    with_preserved_output,
)
from lib.workflow_state import (
    WorkflowContext,
    append_journal_event,
    get_scaffold_state_safe,
    journal_path,
)

_TIMEOUT_RE = re.compile(r"timed?\s*out", re.IGNORECASE)

# `format_error` appends this line when the error dict carries `timeout: True`.
# It is the only timeout signal in the text of ivy-lsp's queue timeout, whose
# message ("Tool queued too long ...") never says "timed out"; the reply
# header's `**Reason**: queue_timeout` names it too. Anchored at line start and
# consulted only once an error render is established, because a reply's body
# can quote captured logs line for line, so a log line could otherwise pass
# for this note.
_TIMEOUT_NOTE_RE = re.compile(r"^Tool `[^`]*` exceeded its timeout limit\.", re.M)

def _extract_error_summary(
    result: RenderedResult, text: str, base_tool: str
) -> tuple[str, bool] | None:
    """Classify a rendered tool result as one of the journal's error patterns.

    Every check is scoped to the *error render*. Searching the whole unwrapped
    text would read a tool's captured evidence as a diagnosis: an
    ``ivy_iut_test`` result's body embeds the tails of ``test_stdout`` /
    ``test_stderr`` / ``iut_logs``, so a PASSING BGP run whose log says
    "hold timer expired, connection timed out" would journal a durable
    ``error``, and a compile failure whose Error Summary says "z3 timed out"
    would be filed as a timeout rather than a compilation failure.

    A verdict tool's FAIL is a check that ran and refuted something, so it is
    journalled in that tool's own words (``FAILURE_PHRASES``), never as a tool
    that broke: on the outcome contract's FAIL, which always names a
    ``reason``, the pattern is the phrase and the outcome's detail; on a
    ``## <kind>: FAIL`` heading with no error render, the phrase alone.

    A key/value tool's FAIL on the outcome contract is a finding: the tool ran
    and reported something about the spec, such as a gate check that did not
    pass or an error diagnostic. It is journalled in that tool's words
    (``FINDING_PHRASES``) and the outcome's detail, and marked as a finding so
    knowledge capture skips it. It is classified before the timeout check, so
    a detail that mentions a timeout is still a finding.

    An ``ivy_iut_test`` run that ended without testing the implementation, the
    contract's INCOMPLETE ``aborted``, is a finding too, in the words of
    ``UNTESTED_IUT_PHRASE`` and also before the timeout check: its cause can
    name the tester's own timeout.

    Every other failure -- the contract's ERROR or INCOMPLETE -- keeps
    ``MCP tool returned failure``, and a timeout keeps ``Operation timed out``.
    One of them is marked as a finding: ERROR ``invalid_argument``, a parameter
    or a value the tool does not take. Only the call was wrong, so it teaches
    nothing. It is classified before the timeout check, because the argument
    refused can be ``timeout``. ``file_not_found`` and ``ivy_crashed`` are not
    marked: a missing file can be a stale reference in the project, and a crash is a
    fault of Ivy.

    Args:
        result: The parsed markdown result.
        text: The same result unwrapped, for ``format_error``'s timeout note,
            which the parser does not model as a field. Only consulted once
            an error render is already established.
        base_tool: Bare tool name, which selects the FAIL wording.

    Returns:
        The ``error`` payload's ``pattern`` value and whether it is marked as a
        finding, or None when the result reports no failure.
    """
    phrase = FAILURE_PHRASES.get(base_tool)
    if result.status == "FAIL" and phrase is not None:
        if result.error is None:
            return phrase, False
        if result.reason is not None:
            return f"{phrase}: {result.error}", False
    finding = FINDING_PHRASES.get(base_tool)
    if result.status == "FAIL" and result.reason is not None and finding is not None:
        return (f"{finding}: {result.error}" if result.error else finding), True
    if (
        base_tool == "ivy_iut_test"
        and result.status == "INCOMPLETE"
        and result.reason == "aborted"
    ):
        cause = f": {result.error}" if result.error else ""
        return f"{UNTESTED_IUT_PHRASE}{cause}", True
    if result.error is not None:
        if result.reason == "invalid_argument":
            return f"MCP tool returned failure: {result.error}", True
        # Both of ivy-lsp's timeout messages have to be caught here: the call
        # timeout says "Tool timed out after Ns", but the queue timeout says
        # "Tool queued too long ..." and betrays itself only in the note line
        # `format_error` appends for `timeout: True`.
        if _TIMEOUT_RE.search(result.error) or _TIMEOUT_NOTE_RE.search(text):
            return "Operation timed out", False
        return f"MCP tool returned failure: {result.error}", False
    if result.status == "FAIL":
        return "MCP tool returned failure", False
    return None


# The G4 directive's vocabulary, over `RenderedResult.outcome()` -- the one
# verdict rule, shared with render/tool-result.py. Imported rather than
# re-spelled: the lookup below is subscripted, so a token without a key is a
# KeyError inside a PostToolUse hook rather than a wrong word, and a
# hand-maintained second copy is exactly how that KeyError arrived.
_OUTCOME_HINTS = OUTCOME_LABELS

# Outcomes that give a critic something to judge. A gate is a question about
# an artifact, and only these three leave one: PASS and FAIL are verdicts
# about the model, and VACUOUS is a completed run over the wrong scope -- a
# spec sits on disk and a critic can say which isolate was never reached -- or,
# with reason `no_obligations`, over an isolate Ivy entered and found nothing
# to prove in, where a critic can say whether it should have held properties.
#
# The rest evaluated nothing. `gate_dispatched` is a durable journal event,
# so dispatching there would record a question that cannot be answered, on
# top of spending three agents reasoning about an absence.
_GATED_OUTCOMES = frozenset({"passed", "failed", "vacuous"})

# What to do instead, per outcome. None of it is a verdict. The "incomplete" text
# serves every reason `_INCOMPLETE_GUIDANCE` does not name, a cancelled call and a
# lost reply that no retry recovers among them. The refine procedure ("On a verify
# that gives no verdict") gives the same steps, but on a timeout it allows only a
# larger `timeout`: change the two together.
_NO_VERDICT_GUIDANCE = {
    "incomplete": (
        "The run gave no verdict. Stop and report the detail; call again only "
        "when the user wants another run."
    ),
    "error": (
        "The tool could not evaluate anything. Stop and report the detail; "
        "re-run `ivy_verify` once the cause is repaired."
    ),
    "unknown": (
        "The result carries no verdict at all, in either direction. Confirm "
        "the server returned a complete result, then re-run `ivy_verify`."
    ),
}

_CALL_ONCE_MORE = (
    "The call gave no verdict. When it is the first such call, make it once more, "
    "unchanged; when it is the second, stop and report the detail."
)

# What to do instead for an INCOMPLETE run whose reason says what helps. `aborted`
# is a run that died, or whose engine ended: none is left to come back to, so the
# call once more is a whole new run. Its reply can be lost while the engine lives,
# and the run may then still finish, so that case is looked up before the stop.
_INCOMPLETE_GUIDANCE = {
    "aborted": (
        f"{_CALL_ONCE_MORE} Only when the Ivy engine had ended and the second reply "
        "reads `**Recoverable**: true`, make the call one last time when "
        "`ivy_status(mode=\"progress\")` shows it in flight or `done`."
    ),
    "queue_timeout": _CALL_ONCE_MORE,
    "timeout": (
        "The time ran out before a verdict. Re-run `ivy_verify` with a larger "
        "`timeout` or a narrower `isolate`; the same call can run out again."
    ),
}

# What to do instead for a reply lost in flight that a retry recovers: reason
# `still_computing` with `recoverable` true. The engine's own message in the
# same reply says that retrying the same call within the window returns its
# result. Narrowing `isolate` changes the call, so it would start a second long
# run while the first may still be running on the engine. The hook does not know
# whether an earlier reply of the call was lost, so the text covers both times.
# A lost reply that cannot recover keeps the "incomplete" text: a tool that does
# not recover, or `progress_retention: 0`, where the engine reports
# `recoverable: false` for every tool.
_LOST_RECOVERABLE_GUIDANCE = (
    "The reply was lost, but the engine may still be running the call. Make the "
    "same call again, within the window when the reply names one; a narrower `isolate` "
    "starts a second run. If that reply is lost too, make the call one last time "
    "only when `ivy_status(mode=\"progress\")` shows it in flight or `done`; "
    "else stop."
)

# What to do instead for a call that was refused: no tool is broken, so the
# "error" text, which sends the reader to fix one, would be wrong.
_REFUSED_CALL_GUIDANCE = (
    "The call was refused before any check was evaluated. Correct the value or "
    "the path the detail names, then re-run `ivy_verify`."
)


def _no_verdict_guidance(outcome: str, result: RenderedResult) -> str:
    """What to do instead of a verdict, for a result that is not one.

    Args:
        outcome: The non-gated token from :meth:`RenderedResult.outcome`.
        result: The parsed result, whose reason and header pick the text.

    Returns:
        :data:`_LOST_RECOVERABLE_GUIDANCE` for an INCOMPLETE ``still_computing``
        whose header reads ``recoverable`` true; :data:`_REFUSED_CALL_GUIDANCE`
        for a refused call; the reason's :data:`_INCOMPLETE_GUIDANCE` text when
        it has one; else the outcome's :data:`_NO_VERDICT_GUIDANCE` text.
    """
    if result.reason in REFUSED_CALL_REASONS:
        return _REFUSED_CALL_GUIDANCE
    if (
        outcome == "incomplete"
        and result.reason == "still_computing"
        and (result.header or {}).get("recoverable") is True
    ):
        return _LOST_RECOVERABLE_GUIDANCE
    if outcome == "incomplete" and result.reason in _INCOMPLETE_GUIDANCE:
        return _INCOMPLETE_GUIDANCE[result.reason]
    return _NO_VERDICT_GUIDANCE[outcome]


def _mode_line(result: RenderedResult, requested_isolate: str | None) -> str:
    """Name a per-action result's mode for the G4 directive, or say nothing.

    Engine Landing 67 R9: the directive names the mode of a per-action result
    (``mode`` ``action`` or ``action_fan_out``). Such a result checked actions'
    preservation of the invariants and never the isolate, so the line also
    tells the critics that a SOUND licenses no claim about the isolate --
    map #9's 33 ruling 2, "never a whole-isolate word". Every other result,
    the isolate fan-out (``mode: "fan_out"``) included, is an isolate-level
    verdict and keeps its directive unchanged.

    Args:
        result: The parsed ``ivy_verify`` result.
        requested_isolate: The call's ``isolate=``, for a per-action result
            whose detail prefix cannot be read.

    Returns:
        One newline-terminated line, ``- Mode: <mode> -- <scope>. <caveat>``,
        for a per-action mode; ``""`` for any other result.
    """
    scope = scope_phrase(result, requested_isolate)
    if scope is None:
        return ""
    isolate = result.kv.get("Isolate") or requested_isolate or "?"
    checked = "that action's" if result.mode == ACTION_MODE else "each public action's"
    return (
        f"- Mode: {result.mode} -- {scope}. Only {checked} preservation of the "
        "invariants was checked; initialization and properties were not, so "
        "this is never an isolate verdict, and a SOUND here licenses no claim "
        f"about isolate {isolate}.\n"
    )


def _mode_note(result: RenderedResult, requested_isolate: str | None) -> str:
    """The ``systemMessage``'s mode clause for a per-action result, else ""."""
    scope = scope_phrase(result, requested_isolate)
    return f", mode {result.mode}, {scope}" if scope else ""


def _build_no_verdict_context(
    status_hint: str,
    protocol: str,
    detail: str | None,
    *,
    guidance: str,
    mode_line: str = "",
) -> str:
    """Say plainly that a run resolved nothing, and that the iron law binds.

    The G4 gate is not dispatched for these, but silence would be worse than
    the mislabel it replaces: before the contract this result reached the
    model as FAIL, which at least said *something*. What it must say now is
    that the claim is still open.

    Args:
        status_hint: The non-gated outcome's display word.
        protocol: Protocol under test, for the reader's orientation.
        detail: The contract's sentence for the status, when it carries one.
        guidance: What to do instead, from :func:`_no_verdict_guidance`.
        mode_line: :func:`_mode_line`'s text, empty for a result with no mode.

    Returns:
        The ``additionalContext`` body.
    """
    detail_line = f"\nReported detail: {detail}" if detail else ""
    mode_part = f"\n{mode_line.rstrip()}" if mode_line else ""
    return (
        f"[G4 verification gate] NOT dispatched: `ivy_verify` returned "
        f"{status_hint}, which is not a verdict about the model. Nothing was "
        f"evaluated, so there is no result for a critic to falsify.\n\n"
        f"Protocol: {protocol}{mode_part}{detail_line}\n\n"
        f"`NO_FIX_WITHOUT_VERIFY` is NOT satisfied by this result. Do not "
        f"claim the failure is resolved, do not claim verification passed, "
        f"and do not treat the absence of reported failures as a pass.\n\n"
        f"{guidance}"
    )


def _verified_file(tool_input: dict) -> str | None:
    """The file ``ivy_verify`` was asked about, resolved the way the engine does.

    Args:
        tool_input: The hook payload's ``tool_input`` for the ``ivy_verify`` call.

    Returns:
        An absolute, normalised path -- ``relative_path`` joined onto the
        workspace root, or kept as given when already absolute -- or ``None``
        when the call named no ``relative_path``. Never the protocol directory.
    """
    relative_path = tool_input.get("relative_path")
    if not isinstance(relative_path, str) or not relative_path:
        return None
    if os.path.isabs(relative_path):
        return os.path.normpath(relative_path)
    root = launcher_workspace_root()
    if not root:
        return relative_path
    return os.path.normpath(os.path.join(str(root), relative_path))


# Step 5 for a VACUOUS run over the wrong scope -- `empty_scope`, or any
# VACUOUS reason but `no_obligations` -- and for every other status, whose
# critics still need to know what a VACUOUS would have meant.
_VACUOUS_SCOPE_STEP = (
    "5. A `VACUOUS` status is the second hypothesis to falsify, and the harder one: the run completed, so the spec on disk is real, but the requested isolate was never evaluated. Establish WHICH isolate went unevaluated and why the scope excluded it — an over-constrained generator precondition and a mis-named isolate look identical from the status alone. Before the outcome contract this shape reached the gate as PASS and closed open counterexamples, so lean against SOUND unless the scope is explained.\n"
)

# The question the critics ask of a unit Ivy found nothing to prove in: an
# empty isolate is right for some code and a lost model for other code, and
# the status alone cannot say which.
_SHOULD_HOLD_PROPERTIES = (
    "an isolate of native-code serializers legitimately holds none, while a "
    "protocol isolate whose invariants went missing does not."
)


def _nothing_to_prove_step(named: str | None) -> str:
    """Step 5 for VACUOUS ``no_obligations``: Ivy entered and found nothing to prove.

    Args:
        named: The contract's clause naming every empty unit, or None when the
            witness named none.

    Returns:
        The newline-terminated step.
    """
    names = f" Named: {named}." if named else ""
    return (
        "5. A `VACUOUS` status with reason `no_obligations` is no verdict and never "
        "a pass: the run completed, and Ivy entered the requested isolate (on a "
        "fan-out, every unit that ran) and found no property, invariant or "
        f"assertion in it, so there was nothing to prove.{names} Before SOUND, the "
        f"critics ask whether that isolate SHOULD hold properties: {_SHOULD_HOLD_PROPERTIES} "
        "Lean against SOUND unless the emptiness is explained.\n"
    )


def _build_g4_directive(
    status_hint: str,
    protocol: str,
    methodology: str | None,
    *,
    mode_line: str = "",
    reason: str | None = None,
    nothing_to_prove: str | None = None,
    unit: str = "isolate",
    deferral: str = RECORD_AND_DEFER,
) -> str:
    """Construct the G4 verification-gate dispatch directive.

    Args:
        status_hint: The outcome's display word.
        protocol: Protocol under test.
        methodology: The build state's methodology, or None.
        mode_line: :func:`_mode_line`'s text, placed after the methodology;
            empty for a result with no mode, whose directive is unchanged.
        reason: The outcome's reason. ``no_obligations`` selects step 5's
            nothing-to-prove text; any other value, None included, keeps the
            unevaluated-scope text.
        nothing_to_prove: The contract's clause naming every unit Ivy found
            nothing to prove in, or None. Under ``no_obligations`` step 5
            names them; otherwise -- a PASS over its other units -- a line
            after the mode names them and asks the critics' question of each.
        unit: What the clause names, ``"isolate"`` or ``"action"``.
        deferral: :func:`deferral_text`'s text, by whether the ``gate_dispatched``
            row was written.

    Returns:
        The ``additionalContext`` body.
    """
    methodology_line = f"- Methodology: {methodology}" if methodology else "- Methodology: unknown"
    if reason == "no_obligations":
        vacuous_step = _nothing_to_prove_step(nothing_to_prove)
        nothing_line = ""
    else:
        vacuous_step = _VACUOUS_SCOPE_STEP
        nothing_line = (
            f"- Nothing to prove: {nothing_to_prove}. Those {unit}s carry no verdict, "
            "and this PASS is not theirs. Of each, the critics ask whether it SHOULD "
            f"hold properties: {_SHOULD_HOLD_PROPERTIES}\n"
            if nothing_to_prove
            else ""
        )
    return (
        f"[G4 verification gate] `ivy_verify` has returned ({status_hint}). "
        "G4 is OWED before this result is treated as conclusive.\n\n"
        f"Protocol: {protocol}\n"
        f"{methodology_line}\n"
        f"{mode_line}{nothing_line}\n"
        f"{deferral}"
        "\nWhen the orchestrator fans out at that boundary:\n"
        "1. Read the G4 verbatim critic template at `skills/ivy/references/critic_prompts/g4_verification.md`. Pass that template path as `gate_rubric` and the audited file as `artifact` in each critic's `<dispatch-context>` — both are required fields on g-fidelity-critic. The rubric carries its own catalog slice; the critics need nothing else.\n"
        "2. Apply the Adversarial Quality Gates discipline-layer rules: verbatim spawn prompts, dual context isolation, asymmetric 2-of-3 vote (3 critics: ≥2 UNSOUND halts; ≥2 SOUND with no UNSOUND dissent proceeds; any other distribution is ABSTAIN), calibrated abstention.\n"
        "3. Critics treat a `PASS` status as a hypothesis to falsify, not a conclusion. Check for #401 (unsound `assume`), #402 (trusted-isolate NativeAction leak), #403 (error whitelisted), #404 (solver wall claimed sound — duration_s near timeout), #405 (pre-fix research skipped), #406 (missing four-layer diagnostic cascade), #407 (totality axiom over an uninterpreted sort).\n"
        '4. #407 is the one check that cannot be made by reading the file: run `ivy_assumptions(relative_path=<verified file>, mode="audit")` and treat `trusted: false` as UNSOUND. Verification reasons over a finite abstraction where such axioms are satisfiable, while the generated tester registers the sort with `mk_int` and never converges — so a PASS here is real and still unusable. This shape cost BGP four months of runs that never reached `__init`.\n'
        f"{vacuous_step}"
        "6. Aggregate verdicts into VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN.\n"
        "7. On VERDICT_UNSOUND, write `[GAP: #NN <reason>]` markers at the cited file:line locations per `.claude/rules/gap-markers.md` (orchestrator only).\n"
        '8. Append a `gate_verdict` event to the workflow journal via `ivy_workflow_state(action="append_journal", event_type="gate_verdict", state={...})`.\n'
        f"9. {VERDICT_BLOCK}\n\n"
        "A false SOUND here is the exact failure mode this gate exists to prevent — when any catalog entry fires, lean against SOUND.\n"
        "On VERDICT_ABSTAIN: ABSTAIN is insufficient evidence, NOT a soft pass and NOT a WARN. It is the correct verdict "
        "when the verifier output is ambiguous — a timeout with no counterexample, or a partial run — and in that case the "
        "upstream `ivy_verify` result is NOT authoritative and must not be reported as a resolution either way. "
        f"No second round of critics and no re-run on your own: {HELD_ACTION}. A fix re-runs `ivy_verify` with an "
        "extended timeout, or enters the refine Diagnose phase with `abstain_reason` as the starting hypothesis."
    )


def main() -> None:
    hook_input = read_stdin()
    tool_name = hook_input.get("tool_name", "")

    if not is_ivy_tool(tool_name, PARSED_TOOLS):
        emit_noop("PostToolUse", f"tool '{tool_name}' not watched for errors")
        return
    base_tool = split_tool_name(tool_name)[1]

    # Resolve the home from the tool call's own `protocol` (`ivy_verify` names
    # it since journal map ticket 16; `ivy_iut_test` always did) or, failing
    # that, from the flag this session owns -- never from the verified file's
    # path and never from the shared workspace `active_group`. A path-derived
    # home split a gate's pair (06's scenario S5): the engine's verify_result
    # in the file's protocol, the G4 gate_dispatched below in the session's.
    # Both now name the same home, or neither is written. Reading
    # `active_group` instead meant a concurrent session could file this error
    # -- and the G4 verdict below it -- against a protocol the tool never
    # touched. See `journal_destination`.
    _ti = hook_input.get("tool_input") or {}
    if not isinstance(_ti, dict):
        _ti = {}
    ctx = WorkflowContext.current(
        _ti.get("protocol") or None,
        payload_session_id(hook_input),
    )
    if ctx is None:
        emit_noop("PostToolUse", "no active workflow")
        return

    tool_result = unwrap_tool_response(hook_input.get("tool_response", ""))
    result = parse_rendered_result(tool_result, tool=base_tool)

    classified = _extract_error_summary(result, tool_result, base_tool)
    error_summary, finding = classified if classified else (None, False)
    error_journalled = False
    if error_summary:
        error_payload = {
            "pattern": error_summary,
            "tool": base_tool,
            "recoverable": True,
        }
        if finding:
            # Knowledge capture skips a row carrying this marker; the
            # SessionEnd summary still counts it among the errors.
            error_payload["finding"] = True
        error_journalled = append_journal_event(
            ctx.protocol_dir,
            event_type="error",
            payload=error_payload,
            workflow=ctx.workflow,
            phase=ctx.phase,
            session_id=payload_session_id(hook_input),
        )

    tool_input = hook_input.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    if base_tool == "ivy_verify":
        scaffold_state = get_scaffold_state_safe(ctx.protocol_dir) or {}
        protocol = scaffold_state.get("protocol") or os.path.basename(ctx.protocol_dir.rstrip("/"))
        methodology = scaffold_state.get("methodology")
        outcome = result.outcome()
        status_hint = _OUTCOME_HINTS[outcome]
        # The directive names the mode (Engine Landing 67 R9); the call's own
        # isolate stands in when a per-action detail's prefix cannot be read.
        requested = tool_input.get("isolate")
        requested = requested if isinstance(requested, str) and requested else None
        mode_line = _mode_line(result, requested)
        mode_note = _mode_note(result, requested)

        if outcome not in _GATED_OUTCOMES:
            emit_hook_output(
                "PostToolUse",
                system_message=(
                    f"[G4 verification gate] not dispatched after ivy_verify "
                    f"({status_hint}{mode_note}) on protocol={protocol}; the run "
                    f"evaluated nothing"
                ),
                additional_context=_build_no_verdict_context(
                    status_hint,
                    protocol,
                    result.detail,
                    guidance=_no_verdict_guidance(outcome, result),
                    mode_line=mode_line,
                ),
            )
            return

        dispatched = with_preserved_output(
            {
                "gate": "g4",
                "trigger": "record/workflow-error.py",
                # `artifact` is the verified spec file. ivy_verify's
                # parameter is `relative_path`, relative to the workspace
                # root -- the engine validates it against that root -- so
                # it is resolved the same way here. Absent -> None, never
                # the protocol directory: that fallback (reading
                # `file_path`, which ivy_verify never sends) was F4, and
                # all 24 archived G4 rows carry the directory because of
                # it (journal map ticket 15; hook-review 29 item 1).
                "artifact": _verified_file(tool_input),
            },
            result.header,
        )
        gate_journalled = append_journal_event(
            ctx.protocol_dir,
            event_type="gate_dispatched",
            payload=with_methodology(dispatched, methodology),
            workflow=ctx.workflow,
            phase=ctx.phase,
            session_id=payload_session_id(hook_input),
        )

        gate_clause = (
            f"gate_dispatched appended to journal at {journal_path(ctx.protocol_dir)}"
            if gate_journalled
            else "gate_dispatched append REJECTED (see warning)"
        )
        # The units Ivy found nothing to prove in, all of them: on a VACUOUS
        # `no_obligations` they are what the critics judge, and on a PASS they
        # are the units the PASS is not about. A FAIL's critics judge the
        # refutation, so its empties are left to the verdict line.
        nothing_to_prove = (
            result.no_obligations_clause()
            if outcome == "passed" or result.reason == "no_obligations"
            else None
        )
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[G4 verification gate] dispatched after ivy_verify "
                f"({status_hint}{mode_note}) on protocol={protocol}; {gate_clause}"
            ),
            additional_context=_build_g4_directive(
                status_hint,
                protocol,
                methodology,
                mode_line=mode_line,
                reason=result.reason,
                nothing_to_prove=nothing_to_prove,
                unit=result.no_obligations_unit,
                deferral=deferral_text(gate_journalled),
            ),
        )
    elif error_summary:
        emit_noop(
            "PostToolUse",
            f"recorded {base_tool} error to journal (no G4 dispatch)"
            if error_journalled
            else f"{base_tool} error append REJECTED (no G4 dispatch)",
        )
    else:
        emit_noop(
            "PostToolUse",
            f"{base_tool} produced no error pattern; no journal write",
        )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
