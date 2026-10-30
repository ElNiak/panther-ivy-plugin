---
name: refine-ops
description: "Operating procedure preloaded into the ivy-refiner-agent at spawn. Use when the ivy orchestrator dispatches the refiner agent for Ivy spec verification (compile -> ivy_verify -> diagnose -> fix). Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Refine Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-refiner-agent`. Carries an Ivy test spec through the compile → verify cycle, dispatches the G4 verification gate inline to catch false `SOUND`, interprets counterexamples in-place via the preloaded `verification-failures` catalog, and runs the Phase 7 fix loop under an attempt-counter cap. The orchestrator dispatches this agent; this body teaches the agent how to operate. IUT execution against real implementations is OUT of scope here: it is experiment's work, which this skill proposes in its reply and the loop dispatches.

For the calibrated meanings of MPE, "iron law" and "knowledge gate" as used below, Read `references/glossary.md` once — these terms have fixed definitions and are not paraphrased here. Gate-verdict semantics (`SOUND` / `UNSOUND` / `ABSTAIN`) arrive **with each gate's dispatch directive**, inlined by the hook that fires it. `.claude/rules/gate-verdicts.md` is the maintainer reference and does **not** auto-load here: a `paths:` glob fires on a Read of a matching file, never on `Skill()`.

## Phases

### Phase 0 — Plan-mode option framings

`AskUserQuestion` options:

- "Draft a plan for the verify failure we hit"
- "Draft a plan to restructure the verification approach"
- "Clarify the verification scope before writing"
- "Learn the Ivy verification model first"

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="<protocol>")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="refine", phase="0", protocol="<protocol>")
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

### Phase 1 — Preflight

#### Step 1: Stack health check (inline preflight)

Run a read-only stack-health probe via `ivy_status()`. If it fails, dispatch `ivy-triage-agent` for repair before continuing.

```
ivy_status()
```

`active-workflow` stays on `refine` at its current phase throughout. If the probe is clean, proceed. On failure, dispatch the triage agent (`Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent", ...)`) for full repair; its reply is that call's result, so when it returns, continue at the current phase.

#### Step 2: Detect target protocol

Resolve the protocol in this order:

1. Check `IVY_WORKSPACE_ROOT` environment variable
2. Check the active workspace state via `ivy_workspace(action="get")`
3. Scan the current working directory for `protocol-testing/` subdirectories

If the protocol is still ambiguous, ask the user: "Which protocol are you working with?"

#### Step 3: Update state

Update the active-workflow phase to `"1"` via `ivy_workflow_state(action="set", workflow="refine", phase="1", protocol="<protocol>")`.

### Phase 2 — Test selection

#### Step 1: Scan existing tests

Look in `protocol-testing/{protocol}/{protocol}_tests/` for files matching `*_test*.ivy`. Group them by subdirectory:

- `server_tests/` — tests targeting server IUTs (Ivy acts as client)
- `client_tests/` — tests targeting client IUTs (Ivy acts as server)
- `mim_tests/` — man-in-the-middle attack tests

#### Step 2: Present options via `AskUserQuestion`

Offer the user three choices:

1. **Run ALL existing tests** for the target protocol
2. **Pick specific test(s)** from the list found in Step 1
3. **Design a new test inline** — pulls supplementary knowledge for test authoring

If the user picks option 3, invoke `Skill(skill="panther-ivy-plugin:ivy-syntax")` and `Skill(skill="panther-ivy-plugin:specification-patterns")` to load authoring guidance. Guide the user through creating the test spec, then continue to Phase 3.

#### Situation Briefing — Test Selection Confirmation

Apply the **Situation Briefing** pattern (a structured pre-action context dump) as the gate checkpoint (do not proceed without explicit confirmation):

- **What happened:** Summarize which test(s) were found / selected and what they test (protocol feature, role, RFC section).
- **Options:** "Compile and run all selected tests" / "Narrow selection" / "Design a new test instead"

#### When you cannot ask

