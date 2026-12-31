# Refine-ops — failure-diagnosis reference

Detailed failure-diagnosis and fix procedures for refine-ops Phases 6 and 7, plus what the G4 verification gate audits and how its verdict is handled.

---

## G4 verification gate

A PostToolUse hook makes G4 owed when an `ivy_verify` reads PASS, FAIL or VACUOUS, and the loop fans it out when the refiner returns.

### Catalog slice

- **Catalog slices applied by critics**: `#200-249` (structural patterns) + `#250-299` (layer-modeling patterns) + `#400-499` (verification-soundness patterns).

### What the critics audit

The load-bearing purpose is to catch **false `SOUND`** — an `ivy_verify` reply reading `**Outcome**: PASS` when the proof obligation collapsed for a non-soundness reason. Specifically the critics scan for:

| Pattern | Meaning |
|---|---|
| `#403` | Error whitelisted via comment-out or `assume` |
| `#401` | Unsound `assume` collapsed the proof obligation |
| `#402`, `#207` | Trusted-isolate NativeAction leak into other isolates |
| `#404` | Solver wall-timeout masquerading as pass (the header's `**Duration**` near `timeout`) |

### Verdict handling

- **`VERDICT_SOUND`** — treat `ivy_verify` result as authoritative; advance the workflow.
- **`VERDICT_UNSOUND`** — write `[GAP: #NN]` markers at the cited sites. These must be resolved (fix and re-verify) or deferred by the user (only the user defers: the loop asks, writes the record action's `defer` act on the answer, and replaces the marker with `# DEFERRED t-<ticket id>`) before the workflow treats the verification as conclusive.
- **`VERDICT_ABSTAIN`** — treat the verdict as inconclusive — not a pass, not a fail. The loop holds the gate, as it does on UNSOUND, and asks the user accept or fix; on a fix the refiner starts at Phase 6 Diagnose with the dissent as its hypothesis.

### Discipline contracts

Verbatim prompts, dual-context isolation, and the asymmetric 2-of-3 vote rule live in `skills/ivy/references/parallel-dispatch.md` and `.claude/rules/gate-verdicts.md`; the G4 critic template is `skills/ivy/references/critic_prompts/g4_verification.md`. GAP-marker conventions (placement per file type, promotion rules, anti-patterns): `.claude/rules/gap-markers.md`.

---

## Phase 6 — Diagnose

### Step 1: Load failure-pattern catalog (inline)

Invoke `Skill(skill="panther-ivy-plugin:verification-failures")` to load the numbered counterexample-pattern index, debugging methodology, and the claim-resolution gate. The verifier agent owns counterexample interpretation in-place — there is no separate diagnostic-agent dispatch for pattern-based diagnosis. The catalog is the agent's reference; this loop step is a guarded reload, not a sub-agent call.

### Step 2: Walk the counterexample

For each step in the `counterexample.steps` array:

1. Identify the firing action and the variable assignments.
2. Match the step against catalog patterns (e.g., `#410` missing-guard, `#420` invariant-induction-gap, `#430` array-bounds-state-coupling).
3. Cite the catalog pattern by number when summarizing the diagnosis. Pattern numbers come from the `verification-failures` catalog verbatim; do not coin local numbers.

### Step 3: When patterns disagree

Offer the exploration `SKILL.md` § "When patterns disagree" names, on the question "What is the root cause of this verification failure and what is the best fix strategy?". You dispatch no agent for it: the loop runs it when the user picks it, and your next dispatch carries the findings.

### Step 4: Classify the failure

Classify into one of three categories:

- **Invariant violation** — a property that should hold does not. The counterexample trace shows a reachable state where an invariant or `require` is falsified.
- **Type error** — type mismatch, missing type interpretation, or unresolved type in the model.
- **Structural issue** — include path problems, missing modules, circular dependencies, unresolved symbols.

On structural issues that `ivy_diagnostics(mode="structural")` does not settle, end the run with the hint `review: audit the structure of <file>`. The loop dispatches the reviewer for the audit of the include graph and layer structure, then the refiner again with its findings.

### Step 5: Write the diagnosis

Write the failure classification, the cited catalog patterns and the briefing of Phase 7 into your reply, as `SKILL.md` § "When you cannot ask" says. You apply no fix and request none before the user has chosen one.

### Step 6: Update state

Update phase to `"6"` via `ivy_workflow_state(action="set", workflow="refine", phase="6", protocol="<protocol>")`.

---

## Phase 7 — Fix

Only entered when the dispatch carries the fix the user chose from the briefing of `SKILL.md` § "Situation Briefing — Fix Strategy".

### Step 1: Attempt-counter gate

Before requesting the fix, evaluate the attempt-counter gate:

1. Compute the attempt key as the test file path relative to the protocol directory.
2. Read the journal (`ivy_workflow_state(action="get_journal", last_n=200)`), walk backward to the most recent `progress{kind: "override_attempt_cap", key: <same>}` entry (`override_idx`), then count `progress{kind: "fix_attempt", key: <same>}` entries after `override_idx`.
3. If `count >= 3`, DO NOT request the fix. End the run (`SKILL.md` § Terminal state) with the hint `ask the user: keep trying <test_file>, abandon it, or rethink the structure?` and the attempts so far in `claim`. The dispatch that brings the answer does this first:
   - **Keep trying** — append `progress{kind: "override_attempt_cap", key: "<test_file>"}` and reset the cap. (A `progress` row: its whole point is the `key` field the attempt-counter gate reads back.)
   - **Abandon this file** — append `progress{kind: "escalation", summary: "Abandon <test_file> after the attempt cap", context: "<why>"}` and exit to On Completion.
   - **Rethink the structure** — not yours: the loop dispatches the builder.
4. Otherwise, append the fix-attempt marker and proceed:
   ```
   ivy_workflow_state(
     action="append_journal",
     protocol="<protocol>",
     event_type="progress",
     state='{"kind": "fix_attempt", "key": "<test_file>", "attempt": <int>}'
   )
   ```

The cap is 3 attempts per test file, cumulative across sessions until an `override_attempt_cap` progress event soft-resets the count. Raise the cap only via the journal-visible progress event.

### Step 2: Hand the fix to the builder

You cannot edit. Write the rewrite request into your reply, the file, the line and the concrete change, and set `next_dispatch_hint` to `build: apply the fix at <file>:<line>`, as `SKILL.md` Phase 7 Step 2 says.

### Step 3: Re-verify

Loop back to Phase 3 (recompile). The cycle is: Phase 3 (compile) → Phase 4 (execute) → Phase 6 (diagnose) → Phase 7 (fix) → Phase 3 again.

This loop continues until verification passes, the user decides to stop, or the journal-counted attempt cap fires (3 attempts per test file, cumulative across sessions; soft-reset via the `override_attempt_cap` progress event).

### Knowledge Gate: post-fix

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: the bug that was diagnosed and fixed (what was non-obvious) and the error-to-fix pattern for future sessions. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

---

## Post-IUT wire validation

This check is the experimenter's, not yours: it counts messages in the run's pcap with `tshark`, and you hold no shell. The experimenter makes it as part of its trace analysis (`skills/experiment-ops/references/iut-output-analysis.md` § "Wire validation"), and its findings reach you in the dispatch's `prior_findings`. When a run you were handed was never checked this way, say so in `claim`.
