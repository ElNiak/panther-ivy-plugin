---
name: scaffold-ops
description: "Operating procedure preloaded into the ivy-builder-agent at spawn. Use when the ivy orchestrator dispatches the builder agent for protocol model construction (NCT/NACT/NSCT) — corresponds to scaffold mode (NCT phases 2-7). Not user-invocable directly."
user-invocable: false
version: "1.1.0"
---

# Scaffold Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-builder-agent`. Carries a protocol model from RFC to a structurally sound, verified Ivy specification layer by layer. Dispatches `ivy-refiner-agent` for compile-error diagnosis, `ivy-reviewer-agent` and `ivy-reviewer-agent` for the Phase 5 quality and coverage audits, MPE Explore agents at Phase 1 for architectural-approach exploration, and `g-fidelity-critic` ×3 inline for the G2 modeling gate. The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Phases

### Entry modes

Scaffold has two entry modes. Read the dispatch prompt before starting Phase 0.

- **No rewrite request in the prompt** — normal authoring entry. Proceed to Phase 0 and run the phases in order, or start at the phase the prompt names.
- **The prompt carries a rewrite request** — targeted fix entry. The refiner diagnosed a fix and cannot apply it, because the refiner agent is read-only on specification files. Do NOT run Phases 1-3; there is no new layer to blueprint. Instead:
  1. Read the request, which names the file, the line, and the concrete change. If it does not, do not guess: end the run as in step 3, with `next_dispatch_hint` saying that refine must restate the fix as a file, a line and a change.
  2. Invoke `Skill(skill="panther-ivy-plugin:ivy-syntax")`, apply the Edit, and run `ivy_diagnostics(mode="structural")` on the edited file.
  3. Clear the active-workflow flag, end on the terminal-state line, and set `next_dispatch_hint` to `refine: re-verify <file>`. The loop dispatches the refiner again in the same turn.

  If the requested change is structural rather than a patch (a layer is wrong or missing), decline the targeted fix: end the run and name `build` in `next_dispatch_hint`, with the layer and the reason, so the normal authoring entry takes it.

### Phase 0 — Plan-mode option framings

`AskUserQuestion` options:

- "draft a plan for the new layer we need"
- "draft a plan to restructure the blueprint"
- "clarify the modeling scope before writing"
- "learn the 14-layer template first"

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="<protocol>")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="build", phase="0", protocol="<protocol>")
```

If a workflow is already active, **leave it alone** — the orchestrator set it before dispatching and
a second opening write would move its phase back to `"0"`. A phase value is the number of the last
phase finished, written as a string; `"0"` means none is finished yet.

**This is an ESTABLISHING write, and it is not the same call as the phase updates below.** Every
other `action="set"` in this skill moves an *existing* workflow to a new phase. Until 2026-09-11 the
establishing write existed only in the orchestrator (`skills/ivy/SKILL.md`), so a specialist
dispatched **directly** — which the corpus shows happening — ran with no active-workflow file at
all. **G2, G3 and G4 then skipped silently**, because each requires that file and its only
production writer is this tool; they emit a filterable `[ivy-noop]` and exit 0, so a run with three
gates missing looked exactly like a clean one. This step is what makes those gates reachable without
adding any new enforcement surface.

### Phase 1 — Scope

#### Step 1: Detect methodology context

Look for NCT/NACT/NSCT keywords in the user's request. If none found, ask: "Which testing methodology? NCT (compliance), NACT (security), or NSCT (simulation)."

Load `Skill(skill="panther-ivy-plugin:methodology")` for methodology details.

**Tool selection.** Load `Skill(skill="panther-ivy-plugin:ivy-toolkit")` and consult its parameter matrix and mode map before each ivy-tools call. The toolkit skill owns the canonical tool taxonomy; do not rely on memory for tool flags.

#### Step 2: Identify target

Determine from the user's request or by asking:

- Protocol name (e.g., QUIC, BGP, CoAP)
- RFC number(s) to model
- Specific aspect or feature to target (e.g., "stream flow control", "connection migration")

#### Gate checkpoint

Confirm understanding before proceeding: "I'll build a [methodology] model for [protocol] targeting [RFC]. Correct?" Wait for explicit confirmation.

#### Multi-Perspective Exploration — Architectural Approach

Three-agent MPE (Conservative Architect / Pragmatic Engineer / Adversarial Auditor) on "What architectural approach for this protocol?". The user's choice shapes the Phase 2 blueprint. Full template with per-agent framings: `references/mpe-architectural-approach.md`. Dispatch shape: the multi-Agent single-message dispatch pattern (`Skill(skill="panther-ivy-plugin:ivy")` then `references/parallel-dispatch.md`).

#### Step 3: Update state

Update phase to `"1"` via `ivy_workflow_state(action="set", workflow="build", phase="1", protocol="<protocol>")`.

### Phase 2 — Blueprint

#### Step 1: Load patterns

Load `Skill(skill="panther-ivy-plugin:specification-patterns")` for the 14-layer template.

#### Step 2: Scan existing specs

```
Glob(pattern="*.ivy", path="protocol-testing/{protocol}/")
ivy_workflow_state(action="get_build", protocol="<protocol>")
```

The build state's `effort` names the **build effort**, the effort this build's work tickets are
filed in; its file is `protocol-testing/{protocol}/.panther-ivy/efforts/<effort id>.yaml`. Opening an
effort is the user's act, and the orchestrator asks it before it dispatches a build, because this
agent cannot put a question to the user. If `effort` is absent, or names an effort with a
`closed_at`, write nothing: clear the active-workflow flag with
`ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned", detail="no open build effort")`,
end on the terminal-state line, and set `next_dispatch_hint` to `build: open a build effort first`.

