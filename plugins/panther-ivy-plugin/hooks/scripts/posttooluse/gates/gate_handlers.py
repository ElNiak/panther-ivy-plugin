#!/usr/bin/env python3
"""Per-gate handler functions for the parametric G-gate runner.

Each gate (g2, g3, g5) provides three handlers — `parse_<id>`,
`predicate_<id>`, `dispatch_<id>` — referenced from the GATES
registry in `registry.py` and orchestrated by `run-gate.py`. Handlers
communicate via a single `ctx` dict the runner threads through:

    run-gate: _watches(gate, tool_name)
        →  parse_<id>(hook_input) → ctx
        →  set ctx["protocol_dir"] + ctx["workflow_ctx"]
        →  predicate_<id>(ctx)
        →  workflow gate (if workflow_required)
        →  dispatch_<id>(ctx)

The context is populated BEFORE the predicate, and that ordering is load-bearing:
`predicate_g0b` reads `ctx["protocol_dir"]` to locate the journal and returns
False without it. It used to be populated after, so G0b never fired once.
`predicate_g2` and `predicate_g3` read the key too, to tell a file of the
workflow's own protocol from one no gate audits.

A `parse_<id>` that already knows the gate cannot fire may return a ctx
carrying `skip_reason`; the runner emits that instead of its generic
"predicate returned False" noop.

A `predicate_<id>` that says no only because the file lies outside the
workflow's protocol leaves `outside_protocol` in the ctx: the user's line and
the model's sentence, which the runner emits in place of a noop once its
workflow gate has passed.

Each `dispatch_<id>` owns the per-gate `additionalContext` directive,
the `gate_dispatched` journal payload shape, and the user-visible T2
`systemMessage`. Bodies are lifted (where possible) from the pre-PR3
dispatchers (`g2-modeling.py`, `g3-testspec.py`, `g5-trace.py`) so the
existing test assertions on the directive prose and journal payloads
continue to hold.

Why dispatch is one function per gate (not parameterized):
- G2/G3 systemMessage prefixes differ (`[G2 modeling gate]` vs
  `[G3 test-spec gate]`); G5 names the test and IUT instead of a basename.
- G2 and G3 write the same payload keys; G5 nests an `artifacts`
  dict; G0b's `artifact` is the PLAN file and the action it judges
  rides beside it as `observed_action` (journal map ticket 15, from
  04: `artifact` is a path to the one thing the gate judged, never
  free text -- five archived G0b rows held whole heredocs there).
- `methodology` is written only when the build state has one
  (`with_methodology`); 49 rows since May carried `null`.
- G5's directive embeds `must NOT invoke ivy_iut_test`, the others
  do not.
- A builder subagent's G2/G3 directive under `build` names the
  gate-stopped exit in place of the deferral's "END THE TURN"
  sentence, with its values filled (`_deferral`; Workflow Navigation
  Landing 50, 47's R6).
- Workflow-context resolution differs: G2/G3 read it from
  `WorkflowContext.current()` (set by the runner into ctx); G5
  reads it from `get_active_workflow(protocol_dir)` because
  `ivy_iut_test` invocations have no `WorkflowContext.current()`.

The discipline tests (`test_hook_output_discipline.py`,
`test_observability_write_discipline.py`) AST-scan each
state-writing hook for an f-string `systemMessage` that matches T2
(`"... appended to journal at <path>"`) and a `journal_path(...)`
call. Each `dispatch_<id>` below contains both, satisfying the
discipline.
"""

import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.gate_tally import HELD_ACTION
from lib.hook_utils import emit_hook_output, unwrap_tool_response
from lib.hook_utils.agent_identity import resolve_agent
from lib.hook_utils.rendered_result import parse_rendered_result
# Imported by name onto this module so unit tests can patch them here.
from lib.hook_utils.session import (
    has_plan_approved_watermark,
    payload_session_id,
    plan_approved_is_ours,
)
from lib.workflow_state import (
    PLUGIN_HOME,
    append_journal_event,
    get_active_workflow,
    get_scaffold_state_safe,
    home_label,
    journal_path,
)
from lib.workflow_state.journal import get_journal_entries
# The journal-timestamp reader the owed-gates drain already uses: aware, and
# None -- never a raise -- for a value that is not an ISO timestamp.
from lib.workflow_state.owed_gates import _parse as _parse_ts


# ---------------------------------------------------------------- helpers


def _is_layer_file(file_path: str) -> bool:
    """True for .ivy files that are NOT test specs."""
    if not file_path.endswith(".ivy"):
        return False
    name = os.path.basename(file_path)
    return "_test_" not in name and not name.endswith("_test.ivy")


def _is_test_spec(file_path: str) -> bool:
    """True for .ivy files that are test specs (name contains `_test_` or ends `_test.ivy`)."""
    if not file_path.endswith(".ivy"):
        return False
    name = os.path.basename(file_path)
    return "_test_" in name or name.endswith("_test.ivy")


def _same_directory(one: Path, other: str) -> bool:
    """Whether two paths name one directory; one that does not exist names none."""
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def _directory_left(ctx: dict) -> Optional[str]:
    """Name the workflow's protocol directory when the written file lies outside it.

    The written path is resolved first, so a link counts as the file it leads to.
    Its directories are then compared with the home by identity, not by name: a
    disk that ignores case has several spellings of one directory, and resolving
    a path does not reduce them to one. A file that does not exist yet is measured
    by the directories above it that do. The home is the one directory measured: a
    copy of a protocol inside the attack model belongs to the attack model.

    Args:
        ctx: The runner's context, holding the written file and the home of the
            workflow this session owns.

    Returns:
        ``protocol-testing/<protocol>/``, or ``None`` when the file lies under it.
        ``None`` too when there is no home: this session then has no active
        workflow, or more than one, and the runner's workflow gate says which.
    """
    protocol_dir = ctx.get("protocol_dir")
    if not protocol_dir:
        return None
    written = Path(os.path.realpath(ctx["file_path"]))
    if any(_same_directory(parent, protocol_dir) for parent in written.parents):
        return None
    home = home_label(protocol_dir)
    return "protocol-testing/" if home == PLUGIN_HOME else f"protocol-testing/{home}/"


