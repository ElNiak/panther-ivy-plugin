#!/usr/bin/env python3
"""PostToolUse hook: one workflow-neutral verdict line per ivy-tools result.

The ivy-lsp MCP server renders every tool result to markdown before it leaves
the server, so the model has already seen the full result by the time this
hook runs. What it has not seen is the outcome stated in one line, in the
outcome contract's own words -- that is the only thing this hook adds.

The line is the same in every workflow (style-composition map, ticket 07):
how a workflow *presents* a result is its overlay's business, so the data the
overlay presents must not vary with the workflow. Until 2026-09-23 this hook
kept a phrasing per workflow, keyed on names (``scaffold``) the workflow
vocabulary had already retired.

Two shapes, by what the parser can model:

* ``ivy_verify`` / ``ivy_compile`` / ``ivy_iut_test`` carry a verdict, so the
  hook emits ``<STATUS>: <subject> (<duration>)`` as ``additionalContext``.
  STATUS is the outcome contract's word (PASS / FAIL / VACUOUS / INCOMPLETE /
  ERROR); a non-PASS line adds ``-- <detail>``. A run that settled nothing
  (VACUOUS / INCOMPLETE / ERROR) also says no resolution claim is licensed,
  because those states used to arrive wearing a verdict's clothes: a
  timed-out run rendered as FAIL, a vacuous one as PASS. A result carrying no
  status the parser can read says ``UNKNOWN`` -- a third state, never a
  failure. A per-action result (``mode`` ``action`` or ``action_fan_out``)
  names the action, or "the public actions", and the isolate as its subject,
  and adds the engine's detail on every status, PASS included: a per-action
  PASS checked one action's preservation of the invariants, never the
  isolate, and the detail is where the engine says so (Engine Landing 67 R9).
  A PASS whose outcome names units Ivy found nothing to prove in
  (``evidence.witness.no_obligations``) names them after ``--``, three at
  most and the rest counted, and wherever the line quotes the engine's detail
  the full nothing-to-prove clause in it is cut the same way: no line prints
  more than three such names.
* ``ivy_coverage`` / ``ivy_diagnostics`` / ``ivy_quality`` /
  ``ivy_assumptions`` / ``ivy_manifest`` carry no verdict the parser models,
  so the hook emits a one-line digest of the render's ``**Key**: value``
  pairs as the user-visible status line and adds nothing for the model,
  which already has the server's result.

The code and its tests are the spec; the per-tool markdown specs that used to
sit under ``styles/tool-renderers/`` described wording nothing read, and had
already drifted from it.

Non-blocking -- always exits 0.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    is_ivy_tool,
    read_stdin,
    run_hook_main,
    split_tool_name,
    unwrap_tool_response,
)
from lib.hook_utils.parsed_tools import (
    FAILURE_PHRASES,
    KV_SUMMARY_TOOLS,
    PARSED_TOOLS,
)
from lib.hook_utils.rendered_result import (
    NAMES_SHOWN_PER_LINE,
    OUTCOME_LABELS,
    PER_ACTION_CAVEAT,
    RenderedResult,
    parse_rendered_result,
    scope_phrase,
)


# The server's positive assertion that the run settled nothing about the model.
NON_VERDICT_OUTCOMES = ("vacuous", "incomplete", "error")

# Per verdict tool (one of `VERDICT_TOOLS`): the `**Key**` naming what the run
# was aimed at, and the word used when the render omits it. What a failure is
# called when the render carries no better description is `FAILURE_PHRASES`,
# shared with the journal's error pattern. `*` is the journal's sentinel for
# "no single isolate" (verify_result, journaling-writers.md §3): the run
# evaluated none or several. A run that evaluated exactly one is named by it,
# because the reader fills `Isolate` from the outcome's evidence when the
# evidence names one.
_SUBJECTS: dict[str, tuple[str, str]] = {
    "ivy_verify": ("Isolate", "*"),
    "ivy_compile": ("Target", "?"),
    "ivy_iut_test": ("Test", "unknown"),
}

# `KV_SUMMARY_TOOLS` get no `## <kind>: <status>` heading, so there is no
# verdict to render -- only the render's own key/value pairs to digest.

_NO_CLAIM = "Nothing was verified, so no resolution claim is licensed."

# A verdict line names at most `NAMES_SHOWN_PER_LINE` units with nothing to
# prove; the rest are counted as `+k more`. The engine's detail names every
# one, and the G4 directive repeats them all for the critics, so the line
# stays one line.


def _cut_nothing_to_prove(text: str, result: RenderedResult) -> str:
    """Replace the engine's full nothing-to-prove clause in ``text`` with the cut one.

    An exact string replace of the clause the contract builds from the same
    witness, never a parse of the detail: a text that does not carry the full
    clause is returned unchanged.

    Args:
        text: What the line is about to print after ``--``.
        result: The parsed result, whose witness names the units.

    Returns:
        ``text`` with the clause naming every unit replaced by the one naming
        three; ``text`` itself when the result names no unit.
    """
    full = result.no_obligations_clause()
    if full is None:
        return text
    return text.replace(full, result.no_obligations_clause(NAMES_SHOWN_PER_LINE))


def _failure_detail(result: RenderedResult, fallback: str) -> str:
    """Best failure description the rendered markdown actually carries."""
    if result.failed_count is not None:
        counts = f"{result.failed_count}/{result.total_count} checks failed"
        if result.failed_isolates:
            return f"{counts}: {', '.join(result.failed_isolates)}"
        return counts
    if result.error:
        return result.error
    if result.error_summary:
        return result.error_summary.splitlines()[0]
    return fallback


def verdict_line(
    base_tool: str, result: RenderedResult, requested_isolate: str | None = None
) -> str:
    """Render one tool result as the workflow-neutral verdict line.

    Args:
        base_tool: One of :data:`VERDICT_TOOLS`.
        result: The parsed markdown result.
        requested_isolate: The call's ``isolate=``, which names the isolate of
            a per-action result whose detail prefix cannot be read.

    Returns:
        ``<STATUS>: <subject> (<duration>)``, with ``-- <detail>`` on a
        failure, the reason and detail plus the no-claim sentence on a run that
        settled nothing, and an ``UNKNOWN`` line when the result carries no
        status at all. A per-action result's subject is ``action X of isolate
        I`` or ``the public actions of isolate I``, and its PASS keeps the
        engine's caveat after ``--``. A PASS naming units Ivy found nothing
        to prove in adds the contract's clause for them, three names at most;
        a quoted engine detail carrying the full clause shows the cut one.
        Never empty: an unreadable result is a
        third state the model must be told about, not a silence it can mistake
        for either outcome.
    """
    key, default = _SUBJECTS[base_tool]
    fallback = FAILURE_PHRASES[base_tool]
    scoped = scope_phrase(result, requested_isolate) if base_tool == "ivy_verify" else None
    subject = scoped or result.kv.get(key, default)
    iut = result.kv.get("IUT") if base_tool == "ivy_iut_test" else None
    if iut:
        subject = f"{subject} against {iut}"

    outcome = result.outcome()
    if outcome == "unknown":
        return f"UNKNOWN: {subject} -- the result carried no status the hook could read."

    line = f"{OUTCOME_LABELS[outcome]}: {subject} ({result.kv.get('Duration', '?')})"
    # A PASS is never silent about the units it had nothing to prove in:
    # they carry no verdict, and the PASS is not theirs.
    shown = result.no_obligations_clause(NAMES_SHOWN_PER_LINE)
    if scoped and outcome == "passed":
        # Never the bare line: a per-action PASS is not the isolate's PASS,
        # and the engine's detail is the sentence that says so. A fold's
        # detail already ends with the clause, in full; it is cut here.
        said = _cut_nothing_to_prove(result.detail or PER_ACTION_CAVEAT, result)
        if shown and shown not in said:
            said = f"{said} {shown}"
        return f"{line} -- {said}"
    if scoped and outcome == "failed":
        # The engine's detail names the action (or, for a fold, each refuted
        # action); the counts alone would name only the isolate.
        said = result.detail or _failure_detail(result, fallback)
        return f"{line} -- {_cut_nothing_to_prove(said, result)}"
    if outcome == "passed":
        return f"{line} -- {shown}" if shown else line
    if outcome == "failed":
        said = _failure_detail(result, fallback)
        return f"{line} -- {_cut_nothing_to_prove(said, result)}"

    why = ": ".join(part for part in (result.reason, result.detail) if part)
    why = _cut_nothing_to_prove(why, result)
    return f"{line}{f' -- {why}' if why else ''}. {_NO_CLAIM}"


def format_kv_summary(base_tool: str, result: RenderedResult) -> str | None:
    """Digest a render's key/value pairs into one status line.

    Args:
        base_tool: Bare tool name, used as the digest's label.
        result: The parsed markdown result.

    Returns:
        ``"[ivy-render] <tool>: k=v, k=v"``, or None when the render carries
        no column-0 ``**Key**: value`` pair at all (coverage's stats mode
        writes a percentage bar and prose, and reaches this branch empty).
    """
    if not result.kv:
        return None
    pairs = ", ".join(f"{key}={value}" for key, value in result.kv.items())
    return f"[ivy-render] {base_tool}: {pairs}"


def _match_tool(tool_name: str) -> str | None:
    """Return the bare tool name if this is a parsed ivy-tools result."""
    if not is_ivy_tool(tool_name, PARSED_TOOLS):
        return None
    return split_tool_name(tool_name)[1]


def main():
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    base_tool = _match_tool(tool_name)
    if not base_tool:
        emit_noop("PostToolUse", f"unrecognized tool '{tool_name}'")
        return

    text = unwrap_tool_response(data.get("tool_response", ""))
    if not text:
        emit_noop("PostToolUse", f"{base_tool} produced no rendered output")
        return
    result = parse_rendered_result(text, tool=base_tool)

    if base_tool in KV_SUMMARY_TOOLS:
        summary = format_kv_summary(base_tool, result)
        if summary:
            emit_hook_output("PostToolUse", system_message=summary)
        else:
            emit_noop("PostToolUse", f"{base_tool} rendered no key/value pairs")
        return

    tool_input = data.get("tool_input")
    requested = tool_input.get("isolate") if isinstance(tool_input, dict) else None
    emit_hook_output(
        "PostToolUse",
        system_message=f"[ivy-render] formatted {base_tool} result",
        additional_context=verdict_line(
            base_tool, result, requested if isinstance(requested, str) and requested else None
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