The refiner agent holds no `AskUserQuestion`, so neither the menu nor the briefing can reach the user, and a confirmation would never come. Take option 1, every test of the protocol, name each selected test in your reply, and write the Situation Briefing into the reply instead of waiting. Then continue to Phase 3.

#### Step 3: Update state

Update phase to `"2"` via `ivy_workflow_state(action="set", workflow="refine", phase="2", protocol="<protocol>")`.

### Phase 3 — Compile

**Tool selection.** Before the first tool call in this phase, load `Skill(skill="panther-ivy-plugin:ivy-toolkit")` and consult its parameter matrix for `ivy_compile`. The toolkit skill owns the canonical tool taxonomy; do not rely on memory for tool flags or modes.

For each selected test file, call:

```
ivy_compile(relative_path=<test_file>, target="test")
```

#### On SUCCESS

Move to Phase 4. Update phase to `"3"` via `ivy_workflow_state(action="set", workflow="refine", phase="3", protocol="<protocol>")`.

#### On a staging failure

A result whose `outcome` reads ERROR `staging_failed` means the compile folder could not be prepared, and nothing was compiled: the test's workspace puts it in a layer this server has no layer folder linking it for yet (the server is still starting, or a new file is not linked yet), or linking failed. Nothing in the model is wrong, so this result does not take the diagnose branch. Say so in your reply, naming the test and quoting the cause, and recompile once the server has finished starting; if the same cause repeats, ask the user to rebuild the index. That recompile does not count against the Phase 7 attempt counter.

#### On a missing host header

A result whose `outcome` reads an ERROR `environment_missing` whose every error diagnostic is a `cpp_compiler` error saying an included file was not found means Ivy's front-end check and C++ generation passed, and this host cannot build the test binary: the generated C++ includes a header this host lacks, as every test on the standard library's `udp_impl` meets `linux/if_packet.h` on a host without it. Nothing in the model is wrong. Say so in your reply, naming the test and the missing header, then update phase to `"3"` via `ivy_workflow_state(action="set", workflow="refine", phase="3", protocol="<protocol>")` as on success, and move to Phase 4. The same reason with no such diagnostic, Ivy's `ivyc` not importable by the server, is not this result: nothing was generated.

Any other result takes the diagnose branch below: an error with `source: ivy_check`, a `cpp_compiler` error that is not a missing include, or a missing header beside any other error. An ERROR `staging_failed` never takes it: it takes the staging-failure branch above.

#### On compile FAIL

1. Load `Skill(skill="panther-ivy-plugin:verification-failures")` for the compile-error catalog and counterexample-pattern index.
2. Diagnose the error inline against the catalog (the refiner agent owns this — no separate dispatch is needed because `verification-failures` is preloaded).
3. Present the diagnosis and a suggested fix to the user.
4. If the user agrees, apply the fix, then loop back to Phase 3 (recompile). The Phase 7 attempt-counter applies to recompile loops as well — increment on each retry.
5. If the user declines, ask whether they want to fix it themselves or abandon.

### Phase 4 — Execute

<HARD-GATE>
Do NOT proceed to `ivy_verify` if Phase 3 (Compile) did not return success
on the target file. The one exception is an ERROR `environment_missing`
whose every error diagnostic is a `cpp_compiler` error saying an included
file was not found (Phase 3, "On a missing host header"): it proceeds to
`ivy_verify`.
Do NOT skip the inline G4 verification-gate dispatch
after `ivy_verify` returns — the gate dispatch is what catches false SOUND.
Do NOT claim verification complete until G4 emits SOUND (or UNSOUND has
been resolved: each `[GAP: #NN]` fixed, or deferred by the user).
</HARD-GATE>

Run the compiled test:

```
ivy_verify(relative_path=<test_file>, protocol=<protocol>)
```

#### Verify result is journalled by the tool