def _unaudited(file_path: str, directory: str) -> str:
    """The sentence that tells the model no gate audits a file it wrote.

    Args:
        file_path: The written file, outside the workflow's protocol.
        directory: The directory it lies outside, from ``_directory_left``.

    Returns:
        One sentence, naming the file a link leads to and saying when that file is
        the standard library's.
    """
    written = os.path.realpath(file_path)
    parts = Path(written).parts
    shared = ("ivy", "include") in zip(parts, parts[1:])
    library = "part of the standard library, which every protocol shares, and "
    return (
        f"`{written}` is {library if shared else ''}outside this checkout's "
        f"`{directory}`, "
        "the active workflow's protocol directory, so no gate audits it."
    )


def _resolve_workflow_phase(
    workflow_ctx: object,
    protocol_dir: Optional[str],
) -> "tuple[str | None, str | None]":
    """Resolve (workflow, phase) from ctx['workflow_ctx'] or active-workflow YAML."""
    if workflow_ctx is not None:
        return workflow_ctx.workflow, workflow_ctx.phase  # type: ignore[attr-defined]
    if protocol_dir:
        state = get_active_workflow(protocol_dir) or {}
        return state.get("workflow"), state.get("phase")
    return None, None


# What a gate hook says now that the fan-out has moved (ticket 03, D9 + D12).
#
# Hooks detect and record; the ORCHESTRATOR dispatches. This text deliberately
# does not ask for a fan-out, because asking here has never produced one.
# Measured: at least 6 hook-gate directives reached a model (`run-gate.py` fired
# 5 times, plus the G0b of the ticket-07 session) and produced 0 fan-outs, while
# all 11 observed fan-outs sit at orchestrator turn boundaries or plan-locked
# decisions. Mid-turn dispatch has a clean zero.
#
# The previous text here asserted "the fan-out has in fact never run once". That
# was false as written -- it has run 11 times; what has never run is a fan-out
# produced by a HOOK directive. The narrowed claim is the one the evidence
# supports, and getting it wrong mattered: it made a delivery problem look like a
# total absence, which is a different repair.
#
# D12 keeps BOTH halves of the hand-off: the durable `gate_dispatched` record
# appended just above, and this in-turn statement. The orchestrator drains the
# record at its next turn boundary (`skills/ivy/SKILL.md` § "Phase 1.4 -- Owed
# gates"). The drain is idempotent by pairing -- a gate stays owed on a file, plan
# or run only while no `gate_verdict` on it is newer than its `gate_dispatched` --
# so re-reading the journal twice cannot dispatch twice. A durable record nobody
# consumes is this plugin's recurring failure shape, so writer and consumer land
# together.
#
# The text is kept in three parts so the middle one can be swapped for one caller, the
# builder (Workflow Navigation Landing 50, 47's R4). `deferral_text` joins them;
# `RECORD_AND_DEFER` is its text for a recorded row and no builder.
#
# The first and the last part rest on the `gate_dispatched` row, so each has a second text
# for a gate whose row is not in the journal: the drain never finds that gate, and only the
# final reply hands it to the orchestrator. `deferral_text` picks the pair.
_DEFER_HEAD = (
    "**This gate is now OWED, and you are not being asked to fan out here.** "
    "The three-critic dispatch happens at the orchestrator's next turn "
    "boundary -- `skills/ivy/SKILL.md` section *Phase 1.4 -- Owed gates* -- "
    "which is the only surface where a fan-out has ever been observed.\n"
)
_TURN_OWES = (
    "What this turn owes: finish the action in progress and END THE TURN, so "
    "the boundary is reached. "
)
_DEFER_TAIL = (
    "Do not "
    "spawn critics from here, and do not record a verdict for a fan-out that "
    "did not run.\n"
    "The obligation is durable -- it is the `gate_dispatched` entry in the "
    "workflow journal, and it stays owed until a `gate_verdict` for this gate "
    "on this same file, plan or run is written. If you ARE the orchestrator and "
    "have already dispatched this gate on it this turn, skip it: the drain is "
    "idempotent by that pairing.\n"
)
_UNRECORDED_HEAD = (
    "**This gate is now OWED, but the workflow journal holds no "
    "`gate_dispatched` entry for it, and you are not being asked to fan out "
    "here.** The three-critic dispatch still belongs to the orchestrator's next "
    "turn boundary, but the orchestrator finds an owed gate by that entry -- "
    "`skills/ivy/SKILL.md` section *Phase 1.4 -- Owed gates* -- so no later "
    "turn finds this one by itself.\n"
)
_UNRECORDED_TAIL = (
    "Do not "
    "spawn critics from here, and do not record a verdict for a fan-out that "
    "did not run.\n"
    "Your final reply is what keeps the obligation: say in it that the "
    "`gate_dispatched` entry was not written, and name the gate and what it "
    "audits, so that the user knows and the orchestrator can dispatch it. If "
    "you ARE the orchestrator, fan this gate out at your next turn boundary, "
    "unless you have already dispatched it on this same file, plan or run this "
    "turn.\n"
)


def deferral_text(recorded: bool | None, owes: str = _TURN_OWES) -> str:
    """What a gate directive says of the fan-out it does not ask for.

    Args:
        recorded: What ``append_journal_event`` returned for the ``gate_dispatched`` row, or
            False when there was no home to append it in.
        owes: What the turn owes.

    Returns:
        The deferral text: the obligation is in the journal, or it is not and the final
        reply must carry it.
    """
    if recorded:
        return _DEFER_HEAD + owes + _DEFER_TAIL
    return _UNRECORDED_HEAD + owes + _UNRECORDED_TAIL


RECORD_AND_DEFER = deferral_text(True)

