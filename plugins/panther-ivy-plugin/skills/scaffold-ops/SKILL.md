---
name: scaffold-ops
description: "Operating procedure preloaded into the ivy-builder-agent at spawn. Use when the ivy orchestrator dispatches the builder agent for protocol model construction (NCT/NACT/NSCT) — corresponds to scaffold mode (NCT phases 2-7). Not user-invocable directly."
user-invocable: false
version: "1.1.0"
---

# Scaffold Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-builder-agent`. Carries a protocol model from RFC to a structurally sound, verified Ivy specification layer by layer. It dispatches no agent: work another specialist must do ends the run, named in `next_dispatch_hint`, and the loop makes the dispatch. The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Phases

### Entry modes

Scaffold has two entry modes. Read the dispatch prompt before starting Phase 0.

- **No rewrite request in the prompt** — normal authoring entry. Proceed to Phase 0 and run the phases in order, or start at the phase the prompt names (Phase 3 once G1 has voted on the effort's blueprint, Phase 5 after verification). A dispatch that follows an answered `ask the user:` resumes instead at the step after the question it answered, which the prompt names: when that question was its phase's last step, the next step is the phase's own `set` (Phase 1 Step 3's `"1"`, say). The answer finishes the step you stopped at, so the run picks up where it stopped rather than at the top of the phase.
- **The prompt carries a rewrite request** — targeted fix entry. The refiner diagnosed a fix and cannot apply it, because the refiner agent is read-only on specification files. Do NOT run Phases 1-3; there is no new layer to blueprint. Instead:
  1. Read the request, which names the file, the line, and the concrete change. If it does not, do not guess: end the run as in step 3, with the hint `refine: restate the fix as a file, a line and a change`.
  2. Invoke `Skill(skill="panther-ivy-plugin:ivy-syntax")`, apply the Edit, and run `ivy_diagnostics(mode="structural")` on the edited file.
  3. Clear the active-workflow flag, end on the terminal-state line, set `gate_status` to `"OWED"` when the edit made G2 or G3 owed, and set `next_dispatch_hint` to `refine: re-verify <file>`. The loop dispatches the refiner again in the same turn.

  If the requested change is structural rather than a patch (a layer is wrong or missing), decline the targeted fix: end the run with the hint `build: <layer> needs a structural fix`, and the reason in the reply, so the normal authoring entry takes it.

### Phase 0 — Plan-mode option framings

The loop offers these when it authors a plan. You ask none of them:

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

If it is refused with ERROR `invalid_argument` because `<protocol>` names no directory under
`protocol-testing/`, the protocol is new: make its folder first, then read again.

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

Read the methodology (NCT, NACT or NSCT) from the dispatch prompt or the build effort's goal. If neither names one, end the run (§ Terminal state) with the hint `ask the user: which methodology, NCT, NACT or NSCT?`.

Load `Skill(skill="panther-ivy-plugin:methodology")` for methodology details.

**Tool selection.** Load `Skill(skill="panther-ivy-plugin:ivy-toolkit")` and consult its parameter matrix and mode map before each ivy-tools call. The toolkit skill owns the canonical tool taxonomy; do not rely on memory for tool flags.

#### Step 2: Identify target

Determine from the dispatch prompt and the build effort's goal, which the loop settled with the user before it dispatched you:

- Protocol name (e.g., QUIC, BGP, CoAP)
- RFC number(s) to model
- Specific aspect or feature to target (e.g., "stream flow control", "connection migration")

#### Offer an exploration, only when the architecture is open

When neither the prompt nor the effort's goal settles which architecture the model takes, and the answer changes the blueprint, end the run with the hint `ask the user: explore the architecture of <protocol> with three agents?`. The loop dispatches you again, with the findings in `prior_findings` when the user said yes. Otherwise choose it yourself and record the choice (§ Journal Requirements).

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
agent cannot put a question to the user. If `effort` is absent, or names an effort whose
`closed_at` is neither absent nor null, write nothing: clear the active-workflow flag with
`ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned", detail="no open build effort")`,
end on the terminal-state line, and set `next_dispatch_hint` to `build: open a build effort first`.