`ivy_verify` journals one `verify_result{status, isolate}` per isolate it checked, itself, whenever a workflow is active for the file's protocol: PASS when at least one of the isolate's checks was evaluated and none failed, FAIL (with `reason: check_failed`) when any failed, the run's own status when the run reached no per-isolate verdict (INCOMPLETE when it timed out or died, FAIL with `reason: diagnostic_error` when the model failed to load) — under the requested isolate, or under the sentinel isolate `*` when the run was un-narrowed — for the requested isolate of a single run, VACUOUS with `reason: empty_scope` when Ivy never entered it and VACUOUS with `reason: no_obligations` when Ivy entered it and found nothing to prove, and no event for any other isolate it merely enumerated. A fan-out's sub-run on an isolate (or an action) with nothing to prove journals no event; its `warnings` say `verify_result not journalled: isolate 'X' holds nothing to prove` (or `… action A of isolate I holds nothing to prove`). Do not append `verify_result` by hand. If the result carries a `warnings` entry beginning `verify_result not journalled:`, read it: it names the reason (no active workflow, no protocol resolved, nothing verified, isolates with no evaluated check, a unit with nothing to prove) and the fix is to set the workflow or the workspace, never to write the event manually.

Still read `check_results.isolate_summary` before reporting a run as clean: one `ivy_verify` run covers many isolates, and this project has already paid once for treating library isolates passing, with the protocol isolate itself unchecked, as a protocol-level result. The journal records what was checked, not what you meant to check.

#### G4 verification gate (inline dispatch — false-SOUND catcher)

The refiner agent dispatches G4 critics inline immediately after `ivy_verify` returns, in the same turn:

<HARD-GATE>
G4 verification gate (every `ivy_verify` return, pass or fail): apply the
**Multi-Perspective Exploration (MPE)** pattern. Dispatch
`g-fidelity-critic` ×3 in parallel (single message, three `Agent` calls)
for asymmetric vote, using verbatim G4 prompts
(`skills/ivy/references/critic_prompts/g4_verification.md`), catalog slices
`#200-249` + `#250-299` + `#400-499`. Verdict actions: SOUND advances;
UNSOUND writes `[GAP: #NN]` markers and blocks until fix-and-re-verify
or the user's deferral (the marker becomes `# DEFERRED t-<ticket id>`); ABSTAIN proceeds to Phase 6
with `abstain_reason` as the starting hypothesis.
The PostToolUse hook on `ivy_verify` is a backstop — the refiner is responsible
for inline dispatch and must not defer to the hook for the primary G4
invocation. Dispatch shape: `Skill(skill="panther-ivy-plugin:ivy")`
`references/parallel-dispatch.md`.
</HARD-GATE>

The load-bearing purpose of inline G4 is to catch **false `SOUND`** — an `ivy_verify` reply reading `**Outcome**: PASS` when the proof obligation collapsed via unsound `assume`, trusted-isolate leakage, or solver wall-timeout masqueraded as pass (catalog `#401`, `#402`, `#403`, `#404`). Full discipline contract, verbatim critic prompts, and catalog details: `references/failure-diagnosis.md` § "G4 Verification Gate".

For an end-to-end walkthrough of one verify cycle (compile → FAIL with counterexample → inline counterexample interpretation → fix → re-verify → SOUND → completion-gate) showing the verbatim `ivy_verify` reply, the catalog-`#410` application, and the unified diff, Read `references/worked-example-quic-handshake.md`.

#### On PASS

1. Update phase to `"4"`, Phase 4 being finished, via `ivy_workflow_state(action="set", workflow="refine", phase="4", protocol="<protocol>")`.
2. Report in the §8 terminal-state format from `.claude/rules/journaling-contract.md`: `[ivy-refine] Phase 4 PASS (G4 SOUND, vote N-of-3). Verification passed for <test_file>.` Append the verdict to the journal as a `gate_verdict` event.
3. Offer follow-ups via `AskUserQuestion`: "Run against a real implementation? Check coverage? Review model quality? Done."
4. If the user picks coverage or review, do NOT dispatch review directly. Set `next_dispatch_hint` to `review: coverage and quality of <test_file>`; the loop dispatches the reviewer.
5. If the user picks "Run against a real implementation", set `next_dispatch_hint` to `experiment: run <test_file> against an implementation`; the loop dispatches the experimenter.
6. If the user picks "Done", set `next_dispatch_hint` to `null`.