# The builder's gate-stopped exit (Workflow Navigation Landing 50: 47's R1, R2, R6 and R7,
# and the user's plan-time rulings P-a to P-c). A G2 or G3 made owed by a builder's write
# ends its dispatch inside Phase 3, since the builder holds no `Agent` and only the loop
# fans a gate out. On round four a builder told only "END THE TURN" made no clear at all
# (47's F6), and another released its ticket and cleared at the loop's "0" (F2), so the
# user's state row read the build backwards. The builder is told the whole exit, with the
# values filled, in place of `_TURN_OWES`; scaffold-ops § Phase 3 states the same steps.
_BUILDER = "ivy-builder-agent"
_EFFORT_PLACEHOLDER = "<the effort id in build-state.yaml>"


def _is_builder_caller(hook_input: object, workflow: object) -> bool:
    """Whether the call that wrote the file is a builder subagent's, under ``build``.

    Args:
        hook_input: The PostToolUse payload: a subagent's carries an ``agent_id``, and its
            ``agent_type`` names the agent, read as 42's and 46's hooks read it.
        workflow: The workflow of the flag this session owns.

    Returns:
        True only for ``ivy-builder-agent`` while the flag reads ``build``: the clause
        writes ``set`` build ``"3"``, and G2/G3 also fire under refine and review (R4).
    """
    if workflow != "build" or not isinstance(hook_input, dict):
        return False
    if not hook_input.get("agent_id"):
        return False
    return resolve_agent(hook_input).short == _BUILDER


def _builder_exit(gate: str, file_path: str, protocol: str, effort: object) -> str:
    """The gate-stopped exit, step by step, with this call's values filled.

    Args:
        gate: ``"g2"`` or ``"g3"``.
        file_path: The file the builder wrote, which the gate now owes.
        protocol: The protocol the dispatch builds.
        effort: The build effort's id from ``build-state.yaml``, or None.

    Returns:
        The text that stands in ``_TURN_OWES``'s place for a builder caller.
    """
    name = os.path.basename(file_path)
    effort_id = effort if isinstance(effort, str) and effort.strip() else _EFFORT_PLACEHOLDER
    label = gate.upper()
    set_call = (
        f'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="{protocol}")'
    )
    clear_call = f'ivy_workflow_state(action="clear", protocol="{protocol}", outcome="completed")'
    line = f"[ivy-build] Phase 3 INCOMPLETE ({label} owed on {name})."
    if gate == "g2":
        owed = f"G2 must vote on `{name}` before you write the next layer"
        steps = [
            f"Compile `{name}`. If it compiled, close its work ticket `done`, citing the "
            "compile; if not, release the ticket with a note saying what landed and what "
            "is left.",
            f'Read `ivy_workflow_state(action="standing", protocol="{protocol}", '
            f'effort_id="{effort_id}")`. If it lists no open work ticket of the effort, end '
            "as § Phase 4 says instead of the steps below.",
            f"`{set_call}`",
            f"`{clear_call}`",
            f"End on `{line}`, with `next_dispatch_hint` set to "
            f"`build: after G2 votes, resume Phase 3 of effort {effort_id}`.",
        ]
    else:
        owed = f"G3 must vote on `{name}` before `ivy_compile` runs on it"
        steps = [
            f"Do not compile `{name}`. Release its work ticket with a note saying what "
            "landed and that its compile waits on G3.",
            f"`{set_call}`",
            f"`{clear_call}`",
            f"End on `{line}`, with `next_dispatch_hint` set to "
            f"`build: after G3 votes, compile {name} and close its ticket`.",
        ]
    numbered = "".join(f"{n}. {step}\n" for n, step in enumerate(steps, 1))
    return (
        f"What this dispatch owes, as the builder: {owed}, and only the loop can fan it "
        "out, so end this dispatch here (`skills/scaffold-ops/SKILL.md` § Phase 3, "
        '"When an owed gate stops this dispatch"):\n'
        f"{numbered}"
        "Write no file outside this change. When the change spans files (a type or variant "
        "propagated through the layers), finish them first: each owes its own vote, and the "
        "`INCOMPLETE` line names them all, as in `(G2 owed on <file>, <file>; G3 owed on "
        "<file>)`. "
    )


def _deferral(
    ctx: dict,
    gate: str,
    protocol: str,
    scaffold_state: dict,
    workflow: object,
    recorded: bool | None,
) -> str:
    """:func:`deferral_text`, for a builder caller with its gate-stopped exit.

    Args:
        ctx: The runner's context, holding the hook payload and the written file.
        gate: ``"g2"`` or ``"g3"``.
        protocol: The protocol the directive names.
        scaffold_state: The protocol's ``build-state.yaml``, or ``{}``.
        workflow: The workflow of the flag this session owns.
        recorded: Whether the ``gate_dispatched`` row was written.

    Returns:
        The deferral text the directive carries.
    """
    if not _is_builder_caller(ctx.get("hook_input"), workflow):
        return deferral_text(recorded)
    exit_text = _builder_exit(gate, ctx["file_path"], protocol, scaffold_state.get("effort"))
    return deferral_text(recorded, exit_text)

# The gate verdict block, workflow-neutral (style-composition map, ticket 07).
# Until 2026-09-23 each directive said "render the verdict block per
# `styles/tool-renderers/ivy_verdict.md` in the <verify|scaffold>-overlay
# format" -- a file nothing delivered, naming an overlay that did not exist.
# The block's fields are data and live here; how a workflow lays them out is its
# overlay's Gate verdict section. One copy for all four directives, so the
# fields cannot drift between gates.
VERDICT_BLOCK = (
    "Report the verdict as a block naming the gate, the verdict (SOUND / UNSOUND / "
    "ABSTAIN), the vote (N SOUND / N UNSOUND / N ABSTAIN), the tier and the "
    "duration; on UNSOUND list each cited pattern as `#NN at file:line -- reason`; "
    "on ABSTAIN give the abstain_reason. Lay it out as the active workflow "
    "overlay's Gate verdict section says."
)


# ---------------------------------------------------------------- G2 (modeling)


def parse_g2(hook_input: dict) -> Optional[dict]:
    """Extract the file path under audit. Return None if missing."""
    tool_input = hook_input.get("tool_input", {}) or {}
    file_path = tool_input.get("file_path", "")
    if not file_path:
        return None
    return {"file_path": file_path}


