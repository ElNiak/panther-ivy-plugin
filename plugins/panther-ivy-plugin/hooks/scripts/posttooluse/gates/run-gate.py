#!/usr/bin/env python3
"""Parametric G-gate runner — `--id g0b|g2|g3|g5` (comma-joinable) dispatches via the registry.

The line above read `--id g2|g3|g5` until 2026-09-22 (hook-review ticket 21),
omitting the `--id g0b` registration in ``hooks.json``; ``INDEX.md`` is rendered
from it, so three index rows repeated the omission.

Replaces the per-gate dispatchers (`g2-modeling.py`, `g3-testspec.py`,
`g5-trace.py`). Threads a single `ctx` dict through the per-gate
handler pipeline declared in `registry.GATES`:

    _watches(gate, tool_name)?  →  parse_input → ctx
                                →  predicate
                                →  workflow gate (if workflow_required)
                                →  protocol_dir resolution
                                →  gate.dispatch(ctx)  # appends journal + emits hook

The journal-append and `emit_hook_output` calls live inside each
gate's `dispatch_<id>` function (in `gate_handlers.py`) so the
AST-discipline scanners can see the matching `journal_path(...)` and
T2-template `systemMessage` in the same source file. The runner itself
emits the output of a run in which no gate dispatched, and journals nothing
for it: a line for the user and a sentence for the model when G2 or G3 would
audit the file but for its lying outside the workflow's protocol, and
otherwise an `emit_noop` naming why each gate did not fire.

Non-blocking — always exits 0 except when argparse rejects an unknown
`--id`.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    is_ivy_tool,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id
from lib.workflow_state import (
    WorkflowContext,
    find_active_flags,
    get_active_workflow,
    home_label,
    journal_destination,
)
from posttooluse.gates.registry import GATES


def _watches(gate, tool_name: str) -> bool:
    """Whether ``gate`` watches the tool this PostToolUse event names.

    ``watched_tools`` mixes two vocabularies. Built-in tool names (``Edit``,
    ``Write``, ``Bash``, ``NotebookEdit``) arrive verbatim and compare by
    equality. An ``ivy_``-prefixed entry names an MCP tool, which arrives as
    its FULL name (``mcp__..._ivy-tools__ivy_iut_test``) and must be matched
    on the server segment too -- the equality comparison this replaced is why
    G5 never fired once after the May refactor.

    Args:
        gate: The registry entry being dispatched.
        tool_name: Value of the ``tool_name`` stdin field.

    Returns:
        True iff the gate should proceed to ``parse_input``.
    """
    ivy_bases = frozenset(t for t in gate.watched_tools if t.startswith("ivy_"))
    if tool_name in (gate.watched_tools - ivy_bases):
        return True
    return bool(ivy_bases) and is_ivy_tool(tool_name, ivy_bases)


def _parse_ids(raw: str) -> list[str]:
    """Validate a comma-separated ``--id`` list against the registry."""
    ids = [part.strip() for part in raw.split(",") if part.strip()]
    unknown = [i for i in ids if i not in GATES]
    if not ids or unknown:
        raise argparse.ArgumentTypeError(
            f"unknown gate id(s) {unknown or raw!r}; known: {sorted(GATES)}"
        )
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(description="Parametric G-gate runner.")
    parser.add_argument(
        "--id", required=True, type=_parse_ids,
        help=(
            "Gate id, or a comma-separated list of gates sharing one matcher "
            "(e.g. 'g2,g3'). Known: " + ", ".join(sorted(GATES))
        ),
    )
    args = parser.parse_args()

    hook_input = read_stdin()
    if not hook_input:
        emit_noop("PostToolUse", f"{','.join(args.id)} skipped: no hook input")
        return

    # One process may host several gates that share a matcher. Their predicates
    # decide which — for g2/g3 those are `_is_layer_file` and `_is_test_spec`,
    # mutually exclusive by construction, so at most one fires. Each still runs
    # its OWN dispatch, which is what keeps the ids of
    # `gate_dispatched{gate: g2|g3}` as they always were: a merged dispatch
    # emitting a single shared id would silently change them.
    skipped: list[str] = []
    for gate_id in args.id:
        reason = _dispatch_one(GATES[gate_id], hook_input)
        if reason is None:
            return  # the gate has emitted its own output
        skipped.append(reason)

    emit_noop("PostToolUse", "; ".join(skipped))


def _no_one_workflow(session_id: "str | None") -> str:
    """What the skip line calls the active workflow when no single one resolved.

    A session with several flags has no single home either, and a gate is never
    filed on a guess between them.

    Args:
        session_id: The calling session's id, or ``None`` when the payload names none.

    Returns:
        ``"none"``, or the workflows this session has active, each with its home.
    """
    flags = [(home, get_active_workflow(home) or {}) for home in find_active_flags()]
    own = [
        f"{flag.get('workflow', '?')} in {home_label(home)}"
        for home, flag in flags
        if session_id and flag.get("session_id") == session_id
    ]
    if len(own) < 2:
        return "none"
    return f"undecided, this session has more than one ({', '.join(own)})"


def _dispatch_one(gate, hook_input: dict) -> "str | None":
    """Run one gate's pipeline.

    Returns:
        ``None`` when the gate dispatched, or said that it does not audit this
        file — it has emitted its own hook output and no caller should emit
        again. Otherwise the reason it did not fire,
        for the caller to report. Skips return a reason rather than emitting
        one themselves precisely because several gates can share a process: a
        g2 skip must not consume the turn that g3 still needs.
    """
    tool_name = hook_input.get("tool_name", "")
    if not _watches(gate, tool_name):
        return f"tool '{tool_name}' not watched by {gate.id}"

    ctx = gate.parse_input(hook_input)
    if ctx is None:
        return f"{gate.id} skipped: parse_input returned None"

    # Which home this gate is filed in is decided from the tool call that fired
    # it and from the session that made the call -- never from the
    # workspace-global `active_group`, and never from the artifact's path
    # (journal map ticket 06, landed by 16). `ivy_iut_test` names its protocol
    # outright; the file-editing tools name none, so the gate goes to the one
    # home whose flag this session owns, and the edited file stays data inside
    # the row (04's `artifact`). Until 2026-09-22 the path came first, which
    # filed a minip workflow's G3 on a bgp test file in bgp, where minip's
    # owed_gates never read it. `active_group` is shared mutable state that any
    # concurrent session -- or a gate fan-out, which has been observed flipping
    # it -- can change between the edit and the gate firing; when it did, the
    # verdict was journalled against another protocol entirely: not lost,
    # filed wrong, which quietly corrupts the record two workflows read.
    # See `journal_destination`.
    tool_input = hook_input.get("tool_input") or {}
    protocol_hint = tool_input.get("protocol") or None
    session_id = payload_session_id(hook_input)

    # Populate the context BEFORE the predicate runs. `predicate_g0b` reads
    # `ctx["protocol_dir"]` to locate the journal and returns False without it,
    # but until 2026-09-09 this block ran *after* the predicate -- so G0b could
    # never fire, and every invocation emitted
    # "[ivy-noop] g0b skipped: predicate returned False", which reads like
    # "no unpaired plan_approved" but meant "the runner never gave the predicate
    # what it needs". `predicate_g2` and `predicate_g3` read protocol_dir too:
    # they audit only the files under it.
    # `predicate_g0b` needs the raw payload to resolve the session id the same
    # way the watermark hook did, so that its ownership test compares like with
    # like. Handed over whole rather than as a bare session_id: resolution has a
    # priority chain (payload > env > canonical > workspace file) and passing
    # only the payload's field would silently skip the rest of it.
    ctx["hook_input"] = hook_input

    # Read only by a gate that has a workflow requirement: G0b and G5 have none,
    # and computed it for nothing until hook-review ticket 30 (site 16).
    workflow_ctx = None
    if gate.workflow_required:
        workflow_ctx = WorkflowContext.current(protocol_hint, session_id)
        ctx["workflow_ctx"] = workflow_ctx
        ctx["protocol_dir"] = workflow_ctx.protocol_dir if workflow_ctx else None
    else:
        ctx["workflow_ctx"] = None
        ctx["protocol_dir"] = journal_destination(protocol_hint, session_id)

    fires = gate.predicate(ctx)
    outside_protocol = ctx.get("outside_protocol")
    if not fires and outside_protocol is None:
        # A parse that already knows why the gate cannot fire says so via
        # `skip_reason`; "predicate returned False" alone hides, for instance,
        # a G0b plan_approved that another session appended.
        return ctx.get("skip_reason") or f"{gate.id} skipped: predicate returned False"

    # Workflow gate (G2/G3 fire under the workflows that edit model code; G5
    # and G0b have no workflow_required).
    if gate.workflow_required and (
        workflow_ctx is None or workflow_ctx.workflow not in gate.workflow_required
    ):
        active = workflow_ctx.workflow if workflow_ctx else _no_one_workflow(session_id)
        required = ", ".join(sorted(gate.workflow_required))
        return f"{gate.id} fires only under {required}; active workflow: {active}"

    if outside_protocol is not None:
        line, sentence = outside_protocol
        emit_hook_output(
            "PostToolUse", system_message=line, additional_context=sentence
        )
        return None

    gate.dispatch(ctx)
    return None


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