In every case proceed to completion, which clears the active-workflow flag with `outcome="completed"`.

#### Reflection Gate — Post-Execution Direction

After Phase 4 completes (pass or fail), apply the **Reflection Gate** pattern (pause and re-evaluate before escalating):

- **Current state:** "Verification [passed/failed] for [test_file]. [Brief result summary]."
- **On pass — alternative workflows:**
  - `experiment`: "Run this test against a real implementation"
  - `review`: "Check coverage and quality of the verified model"
  - `build`: "Continue building additional layers or tests"
- **On fail — alternative workflows:**
  - `build`: "The failure may indicate structural issues — switch to build to fix the model"
  - Stay in `refine`: "Continue to diagnosis (Phase 6)"

#### Knowledge Gate: Post-Execution

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: verification pass/fail patterns and what drove the outcome. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

#### On FAIL

Move to Phase 6. Update phase to `"4"` via `ivy_workflow_state(action="set", workflow="refine", phase="4", protocol="<protocol>")`.

### Phase 6 — Diagnose

#### Structural fixes

If a fix is structural (a layer is wrong or missing) rather than a patch, do not request a patch: clear the active-workflow flag, end on the terminal-state line, and name `build` in `next_dispatch_hint` with the layer and the reason. The loop dispatches the builder at its normal authoring entry. When you cannot ask, this exit is not yours: follow "When you cannot ask" below, which puts the structural fix in your briefing and ends with `next_dispatch_hint` `null`.

#### Counterexample interpretation (inline)

When `ivy_verify` returns FAIL with a counterexample, the refiner agent interprets it inline — `verification-failures` is preloaded at agent spawn. There is no separate diagnostic-agent dispatch:

1. Load the catalog: `Skill(skill="panther-ivy-plugin:verification-failures")` for the numbered counterexample-pattern index, debugging methodology, and claim-resolution gate.
2. Walk the counterexample trace step-by-step, mapping each step to a catalog pattern (e.g., `#410` missing-guard, `#420` invariant-induction-gap, `#430` array-bounds-state-coupling).
3. For structural / include-graph concerns, dispatch `ivy-reviewer-agent` for a deeper audit (the structural-issue case is the only Phase 6 sub-agent dispatch — pattern-based diagnosis stays inline).
4. Cite the catalog pattern by number in the diagnosis presented to the user. Catalog pattern numbers are referenced verbatim from `verification-failures`; do not coin new numbers locally.

#### MPE diagnosis (when patterns disagree)

When inline pattern interpretation is ambiguous (multiple catalog patterns plausible, or the trace does not cleanly match any single pattern), apply the **Multi-Perspective Exploration (MPE)** pattern. Dispatch 3 sibling `Explore` agents in parallel — single message, three `Agent` tool calls (`Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md` for the canonical dispatch shape). Roles: Conservative Architect (top-down design analysis) + Pragmatic Engineer (state-machine walk-through) + Adversarial Auditor (alternative-input stress test). Aggregate the three findings before classifying.

#### Classify the failure

Classify into one of three categories:

- **Invariant violation** — a property that should hold does not. The counterexample trace shows a reachable state where an invariant or `require` is falsified.
- **Type error** — type mismatch, missing type interpretation, or unresolved type in the model.
- **Structural issue** — include path problems, missing modules, circular dependencies, unresolved symbols.

#### Gate checkpoint

Ask via `AskUserQuestion`: "Fix it yourself, or want me to attempt the fix?" Wait for explicit confirmation before proceeding. Update phase to `"6"` via `ivy_workflow_state(action="set", workflow="refine", phase="6", protocol="<protocol>")`.

#### When you cannot ask