def predicate_g2(ctx: dict) -> bool:
    """G2 fires only on layer files (no test specs) of the workflow's protocol."""
    if not _is_layer_file(ctx["file_path"]):
        return False
    directory = _directory_left(ctx)
    if directory is None:
        return True
    ctx["outside_protocol"] = (
        f"[G2 modeling gate] not owed on {os.path.basename(ctx['file_path'])}: "
        f"it lies outside this checkout's {directory}, so no gate audits it",
        _unaudited(ctx["file_path"], directory),
    )
    return False


def with_methodology(payload: dict, methodology: object) -> dict:
    """Add ``methodology`` to a ``gate_dispatched`` payload only when known.

    04's ruling 4 (journal map ticket 15): the key is closed to
    ``{nct, nact, nsct}`` and OMITTED when the writer has no value. Every
    writer read ``scaffold_state.get("methodology")`` and wrote whatever came
    back, so the 49 rows written since May all carry ``methodology: null``. A
    non-member value is still written, and warned about by the registry.

    Args:
        payload: The payload under construction; mutated and returned.
        methodology: The build state's value, or ``None``/empty.

    Returns:
        The same dict, with ``methodology`` set iff it was truthy.
    """
    if methodology:
        payload["methodology"] = methodology
    return payload


def with_preserved_output(payload: dict, result: dict | None) -> dict:
    """Add the judged run's ``preserved_output`` to a G4 or G5 ``gate_dispatched``.

    The gate's determination cites the tool output its critics judged, and
    this row is where the gate tally writer finds it. The engine returns the
    pointer, or the reason nothing was kept, beside every result; it is copied
    as given, and OMITTED when the result carries none, as ``methodology`` is.

    Args:
        payload: The payload under construction; mutated and returned.
        result: The reply header's values, or None when the reply opens
            with no header.

    Returns:
        The same dict, with ``preserved_output`` set iff the result carried one.
    """
    pointer = (result or {}).get("preserved_output")
    if pointer is not None:
        payload["preserved_output"] = pointer
    return payload


def dispatch_g2(ctx: dict) -> None:
    """Build payload + directive, append journal, emit hook output (T2 systemMessage)."""
    file_path = ctx["file_path"]
    protocol_dir = ctx.get("protocol_dir") or ""
    workflow_ctx = ctx.get("workflow_ctx")

    scaffold_state = (get_scaffold_state_safe(protocol_dir) or {}) if protocol_dir else {}
    protocol = (
        scaffold_state.get("protocol")
        or (os.path.basename(protocol_dir.rstrip("/")) if protocol_dir else "<unknown>")
    )
    methodology = scaffold_state.get("methodology")

    workflow, phase = _resolve_workflow_phase(workflow_ctx, protocol_dir)
    appended = False
    if protocol_dir:
        appended = append_journal_event(
            protocol_dir,
            event_type="gate_dispatched",
            payload=with_methodology(
                {
                    "gate": "g2",
                    "trigger": "run-gate.py --id g2",
                    "artifact": file_path,
                },
                methodology,
            ),
            workflow=workflow,
            phase=phase,
            session_id=payload_session_id(ctx.get("hook_input")),
        )

    methodology_line = (
        f"- Methodology: {methodology}"
        if methodology
        else "- Methodology: unknown (NACT/NSCT overlays not applied)"
    )
    nsct_note = ""
    if methodology == "nsct":
        nsct_note = "\n  - NSCT active: include catalog range #260-289 in the slice."

    directive = (
        f"[G2 modeling gate] An .ivy layer file has been written while the `{workflow}` workflow is active. "
        "G2 is OWED before the next layer.\n\n"
        f"Artifact under audit: `{file_path}` (protocol: {protocol}).\n"
        f"{methodology_line}{nsct_note}\n\n"
        f"{_deferral(ctx, 'g2', protocol, scaffold_state, workflow, appended)}"
        "\nWhen the orchestrator fans out at that boundary:\n"
        "1. Read the G2 verbatim critic template at `skills/ivy/references/critic_prompts/g2_modeling.md`. Pass that template path as `gate_rubric` and the audited file as `artifact` in each critic's `<dispatch-context>` — both are required fields on g-fidelity-critic. The rubric carries its own catalog slice; the critics need nothing else.\n"
        "2. Apply the Adversarial Quality Gates discipline-layer rules: verbatim spawn prompts, dual context isolation, asymmetric 2-of-3 vote (3 critics: ≥2 UNSOUND halts; ≥2 SOUND with no UNSOUND dissent proceeds; any other distribution is ABSTAIN), calibrated abstention.\n"
        "3. Aggregate verdicts into VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN.\n"
        "4. On VERDICT_UNSOUND, write `[GAP: #NN <reason>]` markers at the cited file:line locations per `.claude/rules/gap-markers.md` (orchestrator only — never let a critic edit the file).\n"
        "5. Append a `gate_verdict` event to the workflow journal via `ivy_workflow_state(action=\"append_journal\", event_type=\"gate_verdict\", state={...})`.\n"
        f"6. {VERDICT_BLOCK}\n\n"
        "Do not proceed to the next layer until each `[GAP:]` is either fixed or deferred by the user. "
        "Only the user defers: ask whether to defer it; on the answer write "
        "`ivy_workflow_state(action=\"record\", act=\"defer\", protocol=\"<home>\", state={\"ticket_id\": \"<the GAP ticket's id>\", \"by\": \"user\", \"record_id\": \"<the id of the question record holding the answer>\"})`, "
        "then replace the marker with `# DEFERRED t-<that id>`.\n"
        "On VERDICT_ABSTAIN: ABSTAIN is insufficient evidence, NOT a soft pass and NOT a WARN. "
        f"No second round of critics: {HELD_ACTION}."
    )

    suffix = (
        f"; gate_dispatched appended to journal at {journal_path(protocol_dir)}"
        if appended
        else "; gate_dispatched append REJECTED (see warning)" if protocol_dir else ""
    )
    emit_hook_output(
        "PostToolUse",
        system_message=f"[G2 modeling gate] dispatched on {os.path.basename(file_path)}{suffix}",
        additional_context=directive,
    )