#### Step 3: Propose layer structure (methodology-conditional)

Branch on the methodology detected in Phase 1, per `references/blueprint-methodology-choices.md`:

- **NCT** → 14-layer template from `specification-patterns` (7-layer minimum viable set).
- **NACT** → NCT 7-layer prefix + multi-select `AskUserQuestion` for APT lifecycle, cross-cutting white_noise, attack entities.
- **NSCT** → NCT 7-layer verbatim; the Shadow-NS experiment-config sidecar is emitted at Phase 6, not Phase 2.

Each chosen layer is one planned file. Once the blueprint is approved, Step 4 opens a work ticket for
each in the build effort, and Phase 3 writes them.

#### Situation Briefing — Blueprint Approval

Apply the **Situation Briefing** pattern (a structured pre-action context dump) as the gate checkpoint (do not proceed without explicit approval):

- **What happened:** Summarize the blueprint — how many layers proposed, which are new vs. reusable, estimated build order.
- **What it means:** Compare with the MPE recommendations from Phase 1 — which agent's approach was followed and why.
- **Options** (via `AskUserQuestion`): "Approve this blueprint and start writing" / "Adjust layer selection" / "Switch to a different architectural approach".

#### Step 4: Open the work tickets and write build state

Open one **work ticket** per planned file in the build effort, in build order. The ticket's text
names the file by its path relative to `protocol-testing/`, and the file's stem is its key. Its
blockers are the tickets of the planned files it includes, so build order is blockers:

```
ivy_workflow_state(action="record", act="open_ticket", protocol="<protocol>", state='{"kind": "work", "text": "Write <protocol>/<protocol>_stack/<file>.ivy", "effort": "<effort id>", "blockers": [{"home": "<protocol>", "id": "<ticket id of a file it includes>"}]}')
```

The first file has no blockers: pass `"blockers": []`. Each call returns the new ticket's id; keep
them, since later files name them as blockers. Record why these layers, in this order, as a note on
the effort:

```
ivy_workflow_state(action="record", act="amend_effort", protocol="<protocol>", state='{"effort_id": "<effort id>", "note": "<why these layers, in this order>"}')
```

Then write `build-state.yaml`:

```
ivy_workflow_state(action="set_build", protocol="<protocol>", state='{"workflow": "build", "protocol": "<protocol>", "methodology": "<nct|nact|nsct>", "started": "<ISO datetime>", "effort": "<effort id>"}')
```

`set_build` writes the file from the state you pass, except four hand-kept blocks: leave `layers`,
`decisions`, `tracks` and `open_items` out, and the engine keeps any written before exactly as
written (it refuses a change to one, or one the file never had). So read `get_build` first and carry
every other key it returns through unchanged, alongside the ones above. A new build writes these
keys and no others:

```yaml
workflow: build
protocol: {protocol}
methodology: {nct|nact|nsct}
started: {ISO datetime}
effort: {effort id}
```

It writes no `layers` and no `decisions`: the build's plan and progress are the effort's tickets, and
its reasons are the effort's notes.

#### Step 5: Update state (the orchestrator fires G1)

Update phase to `"2"`, the blueprint phase being finished, via `ivy_workflow_state(action="set", workflow="build", phase="2", protocol="<protocol>")`.

<HARD-GATE>
G1 is owed once that `set` is accepted, and **this skill does not dispatch it.** The orchestrator
does, at its next turn boundary — `skills/ivy/SKILL.md` section "Phase 1.4 — Owed gates". The `set`
above is what records it: the hook `record/g1-blueprint-done.py` writes G1's `gate_dispatched` when
the engine accepts that call, so do not append one here.

Do not restore an inline dispatch here. This skill preloads into `ivy-builder-agent`, whose `tools:`
list holds **no `Agent`**: the instruction that stood here told this agent to spawn three sibling
`Explore` agents using a tool it does not hold, so G1 could not run at all. That is a capability
fact, not a matter of emphasis, and no authority text changes it.