The refiner agent holds no `AskUserQuestion`, so neither this checkpoint nor the Phase 7 briefing can reach the user, and an answer would never come. Taking the briefing's first option yourself would act on a fix nobody chose. Unless your dispatch carries the fix the user chose, report and stop, on every route into this phase: a FAIL, an UNSOUND verdict or an ABSTAIN. Write your diagnosis and the Situation Briefing — Fix Strategy into your reply, with the fix you recommend as its first option, a structural fix included, and apply and request no fix. Update phase to `"6"` via `ivy_workflow_state(action="set", workflow="refine", phase="6", protocol="<protocol>")`, clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, end on the terminal-state line with the verdict that brought you here, and set `next_dispatch_hint` to `null`. Do not wait. The loop relays your briefing, and the user picks the fix.

When your dispatch carries the fix the user chose from that briefing, resume at Phase 7 and run it as written: Step 1 counts the attempt, and Step 2 requests the fix.

#### Post-Edit workspace-scope warning response

If a Phase 7 `Edit` on a `.ivy` file draws the `workspace/scope.py` PreToolUse hook's `[ivy-workspace-scope] WARNING`, the edit has landed outside the active workspace. Append a `progress` journal entry (`{kind: "workspace_edit_out_of_scope"}`) and present `AskUserQuestion` with three options: switch workspace, clear workspace restrictions, or abandon (revert) the edit. Full journal payload and AskUserQuestion phrasing: `references/workspace-scope-warning.md`. (This section described the hook as blocking the edit until 2026-09-22; it warns and never blocks, per hook-review ticket 18.)

### Phase 7 — Fix loop (attempt-counter accountability)

<HARD-GATE>
Entry to the fix loop is gated by the attempt-counter cap. Before any fix is
applied — whether by an inline Edit or by the builder —
evaluate the gate (Step 1 below). If the cap has fired, present the 3-option
escalation menu via `AskUserQuestion` and DO NOT apply or dispatch the fix.
</HARD-GATE>

#### Situation Briefing — Fix Strategy

Apply the **Situation Briefing** pattern (a structured pre-action context dump):

- **What happened:** Summarize the diagnosis: failure classification, root cause hypothesis, catalog pattern cited.
- **Options via `AskUserQuestion`:**
  - "Apply the recommended fix from the diagnosis" (describe the specific fix)
  - "Try a different fix approach" (if MPE roles disagreed, present the alternative)
  - "Fix it manually — I'll handle this"
  - "Abandon this test and move on"

#### Step 1: Attempt-counter gate evaluation

1. Compute the attempt key as the test file path relative to the protocol directory.
2. Read the journal (`ivy_workflow_state(action="get_journal", last_n=200)`), walk backward to the most recent `progress{kind: "override_attempt_cap", key: <same>}` entry (`override_idx`), then count `progress{kind: "fix_attempt", key: <same>}` entries after `override_idx`.
3. If `count >= 3`, DO NOT apply the fix. Present the 3-option escalation menu via `AskUserQuestion`:
   - **Continue anyway** — append `progress{kind: "override_attempt_cap", key: "<test_file>"}` and reset the cap. (A `progress` row: its whole point is the `key` field the attempt-counter gate reads back.)
   - **Abandon this file** — append `progress{kind: "escalation", summary: "Abandon <test_file> after the attempt cap", context: "<why>"}` and exit to On Completion.
   - **Switch workflow** — end this run and name `build` in `next_dispatch_hint` for a structural rethink.
4. Otherwise, append the fix-attempt marker and proceed:
   ```
   ivy_workflow_state(
     action="append_journal",
     protocol="<protocol>",
     event_type="progress",
     state='{"kind": "fix_attempt", "key": "<test_file>", "attempt": <int>}'
   )
   ```

The cap value (3) is documented inline; raise it only via the `override_attempt_cap` progress event so the change is journal-visible. ABSTAIN handling (treat as inconclusive — proceed to Phase 6 with `abstain_reason` as starting hypothesis): see `references/failure-diagnosis.md` Steps 1–2.

#### Step 2: Apply the fix