# ---------------------------------------------------------------- G3 (test-spec)


def parse_g3(hook_input: dict) -> Optional[dict]:
    """Extract the test-spec file path under audit. Return None if missing."""
    tool_input = hook_input.get("tool_input", {}) or {}
    file_path = tool_input.get("file_path", "")
    if not file_path:
        return None
    return {"file_path": file_path}


def predicate_g3(ctx: dict) -> bool:
    """G3 fires only on test-spec files of the workflow's protocol."""
    if not _is_test_spec(ctx["file_path"]):
        return False
    directory = _directory_left(ctx)
    if directory is None:
        return True
    ctx["outside_protocol"] = (
        f"[G3 test-spec gate] not owed on {os.path.basename(ctx['file_path'])}: "
        f"it lies outside this checkout's {directory}, so no gate audits it",
        _unaudited(ctx["file_path"], directory),
    )
    return False


def dispatch_g3(ctx: dict) -> None:
    """Build payload + directive, append journal, emit hook output (T2 systemMessage)."""
    file_path = ctx["file_path"]
    protocol_dir = ctx.get("protocol_dir") or ""
    workflow_ctx = ctx.get("workflow_ctx")

    scaffold_state = (get_scaffold_state_safe(protocol_dir) or {}) if protocol_dir else {}
    protocol = (
        scaffold_state.get("protocol")
        or (os.path.basename(protocol_dir.rstrip("/")) if protocol_dir else "<unknown>")
    )
    methodology = scaffold_state.get("methodology")

    workflow, phase = _resolve_workflow_phase(workflow_ctx, protocol_dir)
    appended = False
    if protocol_dir:
        appended = append_journal_event(
            protocol_dir,
            event_type="gate_dispatched",
            payload=with_methodology(
                {
                    "gate": "g3",
                    "trigger": "run-gate.py --id g3",
                    "artifact": file_path,
                },
                methodology,
            ),
            workflow=workflow,
            phase=phase,
            session_id=payload_session_id(ctx.get("hook_input")),
        )

    methodology_line = f"- Methodology: {methodology}" if methodology else "- Methodology: unknown"
    nsct_note = ""
    if methodology == "nsct":
        nsct_note = "\n  - NSCT active: NSCT-specific test-spec patterns are limited; apply base catalog slice only."

    directive = (
        f"[G3 test-spec gate] A `*_test_*.ivy` file has been written while the `{workflow}` workflow is active. "
        "G3 is OWED before `ivy_compile` / `ivy_verify`.\n\n"
        f"Artifact under audit: `{file_path}` (protocol: {protocol}).\n"
        f"{methodology_line}{nsct_note}\n\n"
        f"{_deferral(ctx, 'g3', protocol, scaffold_state, workflow, appended)}"
        "\nWhen the orchestrator fans out at that boundary:\n"
        "1. Read the G3 verbatim critic template at `skills/ivy/references/critic_prompts/g3_testspec.md`. Pass that template path as `gate_rubric` and the audited file as `artifact` in each critic's `<dispatch-context>` — both are required fields on g-fidelity-critic. The rubric carries its own catalog slice; the critics need nothing else.\n"
        "2. Before spawning critics, gather inputs the template expects: the test file contents, the RFC requirement manifest (typically `{protocol}_requirements.yaml`), and the output of `ivy_coverage(mode=\"stats\", protocol=<protocol>, relative_path=<file_path>, compact=False)`: this test's coverage against its protocol's manifest, with every uncovered id listed under its `### Uncovered (all N)` heading. If it returns `'RequirementGraph' object has no attribute 'get_test_scope'`, no full index is loaded: build every protocol's index with `ivy_index()` and call again. If the call fails the same way, call it with `protocol-testing/<protocol>/` as the path, and tell the critics the figure is protocol-wide.\n"
        "3. Apply the Adversarial Quality Gates discipline-layer rules: verbatim spawn prompts, dual context isolation, asymmetric 2-of-3 vote (3 critics: ≥2 UNSOUND halts; ≥2 SOUND with no UNSOUND dissent proceeds; any other distribution is ABSTAIN), calibrated abstention.\n"
        "4. Aggregate verdicts into VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN.\n"
        "5. On VERDICT_UNSOUND, write `[GAP: #NN <reason>]` markers at the cited file:line locations per `.claude/rules/gap-markers.md` (orchestrator only).\n"
        "6. Append a `gate_verdict` event to the workflow journal via `ivy_workflow_state(action=\"append_journal\", event_type=\"gate_verdict\", state={...})`.\n"
        f"7. {VERDICT_BLOCK}\n\n"
        "A test spec that looks clean but silently fails to cover a MUST requirement or over-constrains the generator is the exact failure mode G3 exists to catch — read the coverage result carefully.\n"
        "On VERDICT_ABSTAIN: ABSTAIN is insufficient evidence, NOT a soft pass and NOT a WARN. "
        f"No second round of critics: {HELD_ACTION}."
    )

    suffix = (
        f"; gate_dispatched appended to journal at {journal_path(protocol_dir)}"
        if appended
        else "; gate_dispatched append REJECTED (see warning)" if protocol_dir else ""
    )
    emit_hook_output(
        "PostToolUse",
        system_message=f"[G3 test-spec gate] dispatched on {os.path.basename(file_path)}{suffix}",
        additional_context=directive,
    )


# ---------------------------------------------------------------- G5 (trace-analysis)