#### Step 3: Propose layer structure (methodology-conditional)

Branch on the methodology detected in Phase 1, per `references/blueprint-methodology-choices.md`:

- **NCT** → 14-layer template from `specification-patterns` (7-layer minimum viable set).
- **NACT** → NCT 7-layer prefix + the additions the prompt or the effort's goal names (APT lifecycle, cross-cutting white_noise, attack entities). When neither names any, end the run with the hint `ask the user: which NACT additions, the APT lifecycle, white noise, attack entities?`.
- **NSCT** → NCT 7-layer verbatim; the Shadow-NS experiment-config sidecar is emitted at Phase 6, not Phase 2.

Each chosen layer is one planned file. Step 4 opens a work ticket for each in the build effort, G1
votes on those tickets at Step 5's stop, and Phase 3 writes them.

When the dispatch carries `rfc_section`, the planned layers' work starts from its requirements that
are not covered, each going to the layer its `layer` names (Phase 3 tags the lines written for
them). Its statements that link to no requirement are reported back in the reply's `claim`, never
added to a requirements manifest by the builder: manifest work is review's. A field that only says
why it was not read means plan from the RFC as before.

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

#### Step 5: Update state and stop for G1

The first blueprint of a build effort ends this dispatch here, so G1 votes on the effort's work
tickets before any layer is written. These steps end it, as § Phase 4's end every dispatch that
wrote a layer:

1. Record that Phase 2 is finished: `ivy_workflow_state(action="set", workflow="build", phase="2", protocol="<protocol>")`. The hook `record/phase-gates.py` writes G1's `gate_dispatched` when the engine accepts this call, so append no g1 row yourself.
2. Clear the active-workflow flag: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`.
3. End on the terminal-state line, `[ivy-build] Phase 2 PASS (G1 owed).`
4. Name the blueprint in the reply's `claim`: the build effort's id and the number of work tickets Step 4 opened. The loop lists the tickets themselves when it relays G1's vote, so a long blueprint never has to fit the claim's 60 words. Set `gate_status` to `"OWED"`, name G1 in the claim, and set `next_dispatch_hint` to `build: Phase 3 of effort <effort id>, once G1 has voted`.

<HARD-GATE>
**Every first blueprint of an effort stops here.** The user's determinations feed the blueprint;
they do not exempt a first blueprint from this stop. G1 checks what they do not settle (MUST
coverage, the blocker graph, the methodology's fit, the blockers earlier sessions recorded), and
the user's say on the blueprint is their determinations plus G1's vote, which the loop relays with
the blueprint. A design choice you cannot settle yourself still stops earlier, with
`ask the user:` (§ Journal Requirements).

**G1 votes once per effort.** A later dispatch that opens work tickets in the same effort (a gap
pass, a repair, a vote's GAP tickets) owes no G1 and does not stop here: each file it changes is
voted by G2 or G3. The hook `pretooluse/builder-claim-g1.py` refuses a work-ticket claim in an
effort G1 has not voted on, and its reason names the `set` above and the end of the dispatch.

G1 is owed once that `set` is accepted, and **this skill does not dispatch it.** The orchestrator
does, at its next turn boundary — `skills/ivy/SKILL.md` section "Phase 1.4 — Owed gates".

Do not restore an inline dispatch here. This skill preloads into `ivy-builder-agent`, whose `tools:`
list holds **no `Agent`**: the instruction that stood here told this agent to spawn three sibling
`Explore` agents using a tool it does not hold, so G1 could not run at all. That is a capability
fact, not a matter of emphasis, and no authority text changes it.

Phase 3 stays blocked until G1 returns SOUND or the user accepts it, and the loop then dispatches
you again for Phase 3: a vote that is not SOUND holds the gate, and the orchestrator
asks the user accept or fix. On a fix, resolve the cited `[GAP: #NN]` findings in the blueprint (amend the build
effort's work tickets with `act="amend_ticket"`, or open the missing ones with `act="open_ticket"`)
or the scope notes, and let the gate re-fire. **ABSTAIN is insufficient evidence, never a soft pass, and it does not license
deferring GAPs and proceeding**: only the user defers.
</HARD-GATE>

### Phase 3 — Write

<HARD-GATE>
NO_LAYER_WITHOUT_SCAFFOLD binds: ivy_diagnostics(mode="structural") MUST return no ERROR-severity
findings on the predecessor layer before Write/Edit on layer N.
</HARD-GATE>

Load `references/layer-scaffolding.md` for the full per-layer scaffolding procedure, the attempt-counter cap, and what to do on a post-edit workspace-scope warning. Summary of the loop:

1. Load `Skill(skill="panther-ivy-plugin:ivy-syntax")`.
2. Write ONE layer at a time in build order, the next file being the build effort's open ticket whose blockers are all closed. A line written for a requirement the dispatch's `rfc_section` lists carries that requirement's RFC tag, in the RFC annotation convention of the `ivy-syntax` skill loaded in step 1. Claim its ticket before the first write for it, `ivy_workflow_state(action="record", act="claim", protocol="<protocol>", state='{"ticket_id": "<ticket id>"}')`; a claim of a blocked or claimed ticket is refused. Run `ivy_compile(relative_path="protocol-testing/<protocol>/<protocol>_stack/<file>.ivy", protocol="<protocol>")` after each: with `protocol` the reply header's `**Preserved**` line names the compile output kept whole, which the ticket's close cites.
3. On compile error: fix the file at the reported line and recompile. For an error you cannot settle and for the attempt cap, see `references/layer-scaffolding.md` Step 2.
4. On compile success: close the file's ticket done, citing the compile, as `references/layer-scaffolding.md` Step 2 shows.
5. When the change adds, removes or rewrites an axiom, run `ivy_assumptions(relative_path="<file>", mode="list")` and name in `claim` what it now lists. Whether each one may be trusted is the verification gate's to judge.
6. Reflection Gate every 3 layers.
7. Handle type propagation via `Skill(skill="panther-ivy-plugin:propagation-patterns")` if needed.
8. **Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: per-layer authoring lessons (recurring fix patterns, scaffolding tweaks, type-propagation gotchas). Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

#### When an owed gate stops this dispatch

**One change ends one dispatch.** Each change to a layer or a test file owes one G2 or G3 for each file it writes, which a hook records, and you end this run after the change: G2 is owed before the next layer, G3 before `ivy_compile`, and only the loop fans a gate out. A type or variant change that spans files is one change: never stop inside a propagation, and write no file outside its change. The gate's directive gives you these steps with the protocol, the file and the effort filled in. Make every one of them: a dispatch that stops with no clear leaves the flag at the phase the loop set, and the state row the user reads then shows the build stepping backwards.

1. Settle the file's work ticket. After a G2, compile the layer, then close its ticket `done`, citing the compile, or, when it did not compile, release the ticket with a note saying what landed and what is left. After a G3, do not compile the test: release its ticket with a note saying what landed and that its compile waits on G3.
2. After a G2 close, read `ivy_workflow_state(action="standing", protocol="<protocol>", effort_id="<the effort id in build-state.yaml>")`. When its still-to-do section lists no work ticket of the effort, end as § Phase 4 says instead of the steps below.
3. Record that the gate stopped you in Phase 3: `ivy_workflow_state(action="set", workflow="build", phase="3", protocol="<protocol>")`.
4. Clear the active-workflow flag: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`.
5. End on `[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).`, naming every file the change wrote, each after its gate, as in `(G2 owed on <file>, <file>; G3 owed on <file>)`, set `gate_status` to `"OWED"`, name the gate and its files in `claim`, and set `next_dispatch_hint` to the step after the gate: `build: after G<n> votes, resume Phase 3 of effort <effort id>` after a G2, `build: after G<n> votes, compile <file> and close its ticket` after a G3.

The hook `pretooluse/builder-clear-phase.py` refuses a completed clear below `"3"` by a dispatch that claimed a work ticket and wrote a file a G2 or G3 gate now owes, and its reason names step 3. A dispatch that claimed a ticket and then stopped to ask the user, having written nothing, records only the phases it finished (§ Phase 4's last paragraph), and the hook passes it.

### Phase 4 — Hand off to verify

Verification is refine's work, and the builder holds no verification tool. End this run so the loop can dispatch the refiner. These steps end every builder dispatch that edited a layer, a gap pass and a repair after a held gate included, once no work ticket of the build effort is open: `ivy_workflow_state(action="standing", protocol="<protocol>", effort_id="<the effort id in build-state.yaml>")` lists none of the effort's work tickets as still to do, a ticket closed `abandoned` or `out_of_scope` counting as settled. While one is open, the owed gate your write raised ends the dispatch instead, through § Phase 3's "When an owed gate stops this dispatch". Each dispatch that ends here finished Phase 3, and the state row the user reads shows the phase the flag holds when it is cleared.

1. Record that Phase 3 is finished: `ivy_workflow_state(action="set", workflow="build", phase="3", protocol="<protocol>")`. The hook `pretooluse/builder-clear-phase.py` refuses a completed clear made below `"3"` by a dispatch that closed a work ticket done, or that claimed one and wrote a file a G2 or G3 gate now owes, and its reason names this call.
2. Clear the active-workflow flag: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")` — the clear itself records `workflow_ended {completed}`; omitting `outcome` records `unspecified` with a warning.
3. End on the terminal-state line, `[ivy-build] Phase 3 PASS.`, which names the phase this run finished.
4. Set `next_dispatch_hint` to `refine: verify the layers just written`, and `gate_status` to `"OWED"`, naming the G2 or G3 in `claim`, when a file this run wrote waits for its vote.

A dispatch that stopped before any edit, returning `ask the user: <the question>` (§ Journal Requirements), records only the phases it finished and ends as § Terminal state says. The targeted fix entry keeps its own steps (§ Entry modes).

The loop dispatches the refiner in the same turn. Once verification has passed it dispatches the reviewer, then build again for Phase 5, with the findings. Phase 5 reads the most recent `gate_verdict` (G4, G5) and `progress` journal entries to learn the outcome — the journal is the data bus between workflow frames.

### Phase 5 — Quality Gate

The loop dispatches you with the reviewer's findings in `prior_findings`. When the prompt names Phase 5 and brings no findings, end the run as § Terminal state says, with the hint `review: audit the quality and RFC coverage of <protocol>`. Otherwise run `ivy_patterns(protocol="<protocol>", mode="check")`, whose missing layers of the 14-layer template join the findings when the blueprint planned them, and sort the findings by ERROR/WARNING/INFO severity per `output-styles/ivy-guided.md` § "Citation and formatting". On ERROR findings, end the run with the hint `ask the user: fix the ERROR findings now, or accept them?`; the dispatch that brings the answer goes to Phase 3 for structural fixes, Phase 4 for verification, fixes coverage gaps inline, or goes on here when the user accepts. Update phase to `"5"` via `ivy_workflow_state(action="set", workflow="build", phase="5", protocol="<protocol>")`.

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: architecture decisions solidified during quality review and `ivy-reviewer-agent` findings worth remembering. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

Full procedure: `references/phase-5-quality-gate.md`.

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

If `build-state.yaml.methodology == "nsct"`, load `Skill(skill="panther-ivy-plugin:methodology")` and follow its `references/nsct-experiment-template.md` — substitute placeholders from `build-state.yaml`, `mkdir -p experiment-config/protocols/{protocol}/`, and write `experiment_config_{protocol}_shadow.yaml`. Append `progress{detail: "NSCT experiment-config scaffolded at <path>"}`. The sidecar is a scaffold, not runnable; users hand-edit network conditions, services, and IUT plugin names before running it. Skip entirely for `nct` or `nact`.

#### Step 2: Clear state

Per the Terminal-state HARD-GATE in `.claude/rules/journaling-contract.md` §5: record that Phase 6 is finished, `ivy_workflow_state(action="set", workflow="build", phase="6", protocol="<protocol>")`, then clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, then emit the user-visible terminal-state line in the §8 format `[ivy-build] {phase} {verdict}.` — for example `[ivy-build] Phase 6 PASS.` If the user asked for another workflow next (a review after the quality gate, say), name it in `next_dispatch_hint`; otherwise set it to `null`. END TURN; the loop dispatches whatever follows.

## Process Flow

```dot
digraph build_ops {
  start [shape=doublecircle];
  scope [shape=box, label="Phase 1\nScope"];
  blueprint [shape=box, label="Phase 2\nBlueprint"];
  stop [shape=box, label="Phase 2 stop\nset 2, clear, return"];
  g1 [shape=diamond, label="G1 SOUND?"];
  write [shape=box, label="Phase 3\nWrite layer N"];
  stopped [shape=box, label="Owed gate stops the dispatch\nsettle ticket, set 3, clear,\nPhase 3 INCOMPLETE"];
  g2g3 [shape=diamond, label="G2/G3 SOUND?"];
  scaffold [shape=diamond, label="Structural\npass on N?"];
  more [shape=diamond, label="More\nlayers?"];
  verify [shape=box, label="Phase 4\nReturn for verification"];
  quality [shape=box, label="Phase 5\nQuality gate"];
  wrap [shape=box, label="Phase 6\nWrap-up"];
  done [shape=doublecircle];
  start -> scope -> blueprint -> stop;
  stop -> g1 [label="the loop fans G1 out"];
  g1 -> write [label="SOUND: the loop dispatches build again"];
  g1 -> blueprint [label="UNSOUND/ABSTAIN"];
  write -> stopped [label="G2/G3 owed, a work ticket open"];
  write -> verify [label="G2 owed, no work ticket open"];
  stopped -> g2g3 [label="the loop fans the gate out"];
  g2g3 -> scaffold [label="SOUND: the loop dispatches build again"];
  g2g3 -> write [label="UNSOUND fix [GAP]"];
  scaffold -> more [label="yes"];
  scaffold -> write [label="no — fix"];
  more -> write [label="yes"];
  more -> verify [label="no"];
  verify -> quality [label="the loop dispatches review,\nthen build again"];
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
| "The RFC quote feels right from memory" | Quote it from `ivy_rfc(mode="section", number="<rfc number>", section="<X.Y>", analyze=true)`; `mode="get"` gives a whole RFC. Offline, both serve only an RFC already cached, and `search` errors. Never paraphrase or quote normative text from memory. |
| "Verify failed once — bypass and ship" | Build returns at Phase 4 and the loop dispatches the refiner. After a failed verification the user picks the fix, which reaches build as a rewrite request (§ Entry modes). Phase 5 comes only after a pass and the review that follows it. Read the journal `gate_verdict`/`progress` entries before continuing. |
| "The gate hook said END THE TURN, so I stop without a clear" | A builder an owed gate stops ends through § Phase 3's "When an owed gate stops this dispatch": settle the ticket, set `"3"`, clear, and end on `[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).` With no clear the flag keeps the loop's phase, and the user's state row reads it. |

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

## Terminal state

<HARD-GATE>
The terminal state of build is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `build: Phase 3 of effort <effort id>, once G1 has voted` (the Phase 2 stop for G1).
- `build: after G<n> votes, …` (an owed gate stopped Phase 3: `resume Phase 3 of effort <effort id>` after a G2, `compile <file> and close its ticket` after a G3).
- `refine: verify the layers just written` (Phase 4).
- `refine: re-verify <file>` (the targeted fix entry, after the edit), or `refine: restate the fix as a file, a line and a change` or `build: <layer> needs a structural fix` (the same entry, the request cannot be applied).
- `build: open a build effort first` (Phase 2, no open effort).
- `refine: diagnose the compile error in <file>` (Phase 3, an error you could not settle).
- `refine: verify the layers written so far` or `review: coverage of the layers written so far` (Phase 3, the Reflection Gate saw a pattern problem).
- `review: audit the quality and RFC coverage of <protocol>` (Phase 5, no findings in the prompt).
- `triage: <what the tool said>` (a tool failed twice, § Failure recovery).
- `ask the user: which methodology, NCT, NACT or NSCT?` or `ask the user: explore the architecture of <protocol> with three agents?` (Phase 1).
- `ask the user: which NACT additions, the APT lifecycle, white noise, attack entities?` (Phase 2).
- `ask the user: keep trying <layer>, abandon it, or have it diagnosed?` or `ask the user: <file> is outside the workspace: switch to <group>, clear it, or undo the write?` (Phase 3).
- `ask the user: fix the ERROR findings now, or accept them?` or `ask the user: defer <finding>?` (Phase 5).
- `ask the user: <the question>` (§ Journal Requirements).
- the workflow the user asked for next, or `null` (Phase 6 completion).

Do NOT invoke any other workflow's ops skill (`refine-ops`, `experiment-ops`, `review-ops`,
`triage-ops`) directly from scaffold. The loop owns dispatch and reads the hint;
direct skill invocation breaks the workflow state machine.
</HARD-GATE>

## Failure recovery

For MCP tools (`ivy_compile`, `ivy_diagnostics`, `ivy_workspace`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, end the run with the `triage:` hint of § Terminal state.

## Integration

- **Called by:** orchestrator on build dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "build a model", "scaffold a protocol".
- **Single-shot alternative:** call `ivy_compile` directly for a one-off layer compile without workflow state. (There is no `nct-compile` command.)
- **Proposes next:** `refine` (post-build verification, re-verification after a targeted fix, a compile error it could not settle), `review` (the audit Phase 5 reads), `triage` (a tool that failed twice).
- **Knowledge skills loaded:** `methodology` (Phase 1), `specification-patterns` (Phase 2 — owns the 14-layer template), `ivy-syntax` (Phase 3), `propagation-patterns` (Phase 3 on type change), `ivy-toolkit` (tool selection).
- **Inline patterns:** Reflection Gate (Phase 3 every 3 layers). No gate is inline: the builder stops for G1 at Phase 2 and for G2 and G3 in Phase 3, and the loop fans it out (`skills/ivy/SKILL.md`). A candidate learning is recorded at the Knowledge Gates in Phase 3 and Phase 5. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) at Phase 6.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/build-state.yaml` (which names the build effort), and the build effort's records in `.panther-ivy/efforts/` and `.panther-ivy/tickets/`, written only through `ivy_workflow_state(action="record", …)`.
- **Failure-recovery contract:** `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_LAYER_WITHOUT_SCAFFOLD`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).

## References

- `references/blueprint-methodology-choices.md` — Phase 2 per-methodology layer selection (NCT 14-layer mapping, NACT additions, NSCT Shadow-NS sidecar deferral).
- `references/layer-scaffolding.md` — Phase 3 per-layer writing procedure, attempt-counter cap, response to a post-edit workspace-scope warning.
- `references/phase-5-quality-gate.md` — Phase 5 severity classification, how the reviewer's findings are settled, and how a G2/G3 finding is settled.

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
| "The RFC quote feels right from memory" | Quote it from `ivy_rfc(mode="section", number="<rfc number>", section="<X.Y>", analyze=true)`; `mode="get"` gives a whole RFC. Offline, both serve only an RFC already cached, and `search` errors. Never paraphrase or quote normative text from memory. |
| "RFC requirements feel covered" | Run `ivy_extract_requirements` and compare against RFC-tag annotations. Do not assert coverage without measurement. Scaffold Phase 2 owns the RFC scope; coverage assertions later in review must trace back to a measured manifest. |