**Primary path — the builder applies it.** `refine-ops` normally runs inside `panther-ivy-plugin:ivy-refiner-agent`, which is read-only on specification files (`disallowedTools: ["Edit","Write"]`) by design: the refiner diagnoses, the builder edits. Do not attempt an Edit — it will be refused. Inside the refiner agent you reach this step only when your dispatch carries the fix the user chose (Phase 6, "When you cannot ask"). Then:

1. Compose the rewrite request in your reply: the file, the line, and the concrete change to make — not just the symptom. A request the builder cannot act on without re-deriving the diagnosis wastes the round trip.
2. Set `next_dispatch_hint` to `build: apply the fix at <file>:<line>`.
3. Clear active-workflow per the terminal HARD-GATE (`.claude/rules/journaling-contract.md` §5) and END TURN.

The loop dispatches the builder with the request and then the refiner again, in the same turn, and refine resumes at Step 3. Each round trip costs two dispatches, so batch the whole diagnosed fix into one request rather than one per line.

**Exception — direct Edit.** When `refine-ops` runs in a context that permits Edit (not inside the refiner agent), apply the fix inline. Invoke `Skill(skill="panther-ivy-plugin:ivy-syntax")` for language reference before changing `.ivy` files, then follow the post-Edit workspace-scope warning response in Phase 6.

`NO_FIX_WITHOUT_VERIFY` binds on both paths: no claim of resolution without a fresh `ivy_verify` / `ivy_compile` result on the edited spec.

#### Step 3: Re-verify

Loop back to Phase 3 (recompile). The cycle is: Phase 3 → Phase 4 → Phase 6 → Phase 7 → Phase 3. `NO_FIX_WITHOUT_VERIFY` binds: no claim of resolution without a fresh `ivy_verify` / `ivy_compile` tool result on the edited spec.

#### Knowledge Gate: post-fix

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: the bug that was diagnosed and fixed (what was non-obvious) and the error-to-fix pattern for future sessions. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

## Process Flow

```dot
digraph refine_ops {
  start [shape=doublecircle];
  preflight [shape=box, label="Phase 1\nPreflight"];
  test_sel [shape=box, label="Phase 2\nTest selection"];
  compile [shape=box, label="Phase 3\nCompile"];
  exec [shape=box, label="Phase 4\nivy_verify"];
  g4 [shape=diamond, label="G4 verdict?"];
  iut_proposal [shape=box, label="propose experiment\non PASS\n+ user requests IUT"];
  diag [shape=box, label="Phase 6\nDiagnose\n(inline catexp)"];
  fix [shape=box, label="Phase 7\nFix\n(attempt-counter)"];
  cap [shape=diamond, label="attempts >= 3?"];
  done [shape=doublecircle];
  start -> preflight -> test_sel -> compile -> exec -> g4;
  g4 -> iut_proposal [label="SOUND + PASS\n+ user wants IUT"];
  g4 -> diag [label="UNSOUND/ABSTAIN/FAIL"];
  iut_proposal -> done [label="the loop dispatches"];
  g4 -> done [label="SOUND + PASS\n+ user picks Done/Review"];
  diag -> done [label="cannot ask:\nbriefing in reply\nhint null"];
  diag -> fix [label="the fix the\nuser chose"];
  fix -> cap;
  cap -> done [label="cap fired\nuser abandons"];
  cap -> compile [label="below cap\nre-verify"];
}
```

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.

- **Progress**: After completing a meaningful sub-step (e.g., compile success, G4 verdict, fix attempt N), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

- **Fix attempts**: Every Phase 7 fix-apply increments the attempt counter via:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "fix_attempt", "key": "<file>", "attempt": <int>}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying attempt counters and gate verdicts.

## Background Verification