def parse_g5(hook_input: dict) -> Optional[dict]:
    """Extract the run's artifacts from an ivy_iut_test result's reply header.

    The header states the run's ``output_dir``, ``verdict``, ``test_name``,
    ``iut_name`` and ``protocol``, its preserved-output pointer, and the path
    of the run's ``experiment_summary.json``, never the summary itself: it is
    nested, and it is on disk in the output directory. The header opens the
    reply and the server's ``max_result_chars`` cut applies to the body alone,
    so a long run's artifacts are never lost to the cut. The run paths the
    pre-B3 handler read (``ivy_trace_path``, ``logs_path``, ``pcap_path``,
    ``run_id``) are not among the result's fields and cannot be recovered.

    Args:
        hook_input: Parsed PostToolUse stdin.

    Returns:
        A ctx carrying ``artifacts`` (``experiment_summary`` is the summary
        file's path, or ``""``) and the header's values as ``result``; or None
        when the reply opens with no header.
    """
    header = parse_rendered_result(
        unwrap_tool_response(hook_input.get("tool_response"))
    ).header
    if not header:
        return None
    artifacts = {
        "output_dir": header.get("output_dir", ""),
        "protocol": header.get("protocol", ""),
        "test_name": header.get("test_name", ""),
        "iut_name": header.get("iut_name", ""),
        "verdict": header.get("verdict", ""),
        "experiment_summary": header.get("experiment_summary", ""),
    }
    return {"artifacts": artifacts, "result": header}


def predicate_g5(ctx: dict) -> bool:
    """G5 fires when output_dir is present in artifacts.

    parse_g5 only checks structural shape (is tool_result parseable?);
    predicate_g5 owns the gate condition (output_dir non-empty).
    """
    return bool(ctx.get("artifacts", {}).get("output_dir"))


def dispatch_g5(ctx: dict) -> None:
    """Build payload + directive, append journal, emit hook output (T2 systemMessage)."""
    artifacts = ctx["artifacts"]
    protocol_dir = ctx.get("protocol_dir") or ""
    workflow_ctx = ctx.get("workflow_ctx")  # always None for G5 (no workflow_required)

    scaffold_state = (get_scaffold_state_safe(protocol_dir) or {}) if protocol_dir else {}
    methodology = scaffold_state.get("methodology")

    appended = False
    if protocol_dir:
        workflow, phase = _resolve_workflow_phase(workflow_ctx, protocol_dir)
        dispatched = with_preserved_output(
            {
                "gate": "g5",
                "trigger": "run-gate.py --id g5",
                # Primary artifact is the run output directory -- the only
                # run path the rendered result carries -- or None when it
                # named none: never `protocol_dir`, which is F4's shape
                # (journal map ticket 15). The rest of the bundle stays in
                # `artifacts` per contract §3's optional-field column.
                "artifact": artifacts.get("output_dir") or None,
                "artifacts": {
                    k: v for k, v in artifacts.items() if k != "experiment_summary"
                },
            },
            ctx.get("result"),
        )
        appended = append_journal_event(
            protocol_dir,
            event_type="gate_dispatched",
            payload=with_methodology(dispatched, methodology),
            workflow=workflow,
            phase=phase,
            session_id=payload_session_id(ctx.get("hook_input")),
        )

    output_dir = artifacts.get("output_dir", "<unknown>")
    protocol = artifacts.get("protocol", "<unknown>")
    test = artifacts.get("test_name", "<unknown>")
    iut = artifacts.get("iut_name", "<unknown>")
    verdict = artifacts.get("verdict", "<unknown>")
    # Reached only after the journal append above, so a non-dict here would
    # crash between a recorded gate_dispatched and the directive that acts on it.
    summary = artifacts.get("experiment_summary")
    test_passed = (
        summary.get("test_passed", "<unknown>")
        if isinstance(summary, dict)
        else "<unknown>"
    )

    methodology_line = f"- Methodology: {methodology}" if methodology else "- Methodology: unknown"
    nsct_note = ""
    if methodology == "nsct":
        nsct_note = "\n  - NSCT active: include catalog range #560-589 (replay/syscall) in the slice."

    directive = (
        f"[G5 trace-analysis gate] An `ivy_iut_test` run has completed ({protocol}/{test} against {iut}, verdict={verdict}, test_passed={test_passed}). "
        "G5 is OWED before this run's verdict is treated as ground truth.\n\n"
        "Artifact paths:\n"
        f"- `output_dir`: {output_dir}\n"
        f"{methodology_line}{nsct_note}\n\n"
        f"{deferral_text(appended)}"
        "\nWhen the orchestrator fans out at that boundary:\n"
        "1. Read the G5 verbatim critic template at `skills/ivy/references/critic_prompts/g5_trace.md`. Pass that template path as `gate_rubric` and the audited file as `artifact` in each critic's `<dispatch-context>` — both are required fields on g-fidelity-critic. The rubric carries its own catalog slice; the critics need nothing else.\n"
        "2. Apply the Adversarial Quality Gates discipline-layer rules: verbatim spawn prompts, dual context isolation, asymmetric 2-of-3 vote (3 critics: ≥2 UNSOUND halts; ≥2 SOUND with no UNSOUND dissent proceeds; any other distribution is ABSTAIN), calibrated abstention.\n"
        "3. CRITICAL constraint: critics must read the run output directory in the mandatory order (analysis_results.json → compile log if compilation suspect → ivy_tester.log → IUT log → pcaps via tshark). They must NOT invoke `ivy_iut_test` themselves — spawning a new run is forbidden.\n"
        "4. Aggregate verdicts into VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN.\n"
        "5. On VERDICT_UNSOUND, write `[GAP: #NN <reason>]` markers at the cited spec file:line locations (not at artifact paths — the spec is the mutable target) per `.claude/rules/gap-markers.md`.\n"
        "6. Append a `gate_verdict` event to the workflow journal via `ivy_workflow_state(action=\"append_journal\", event_type=\"gate_verdict\", state={...})`.\n"
        f"7. {VERDICT_BLOCK}\n\n"
        "The hardest G5 call is distinguishing a real IUT bug from a model bug misattributed to the IUT. When in doubt about attribution, critics return ABSTAIN rather than bless an incorrect story.\n"
        "On VERDICT_ABSTAIN — the verdict this gate most often produces, since it is the one the line above asks for: "
        "ABSTAIN is insufficient evidence, NOT a soft pass and NOT a WARN, and it never licenses reporting the run as clean. "
        f"No second round of critics: {HELD_ACTION}. Say which trace dimension could not be attributed; a fix "
        "re-reads the full artifact set (analysis_results.json, ivy_tester.log, the IUT log, and the pcap via tshark)."
    )

    suffix = (
        f"; gate_dispatched appended to journal at {journal_path(protocol_dir)}"
        if appended
        else "; gate_dispatched append REJECTED (see warning)" if protocol_dir else ""
    )
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[G5 trace-analysis gate] dispatched on {test} against {iut}{suffix}"
        ),
        additional_context=directive,
    )