End the turn after the phase write, so the boundary is reached. Phase 3 stays blocked until G1
returns SOUND or the user accepts it: a vote that is not SOUND holds the gate, and the orchestrator
asks the user accept or fix. On a fix, resolve the cited `[GAP: #NN]` findings in the blueprint (amend the build
effort's work tickets with `act="amend_ticket"`, or open the missing ones with `act="open_ticket"`)
or the scope notes, and let the gate re-fire. **ABSTAIN is insufficient evidence, never a soft pass, and it does not license
deferring GAPs and proceeding**: only the user defers. The text here used to offer exactly that, which
contradicted the Phase 3 gate immediately below it.
</HARD-GATE>

### Phase 3 — Write

<HARD-GATE>
Do NOT proceed if G1 verdict is not SOUND. NO_LAYER_WITHOUT_SCAFFOLD binds:
ivy_diagnostics(mode="structural") MUST return no ERROR-severity findings on the
predecessor layer before Write/Edit on layer N. On UNSOUND, fix every [GAP: #NN] finding
first, or ask the user to defer it (only the user defers); on ABSTAIN, gather evidence or escalate to Opus tier
— do not enter Phase 3 on either.
</HARD-GATE>

Load `references/layer-scaffolding.md` for the full per-layer scaffolding procedure, the attempt-counter cap, and the menu for responding to a post-edit workspace-scope warning. Summary of the loop:

1. Load `Skill(skill="panther-ivy-plugin:ivy-syntax")`.
2. Write ONE layer at a time in build order, the next file being the build effort's open ticket whose blockers are all closed. Claim its ticket before the first write for it, `ivy_workflow_state(action="record", act="claim", protocol="<protocol>", state='{"ticket_id": "<ticket id>"}')`; a claim of a blocked or claimed ticket is refused. Run `ivy_compile(relative_path="protocol-testing/<protocol>/<protocol>_stack/<file>.ivy", protocol="<protocol>")` after each: with `protocol` the reply header's `**Preserved**` line names the compile output kept whole, which the ticket's close cites.
3. On compile error: dispatch `ivy-refiner-agent`, fix inline, recompile. For the attempt-counter recovery protocol, see `references/layer-scaffolding.md` Step 2.
4. On compile success: close the file's ticket done, citing the compile, as `references/layer-scaffolding.md` Step 2 shows.
5. Reflection Gate every 3 layers.
6. Handle type propagation via `Skill(skill="panther-ivy-plugin:propagation-patterns")` if needed.
7. **Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: per-layer authoring lessons (recurring fix patterns, scaffolding tweaks, type-propagation gotchas). Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

#### G2 / G3 gate dispatch (inline, per-file)

After each `Write`/`Edit` on a `.ivy` file, the builder agent dispatches the appropriate gate inline:

<HARD-GATE>
G2 modeling gate (non-test `.ivy` files): dispatch `g-fidelity-critic` ×3 in parallel
(single message, three `Agent` calls) for asymmetric vote. Use `reflection-patterns`
Pattern B verbatim G2 prompts (`skills/ivy/references/critic_prompts/g2_modeling.md`).
G3 test-spec gate (`*_test_*.ivy`): same dispatch shape with G3 verbatim prompts
(`skills/ivy/references/critic_prompts/g3_testspec.md`).
The `posttooluse/gates/run-gate.py --id g2` PostToolUse hook is a backstop; the builder is responsible
for inline dispatch and must not defer to the hook for primary G2 invocation.
On `VERDICT_UNSOUND`, write `[GAP: #NN <reason>]` markers inline at cited locations
and resolve every open marker (per `.claude/rules/gap-markers.md`) before starting
the next layer.
</HARD-GATE>

Critic-slice mapping, ABSTAIN handling, and the full G2/G3 catalog are in `references/phase-5-quality-gate.md`.

### Phase 4 — Verify

Verification is refine's work, and the builder holds no verification tool. End this run so the loop can dispatch the refiner:

1. Clear the active-workflow flag: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")` — the clear itself records `workflow_ended {completed}`; omitting `outcome` records `unspecified` with a warning.
2. End on the terminal-state line, `[ivy-build] Phase 4 PASS.`
3. Set `next_dispatch_hint` to `refine: verify the layers just written`.

The loop dispatches the refiner in the same turn. When verification is done it dispatches build again and names Phase 5 in the prompt. Build's Phase 5 reads the most recent `gate_verdict` (G4, G5) and `progress` journal entries to learn the outcome — the journal is the data bus between workflow frames.

### Phase 5 — Quality Gate

Dispatch `ivy-reviewer-agent` and `ivy-reviewer-agent` in parallel via two `Agent` calls in one message. Aggregate findings by ERROR/WARNING/INFO severity per `output-styles/ivy-guided.md` § "Citation and formatting". On ERROR findings, ask user fix-now-or-accept (gate checkpoint); loop to Phase 3 for structural fixes, Phase 4 for verification, or fix coverage gaps inline. Update phase to `"5"` via `ivy_workflow_state(action="set", workflow="build", phase="5", protocol="<protocol>")`.

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: architecture decisions solidified during quality review and `ivy-reviewer-agent` findings worth remembering. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

Full procedure including dispatch payloads, gate-checkpoint phrasing, and the Situation Briefing template: `references/phase-5-quality-gate.md`.

### Phase 6 — Wrap-up

<HARD-GATE>
Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read
`references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY →
THEN-claim sequence.
</HARD-GATE>

#### Step 1: Summarize

Present a summary of what was built:

- Layers completed: the build effort's work tickets closed done, with their file paths, and any closed `abandoned` or still open
- Verification status (pass/fail per test)
- Coverage statistics (MUST/SHOULD/MAY covered)
- Key design reasons, from the build effort's notes

#### Step 1b: NSCT sidecar emission (methodology-conditional)

If `build-state.yaml.methodology == "nsct"`, load `Skill(skill="panther-ivy-plugin:methodology")` and follow its `references/nsct-experiment-template.md` — substitute placeholders from `build-state.yaml`, `mkdir -p experiment-config/protocols/{protocol}/`, and write `experiment_config_{protocol}_shadow.yaml`. Append `progress{detail: "NSCT experiment-config scaffolded at <path>"}`. The sidecar is a scaffold, not runnable; users hand-edit topology, services, and IUT plugin names before running it. Skip entirely for `nct` or `nact`.

#### Step 2: Clear state

Per the Terminal-state HARD-GATE in `.claude/rules/journaling-contract.md` §5: clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, then emit the user-visible terminal-state line in the §8 format `[ivy-build] {phase} {verdict}.` — for example `[ivy-build] Phase 6 PASS.` If the user asked for another workflow next (a review after the quality gate, say), name it in `next_dispatch_hint`; otherwise set it to `null`. END TURN; do not Skill() into another ops-skill or Agent() dispatch directly.

## Process Flow

```dot
digraph build_ops {
  start [shape=doublecircle];
  scope [shape=box, label="Phase 1\nScope + MPE"];
  blueprint [shape=box, label="Phase 2\nBlueprint"];
  g1 [shape=diamond, label="G1 SOUND?"];
  write [shape=box, label="Phase 3\nWrite layer N"];
  g2g3 [shape=diamond, label="G2/G3 SOUND?"];
  scaffold [shape=diamond, label="Structural\npass on N?"];
  more [shape=diamond, label="More\nlayers?"];
  verify [shape=box, label="Phase 4\nReturn for verification"];
  quality [shape=box, label="Phase 5\nQuality gate"];
  wrap [shape=box, label="Phase 6\nWrap-up"];
  done [shape=doublecircle];
  start -> scope -> blueprint -> g1;
  g1 -> write [label="SOUND"];
  g1 -> blueprint [label="UNSOUND/ABSTAIN"];
  write -> g2g3;
  g2g3 -> scaffold [label="SOUND"];
  g2g3 -> write [label="UNSOUND fix [GAP]"];
  scaffold -> more [label="yes"];
  scaffold -> write [label="no — fix"];
  more -> write [label="yes"];
  more -> verify [label="no"];
  verify -> quality [label="the loop dispatches build again"];
  quality -> wrap;
  wrap -> done;
}
```

## Red Flags

| Thought | Reality |
|---|---|
| "Layer compiles cleanly, structural check is overkill" | `NO_LAYER_WITHOUT_SCAFFOLD` binds `ivy_diagnostics(mode="structural")` on the predecessor layer before any Write/Edit on layer N. Compile success is necessary but not sufficient. |
| "I can guess which layers from the 14-template" | The methodology branch (NCT / NACT / NSCT) selects layer order. Load `Skill(skill="panther-ivy-plugin:specification-patterns")` and `Skill(skill="panther-ivy-plugin:methodology")` rather than guessing. |
| "I'll fix the [GAP] marker later, layer N+1 first" | Resolve every open `[GAP: #NN]` marker across the current Phase 3 lifecycle BEFORE starting the next layer. Each marker is fixed in place, or the user defers its finding and the marker becomes `# DEFERRED t-<ticket id>`. |
| "The RFC quote feels right from memory" | Always Read the RFC source via the `ivy-refiner-agent` agent or the `methodology` skill. Never paraphrase or quote normative text from memory. |
| "G2 will fire from the post-write hook, I'll just keep writing" | The builder dispatches G2/G3 inline after each Write/Edit on `.ivy`. The `posttooluse/gates/run-gate.py --id g2` hook is a backstop, not the primary trigger. Inline dispatch produces the asymmetric-vote verdict the workflow consumes. |
| "Verify failed once — bypass and ship" | Build returns at Phase 4 and the loop dispatches the refiner; after a failed verification the loop dispatches build again at Phase 5. Read the journal `gate_verdict`/`progress` entries before continuing. |

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.
- **Progress**: After completing a meaningful sub-step, call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These entries enable warm session resume and decision traceability across sessions.

## Multi-Session State

The build effort's work tickets are what carries a build across sessions:

- **Opened at:** Phase 2 Step 4, one per planned file, with build order as blockers.
- **Updated during:** Phase 3. A file's ticket is claimed before its first write and closed done, citing its compile, once it compiles; an abandoned file's ticket is closed `abandoned`.
- **Read on resume:** `build-state.yaml`'s `effort` names the effort. Its tickets are the files of `protocol-testing/{protocol}/.panther-ivy/tickets/` whose `effort` is that id (Grep them for it). The next file is the open ticket whose blockers are all closed and which no session claims; a ticket another session still claims is that session's to release.

A session that leaves a file unfinished releases its ticket with a note saying what landed and what is left, `ivy_workflow_state(action="record", act="release", protocol="<protocol>", state='{"ticket_id": "<ticket id>", "note": "<what landed, what is left>"}')`, so the next session claims it afresh. The phase field in `active-workflow` indicates which phase to resume from.

## Background Compilation

When `ivy_compile` would block for minutes, run it in a background subagent via `Agent(run_in_background: true, ...)` while productive work continues in the main conversation. On completion, integrate: SUCCESS → close the file's ticket done, citing the compile, and proceed; FAILURE → dispatch `ivy-refiner-agent` synchronously. The staleness rule applies: re-run if the source `.ivy` was edited since the background run started. Full when-to-use, spawn prompt template, and during-the-wait guidance: `references/background-compilation.md`.

## Terminal state

<HARD-GATE>
The terminal state of build is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `refine: verify the layers just written` (Phase 4).
- `refine: re-verify <file>` (the targeted fix entry, after the edit).
- the workflow the user asked for next, or `null` (Phase 6 completion).

Do NOT invoke any other workflow's ops skill (`refine-ops`, `experiment-ops`, `review-ops`,
`triage-ops`) directly from scaffold. The loop owns dispatch and reads the hint;
direct skill invocation breaks the workflow state machine.
</HARD-GATE>

## Failure recovery (sub-agent dispatches)

Build dispatches `ivy-refiner-agent` (Phase 3 compile-error diagnosis), `ivy-reviewer-agent` + `ivy-reviewer-agent` (Phase 5 quality gate, in parallel), `g-fidelity-critic` ×3 (Phase 3 G2/G3 inline dispatch), and MPE Explore agents (Phase 1 architectural approach). Apply the canonical failure-recovery contract from `.claude/rules/agent-dispatch.md` for every dispatch:

- Agent-dispatch telemetry is written by `hooks/scripts/record/agent-dispatch.py` on SubagentStart/Stop. Do not append it manually.
- Use the per-tier timeout (Sonnet: 90 s; Opus: 180 s; `ivy-reviewer-agent` is Opus tier with no auto-retry on `context_exhaustion`).
- On `timeout`/`context_exhaustion`/`partial`/`malformed`: classify, append `agent_dispatch_failure`, auto-retry once. On second failure or `tool_not_found`/`explicit_error`: present `AskUserQuestion(retry-manually | skip | abandon)`.

For MCP tools (`ivy_compile`, `ivy_diagnostics`, `ivy_workspace`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to triage.

## Integration

- **Called by:** orchestrator on build dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "build a model", "scaffold a protocol".
- **Single-shot alternative:** call `ivy_compile` directly for a one-off layer compile without workflow state. (There is no `nct-compile` command; `commands/` holds only `nct-health`, `nct-iut-test`, `set-workspace` and `clear-workspace`.)
- **Calls:** `ivy-refiner-agent` agent (compile error diagnosis), `ivy-reviewer-agent` + `ivy-reviewer-agent` (Phase 5 quality gate), `g-fidelity-critic` (G2/G3 inline gates), MPE Explore agents (Phase 1).
- **Proposes next:** `refine` (post-build verification, and re-verification after a targeted fix).
- **Knowledge skills loaded:** `methodology` (Phase 1), `specification-patterns` (Phase 2 — owns the 14-layer template), `ivy-syntax` (Phase 3), `propagation-patterns` (Phase 3 on type change), `ivy-toolkit` (tool selection).
- **Inline patterns:** Multi-Perspective Exploration (Phase 1 architectural approach, Phase 2 G1 gate), Situation Briefing (Phase 2 blueprint approval, Phase 5 Quality Gate), Reflection Gate (Phase 3 every 3 layers). A candidate learning is recorded at the Knowledge Gates in Phase 3 and Phase 5. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) at Phase 6.
- **MCP tools used:** `ivy_compile`, `ivy_diagnostics`, `ivy_workspace`, `ivy_workflow_state`, `ivy_analysis`.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/build-state.yaml` (which names the build effort), and the build effort's records in `.panther-ivy/efforts/` and `.panther-ivy/tickets/`, written only through `ivy_workflow_state(action="record", …)`.
- **Failure-recovery contract:** `.claude/rules/agent-dispatch.md` for sub-agent dispatches; `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_LAYER_WITHOUT_SCAFFOLD`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Hook backstop:** `posttooluse/gates/run-gate.py --id g2` (G2) and `posttooluse/gates/run-gate.py --id g3` (G3) PostToolUse hooks fire as backstop; primary dispatch is inline in Phase 3.

## References

- `references/mpe-architectural-approach.md` — Phase 1 Multi-Perspective Exploration template (Conservative Architect / Pragmatic Engineer / Adversarial Auditor).
- `references/blueprint-methodology-choices.md` — Phase 2 per-methodology layer selection (NCT 14-layer mapping, NACT multi-select, NSCT Shadow-NS sidecar deferral).
- `references/layer-scaffolding.md` — Phase 3 per-layer writing procedure, attempt-counter cap, post-edit workspace-scope warning response menu.
- `references/phase-5-quality-gate.md` — Phase 5 dispatch payloads, severity classification, and the G2/G3 critic-slice mapping.
- `references/background-compilation.md` — When and how to run `ivy_compile` in a background subagent during Phase 3.

<!-- Restored inline 2026-09-09: this table lived in .claude/rules/*-anti-patterns.md,
     whose `paths:` glob was documented as auto-loading on skill entry. Measured: `paths:`
     globs fire on Read, never on Skill() invocation, so it never loaded. The skill body is
     the delivery mechanism that is proven to work. -->

## Red Flags` table in
`skills/scaffold-ops/SKILL.md`. Promoted to an auto-loaded rule so the skill
body stays focused on phase mechanics; the anti-pattern catalog auto-loads
on every scaffold-ops skill entry.
</purpose>

## Red Flags — Build

| Thought | Reality |
|---|---|
| "Layer compiles cleanly, structural check is overkill" | `NO_LAYER_WITHOUT_SCAFFOLD` binds `ivy_diagnostics(mode="structural")` on the predecessor layer before any Write/Edit on layer N. Compile success is necessary but not sufficient. |
| "I can guess which layers from the 14-template" | The methodology branch (NCT / NACT / NSCT) selects layer order. Load `Skill(skill="panther-ivy-plugin:specification-patterns")` and `Skill(skill="panther-ivy-plugin:methodology")` rather than guessing. |
| "I'll fix the [GAP] marker later, layer N+1 first" | Resolve every open `[GAP: #NN]` marker across the current Phase 3 lifecycle BEFORE starting the next layer. Each marker is fixed in place, or the user defers its finding and the marker becomes `# DEFERRED t-<ticket id>`. |
| "The RFC quote feels right from memory" | Always Read the RFC source via the `ivy-refiner-agent` agent or the `methodology` skill. Never paraphrase or quote normative text from memory. |
| "G2 will fire from the post-write hook, I'll just keep writing" | The builder dispatches G2/G3 inline after each Write/Edit on `.ivy`. The `posttooluse/gates/run-gate.py --id g2` hook is a backstop, not the primary trigger. Inline dispatch produces the asymmetric-vote verdict the workflow consumes. |
| "Verify failed once — bypass and ship" | Build returns at Phase 4 and the loop dispatches the refiner; after a failed verification the loop dispatches build again at Phase 5. Read the journal `gate_verdict`/`progress` entries before continuing. |
| "RFC requirements feel covered" | Run `ivy_extract_requirements` and compare against RFC-tag annotations. Do not assert coverage without measurement. Scaffold Phase 2 owns the RFC scope; coverage assertions later in review must trace back to a measured manifest. |