When `ivy_verify` would block for minutes, run it in a background subagent via `Agent(run_in_background: true, ...)` while productive work (coverage checks, code review, other-file diagnostics) continues in the main conversation. On completion, integrate per phase (PASS → next phase; FAIL → Phase 6 Diagnose). The staleness rule applies: re-run if any `.ivy` file was edited since the background run started. Full when-to-use, spawn prompt template, during-the-wait guidance, and result integration: `references/background-verification.md`.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`. If the run proposes another workflow next (the user picked a follow-up on Phase 4 PASS, or the fix the user chose needs the builder), it is named in `next_dispatch_hint` and the loop dispatches it; otherwise the hint is `null`.

## Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit `[ivy-refine] {phase} {verdict}.` → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. The per-refine specifics:

<HARD-GATE>
The terminal state of refine is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `experiment: run <test_file> against an implementation` (Phase 4 PASS, the user asked for IUT validation).
- `review: coverage and quality of <test_file>` (Phase 4 PASS, the user asked for a review).
- `build: apply the fix at <file>:<line>`, with the rewrite request in the reply. Inside the read-only refiner agent this is the Phase 7 exit when the dispatch carries the fix the user chose; the loop dispatches the refiner again after the builder's edit.
- `build: <layer> needs a structural fix` (diagnosis surfaced a structural fix, and the user chose it).
- `null` (nothing more asked, or the refiner could not ask and wrote its diagnosis and fix strategy into the reply: Phase 6, "When you cannot ask").

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `experiment-ops`, `review-ops`,
`triage-ops`) directly from refine. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends.
</HARD-GATE>

## Failure recovery (sub-agent dispatches)

Refine dispatches `g-fidelity-critic` ×3 (Phase 4 G4 inline gate), MPE Explore agents (Phase 6 ambiguous-counterexample diagnosis), and `ivy-reviewer-agent` (Phase 6 structural-issue audit). Apply the canonical failure-recovery contract from `.claude/rules/agent-dispatch.md` for every dispatch:

- Agent-dispatch telemetry is written by `hooks/scripts/record/agent-dispatch.py` on SubagentStart/Stop. Do not append it manually.
- Use the per-tier timeout (Sonnet: 90 s; Opus: 180 s; `ivy-reviewer-agent` is Opus tier with no auto-retry on `context_exhaustion`).
- On `timeout` / `context_exhaustion` / `partial` / `malformed`: classify, append `agent_dispatch_failure`, auto-retry once. On second failure or `tool_not_found` / `explicit_error`: present `AskUserQuestion(retry-manually | skip | abandon)`.

For MCP tools (`ivy_compile`, `ivy_verify`, `ivy_workspace`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to triage. Note: `ivy_verify` is NOT auto-retried by the read-only retry hook (not idempotent).

## Integration

- **Called by:** orchestrator on refine dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "verify this", "check my spec", "diagnose this counterexample"; after build's layers are written, and after an experiment whose trace points at the spec (the loop dispatches both).
- **Single-shot alternative:** call `ivy_verify` directly for a one-off verification without workflow state; see `commands/README.md` for the four commands that do exist.
- **Calls:** `triage` (preflight only), `g-fidelity-critic` (Phase 4 G4 inline), `ivy-reviewer-agent` (Phase 6 structural-issue audit), MPE Explore agents (Phase 6 ambiguous diagnosis).
- **Proposes next:** `experiment` (post-PASS IUT validation), `review` (post-PASS coverage / quality follow-up), `build` (a diagnosed fix, or a structural one).
- **Knowledge skills loaded:** `verification-failures` (Phase 3 compile-error catalog, Phase 6 counterexample interpretation, claim-resolution gate), `ivy-syntax` (Phase 2 option 3, Phase 7), `specification-patterns` (Phase 2 option 3), `ivy-toolkit` (tool selection).
- **Inline patterns:** Situation Briefing (Phase 2 test-selection confirmation, Phase 7 fix strategy), Reflection Gate (Phase 4 post-execution direction), Multi-Perspective Exploration (Phase 4 G4 verification gate, Phase 6 ambiguous-pattern diagnosis). A candidate learning is recorded at the Knowledge Gates in Phase 4 and Phase 7. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion. Multi-Agent dispatch shape: `Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md`.
- **MCP tools used:** `ivy_compile`, `ivy_verify`, `ivy_workspace`, `ivy_workflow_state`, `ivy_analysis`, `ivy_diagnostics`.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`.
- **Failure-recovery contract:** `.claude/rules/agent-dispatch.md` for sub-agent dispatches; `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_FIX_WITHOUT_VERIFY`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Hook backstop:** the G4 PostToolUse backstop on `ivy_verify` fires too; primary G4 dispatch is inline in Phase 4.