# ---------------------------------------------------------------- G0b (plan-fidelity)


def parse_g0b(hook_input: dict) -> Optional[dict]:
    """Extract the observed action + tool_result_excerpt for the G0b critic prompt."""
    tool_name = hook_input.get("tool_name", "")
    tool_input = hook_input.get("tool_input", {}) or {}
    tool_response = hook_input.get("tool_response", {}) or {}

    # The ACTION: file_path for Edit/Write/NotebookEdit; command for Bash. It is
    # what G0b judges the plan against, not the artifact -- 04 ruled the
    # artifact is the plan file (dispatch_g0b reads it off `plan_approved`)
    # and the action rides beside it as `observed_action`, capped by the
    # registry (journal map ticket 15). Storing the command here is how five
    # archived rows came to hold whole heredocs in a path field.
    observed_action = tool_input.get("file_path") or tool_input.get("command", "")
    if not observed_action:
        return None

    # Hash tool_input for a stable digest the critic can correlate against the
    # plan. dispatch_g0b prints it in the directive: the ABSTAIN routing asks for
    # a re-dispatch "plus the tool_input_digest", which nothing emitted until
    # hook-review ticket 30 (site 12).
    digest_body = f"{tool_name}|{observed_action}|{tool_input}"
    tool_input_digest = hashlib.sha256(digest_body.encode("utf-8")).hexdigest()[:16]

    # tool_response shape varies per tool; render a short string excerpt.
    if isinstance(tool_response, dict):
        excerpt_src = tool_response.get("output") or tool_response.get("summary") or str(tool_response)
    else:
        excerpt_src = str(tool_response)
    tool_result_excerpt = excerpt_src[:200] if excerpt_src else ""

    return {
        "tool_name": tool_name,
        "observed_action": observed_action,
        "tool_input_digest": tool_input_digest,
        "tool_result_excerpt": tool_result_excerpt,
    }


def _now_iso() -> str:
    """Indirection for testability — patched in unit tests."""
    return datetime.now(timezone.utc).isoformat()


_G0B_STALE_HOURS = 2

# How far back G0b's predicate looks for its `plan_approved`. Matched to
# `rotate_journal`'s own 200-entry cap, i.e. "everything the journal still
# holds", because anything less is a silent correctness limit rather than a
# performance one: `get_journal_entries` parses the whole file and then slices,
# so a wider window costs nothing, while a narrower one means a plan approved
# before 20 subsequent events simply stops being visible and G0b declines to
# fire with no way to tell that from "no plan was approved". Twenty events is
# easily one busy phase of a single workflow.
_G0B_JOURNAL_WINDOW = 200


def predicate_g0b(ctx: dict) -> bool:
    """Return True iff G0b should fire for this action.

    Rule (per F-C1 / F-C3 from the design):
        - Find most recent plan_approved with a payload at ts=T0. None? -> False.
        - Find most recent gate_dispatched{gate=g0b} at ts=T_d (or None).
        - Find most recent gate_verdict{gate=g0b} that supersedes none at ts=T_v (or None).
        - If T_v exists and T_v > T0 -> False (cycle closed).
        - Elif T_d exists and T_d > T0:
            - If T_v >= T_d                   -> False (cycle closed).
            - Elif (now - T_d) <= 2h          -> False (cycle in flight).
            - Else                            -> True  (orphan; re-fire).
        - Else                                -> True  (no dispatch yet for this plan_approved).

    No explicit plan-mode check (F-C2): plan_approved is only emitted on plan-mode exit,
    so plan-mode naturally returns False above.

    Timestamps are compared as INSTANTS, not strings (hook-review ticket 30,
    site 15): the journal has two writers in two repos, and string order is time
    order only while every writer spells the offset the same way. One that
    cannot be read is named in ``skip_reason`` -- it used to reach
    ``datetime.fromisoformat`` and crash the hook, or, on the plan row, surface
    as "appended by another session", which it was not.
    """
    protocol_dir = ctx.get("protocol_dir")
    if not protocol_dir:
        return False
    journal = get_journal_entries(protocol_dir, last_n=_G0B_JOURNAL_WINDOW)

    # Most recent of each type, by position. Journal is newest-last.
    newest: dict[str, object] = {}
    for entry in journal:
        etype = entry.get("type")
        payload = entry["payload"]
        if (etype == "plan_approved" and payload) or (
            etype in ("gate_dispatched", "gate_verdict")
            and payload.get("gate") == "g0b"
            # A verdict closed again answers the plan its first row answered.
            and not payload.get("supersedes")
        ):
            newest[etype] = entry.get("ts")

    if "plan_approved" not in newest:
        return False
    instants: dict[str, datetime | None] = {}
    for etype, raw in newest.items():
        instants[etype] = _parse_ts(raw)
        if instants[etype] is None:
            ctx["skip_reason"] = (
                f"g0b skipped: the newest {etype} row has an unreadable ts ({raw!r}), "
                "so the plan and its gate rows cannot be ordered"
            )
            return False
    t0 = newest["plan_approved"]
    at0 = instants["plan_approved"]
    at_d = instants.get("gate_dispatched")
    at_v = instants.get("gate_verdict")

    # OWNERSHIP (03-A). The journal is SHARED between concurrent sessions, and
    # until 2026-09-11 this predicate had no ownership test at all: it took
    # whatever `plan_approved` was newest and rendered a plan-fidelity verdict
    # against it. That fired twice against `ts=2026-09-09T12:59:07` -- session
    # `f657f451`'s entry -- in sessions that had approved no plan.
    #
    # It cannot be settled from the entry: journal entries carry no session_id
    # (measured; the string appears nowhere in a live journal) and the writer
    # is an MCP tool in another submodule. `mcp/plan-approved-watermark.py`
    # records, from this side, when THIS session appended one.
    #
    # Fail-closed: no watermark means this session approved no plan, so nothing
    # is owed and the gate stays silent.
    #
    # The two causes are reported separately on purpose. "No watermark" is
    # ambiguous -- this session approved no plan, OR the PreToolUse hook did
    # not run -- and the second would make G0b silent for every session with
    # nothing saying so. One shared message would hide that failure inside an
    # ordinary one, which is how `predicate returned False` hid the ordering
    # bug this gate was fixed for.
    hook_input = ctx.get("hook_input")
    if not has_plan_approved_watermark(hook_input):
        ctx["skip_reason"] = (
            "g0b skipped: no plan_approved watermark for this session -- it "
            "approved no plan, or mcp/plan-approved-watermark.py did not run"
        )
        return False

    if not plan_approved_is_ours(t0, hook_input):
        ctx["skip_reason"] = (
            "g0b skipped: the newest plan_approved with a payload (ts=%s) is not "
            "the one this session appended last; it is another session's, or an "
            "older one of this session" % t0
        )
        return False

    if at_v is not None and at_v > at0:
        return False  # cycle closed

    if at_d is not None and at_d > at0:
        if at_v is not None and at_v >= at_d:
            return False  # cycle closed
        # Orphan check: compare (now - t_d) to staleness window.
        now = datetime.fromisoformat(_now_iso())
        if now - at_d <= timedelta(hours=_G0B_STALE_HOURS):
            return False  # cycle in flight
        return True  # orphan dispatch

    return True  # no dispatch yet for this plan_approved


def dispatch_g0b(ctx: dict) -> None:
    """Append gate_dispatched, emit T2 systemMessage + additionalContext directing critic dispatch."""
    protocol_dir = ctx.get("protocol_dir") or ""
    workflow_ctx = ctx.get("workflow_ctx")
    observed_action = ctx["observed_action"]
    tool_name = ctx["tool_name"]
    tool_result_excerpt = ctx.get("tool_result_excerpt", "")
    digest = ctx.get("tool_input_digest") or "unavailable"

    # Read T0 -- and the plan file, which is the artifact G0b judges against --
    # from the most recent plan_approved with a payload in the journal (predicate
    # already validated that one exists and is unpaired).
    journal = get_journal_entries(protocol_dir, last_n=_G0B_JOURNAL_WINDOW) if protocol_dir else []
    t0 = None
    plan_file = None
    for entry in journal:
        if entry.get("type") == "plan_approved" and entry["payload"]:
            t0 = entry.get("ts")
            plan_file = entry["payload"].get("plan_file") or None
    # t0 should always be set here because predicate_g0b returned True.

    appended = False
    if protocol_dir:
        workflow, phase = _resolve_workflow_phase(workflow_ctx, protocol_dir)
        appended = append_journal_event(
            protocol_dir,
            event_type="gate_dispatched",
            payload={
                "gate": "g0b",
                "trigger": "run-gate.py --id g0b",
                # The plan is what fidelity is judged against (04, ruling 3);
                # None when the plan_approved carried no plan_file. The action
                # is free text beside it, capped by the registry at 500.
                "artifact": plan_file,
                "tool_name": tool_name,
                "plan_approved_ts": t0,
                "observed_action": observed_action,
            },
            workflow=workflow,
            phase=phase,
            session_id=payload_session_id(ctx.get("hook_input")),
        )

    plan_source = "the `gate_dispatched` row's `artifact`" if appended else "the plan reference above"
    directive = (
        "[G0b plan-fidelity gate] First action after plan_approved completed. "
        "G0b is OWED on this action.\n\n"
        f"{deferral_text(appended)}\n"
        f"Action observed: {tool_name} on `{observed_action}` "
        f"(tool_input_digest sha256:{digest}; tool_result excerpt: {tool_result_excerpt}).\n"
        f"Plan reference: plan_approved at ts={t0}, plan_file={plan_file}.\n\n"
        "When the orchestrator fans out at that boundary, each critic loads "
        "g-fidelity-critic.md and applies the per-task plan-conformance rubric. "
        "Populate `<dispatch-context>` with gate_rubric=skills/ivy/references/critic_prompts/g0b_plan_fidelity.md, "
        f"artifact=the plan file ({plan_source}), plus the G0b-only fields "
        "observed_action (the file the action touched, or the Bash command) and plan_approved_ts. "
        "Aggregate via 2-of-3 asymmetric vote. "
        "On VERDICT_UNSOUND: halt the next actions and surface the drift to the user with direct code and plan "
        "quotes, citing the violated plan-task. Offer exactly these three options and no others: "
        "(a) revert -- `git restore <file>` to undo the action, then resume from plan-mode; "
        "(b) override -- an accept: journal it as the hold's answer, "
        '`gate_verdict{gate: "g0b", verdict: "sound", vote: "user"}` (the gate id in lower case, as the hold '
        "reads it), and continue without the gate, appending nothing else; "
        "(c) return to plan-mode -- keep the action's filesystem effect but author a fresh plan incorporating the drift.\n"
        "On VERDICT_ABSTAIN: ABSTAIN is insufficient evidence, NOT a soft pass and NOT a WARN. "
        f"No second round of critics: {HELD_ACTION}. Put the three options above to the user for the action "
        f"with tool_input_digest sha256:{digest}, the drift described as \"abstain\": override is an accept, "
        "revert or a fresh plan is a fix.\n"
        "This routing is inlined rather than cited: it used to point at `.claude/rules/gate-verdicts.md`, whose "
        "`paths:` glob fires on a Read of a SKILL.md and therefore never at gate-dispatch time."
    )

    suffix = (
        f"; gate_dispatched appended to journal at {journal_path(protocol_dir)}"
        if appended
        else "; gate_dispatched append REJECTED (see warning)" if protocol_dir else ""
    )
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[G0b plan-fidelity gate] dispatched on {tool_name}: "
            f"{observed_action[:60]}{suffix}"
        ),
        additional_context=directive,
    )