## References

- `references/glossary.md` — Calibrated definitions of `SOUND`, `ABSTAIN`, MPE, iron law, knowledge gate.
- `references/failure-diagnosis.md` — Phase 6 diagnosis procedure, attempt-counter recovery protocol, G4 verification-gate discipline contract.
- `references/worked-example-quic-handshake.md` — End-to-end refine cycle walkthrough (compile → FAIL → counterexample interpretation → fix → re-verify → SOUND).
- `references/workspace-scope-warning.md` — Response to the post-Edit `[ivy-workspace-scope] WARNING`, with journal payload and AskUserQuestion phrasing.
- `references/background-verification.md` — When and how to run `ivy_verify` in a background subagent.

<!-- Restored inline 2026-09-09: this table lived in .claude/rules/*-anti-patterns.md,
     whose `paths:` glob was documented as auto-loading on skill entry. Measured: `paths:`
     globs fire on Read, never on Skill() invocation, so it never loaded. The skill body is
     the delivery mechanism that is proven to work. -->

## Red Flags — Refine

| Thought | Reality |
|---|---|
| "ivy_verify returned SOUND, we're done" | G4 critic verdict required before any claim. SOUND alone is necessary but not sufficient — whitelisted `assume`, trusted-isolate leak, or solver wall-timeout masquerade can produce false SOUND. The refiner agent dispatches G4 inline. |
| "I can fix the failure without re-verifying" | `NO_FIX_WITHOUT_VERIFY`: every fix loops back through Phase 3 (compile) and Phase 4 (verify). No claim of resolution without fresh tool output. |
| "Three failed attempts, one more should do it" | Phase 7 caps fix attempts at 3 per test file. Above the cap, present the escalation menu — do not silently retry. The cap is journaled via `progress{kind: fix_attempt}` for cross-session accountability. |
| "G4 will fire from the post-tool hook, I'll just keep moving" | The refiner dispatches G4 inline after every `ivy_verify` return. The hook backstop fires too, but inline dispatch is what the workflow consumes for its verdict; the hook protects against agent-side omission only. |
| "STALENESS_RULE doesn't apply, I just edited one file" | A tool result is stale if any file in the include closure changed since the result's timestamp. Re-run before claiming PASS, transitioning phases, or proposing a concrete patch. |
| "I'll inline-Edit the .ivy file from inside the refiner agent" | The refiner agent has `disallowedTools: ["Edit","Write"]`. Put the rewrite request in the reply, and name `build` in `next_dispatch_hint` only when the dispatch carries the fix the user chose; otherwise the hint is `null` (Phase 6, "When you cannot ask"). The loop dispatches the builder. |
| "Coverage looks good, skip the citation" | `NO_QUALITY_WITHOUT_COVERAGE`: every coverage / quality verdict that follows a refine cycle MUST cite a fresh `ivy_coverage` / `ivy_quality` tool output. Personal heuristic is not a substitute. |
| "Findings are obvious, skip the MPE roles" | The three MPE roles (Conservative Architect / Pragmatic Engineer / Adversarial Auditor) are the calibrated source. Skipping bypasses the asymmetric-vote discipline and context-isolation invariants. Refine consumes MPE on G4 diagnosis paths and on coverage follow-ups. |
| "WARNING/INFO findings can be ignored" | They surface in the resolution lifecycle. Fix each, or ask the user whether to defer it: only the user defers, and the site then carries one `# DEFERRED t-<ticket id>` line naming the work ticket. Do not silently skip. |
