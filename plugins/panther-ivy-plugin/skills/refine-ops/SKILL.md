---
name: refine-ops
description: "Operating procedure preloaded into the ivy-refiner-agent at spawn. Use when the ivy orchestrator dispatches the refiner agent for Ivy spec verification (compile -> ivy_verify -> diagnose -> fix). Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Refine Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-refiner-agent`. Carries an Ivy test spec through the compile → verify cycle, interprets counterexamples in-place via the preloaded `verification-failures` catalog, and runs the Phase 7 fix loop under an attempt-counter cap. The orchestrator dispatches this agent; this body teaches the agent how to operate. IUT execution against real implementations is OUT of scope here: it is experiment's work, which this skill proposes in its reply and the loop dispatches.

For the calibrated meanings of "iron law" and "knowledge gate" as used below, Read `references/glossary.md` once — these terms have fixed definitions and are not paraphrased here. Gate-verdict semantics (`SOUND` / `UNSOUND` / `ABSTAIN`) arrive **with each gate's dispatch directive**, inlined by the hook that fires it. `.claude/rules/gate-verdicts.md` is the maintainer reference and does **not** auto-load here: a `paths:` glob fires on a Read of a matching file, never on `Skill()`.

## Phases

### Phase 0 — Plan-mode option framings

The loop offers these when it authors a plan. You ask none of them:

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

Run a read-only stack-health probe via `ivy_status()`:

```
ivy_status()
```

If the probe is clean, proceed. If it fails, end the run: clear the flag, end on the terminal-state line, and set `next_dispatch_hint` to `triage: <what the probe said>`. The loop dispatches triage, then the refiner again.

#### Step 2: Detect target protocol

Resolve the protocol in this order:

1. Check `IVY_WORKSPACE_ROOT` environment variable
2. Check the active workspace state via `ivy_workspace(action="get")`
3. Scan the current working directory for `protocol-testing/` subdirectories

If the protocol is still ambiguous, end the run (§ Terminal state) with the hint `ask the user: which protocol?` and the candidates in `claim`.

#### Step 3: Update state

Update the active-workflow phase to `"1"` via `ivy_workflow_state(action="set", workflow="refine", phase="1", protocol="<protocol>")`.

### Phase 2 — Test selection

#### Step 1: Scan existing tests

Look in `protocol-testing/{protocol}/{protocol}_tests/` for files matching `*_test*.ivy`. Group them by subdirectory:

- `server_tests/` — tests targeting server IUTs (Ivy acts as client)
- `client_tests/` — tests targeting client IUTs (Ivy acts as server)
- `mim_tests/` — man-in-the-middle attack tests

#### Step 2: Select the tests

Run the tests the dispatch names. When it names none, run every test of the protocol. Ask nothing here: name each selected test in your reply, with what it tests (protocol feature, role, RFC section), and go on to Phase 3. When the tests asked for do not exist yet, writing one is build's work: end the run with the hint `build: write a test for <what is to be tested>`.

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

A result whose `outcome` reads ERROR `staging_failed` means the compile folder could not be prepared, and nothing was compiled: the test's workspace puts it in a layer this server has no layer folder linking it for yet (the server is still starting, or a new file is not linked yet), or linking failed. Nothing in the model is wrong, so this result does not take the diagnose branch. Say so in your reply, naming the test and quoting the cause, and recompile once the server has finished starting. That recompile does not count against the Phase 7 attempt counter. If the same cause repeats, stop at Phase 3 ("Stopping at Phase 3" below) with the hint `ask the user: rebuild the index for <test_file>?` and the cause in `claim`.

#### On a missing host header

A result whose `outcome` reads an ERROR `environment_missing` whose every error diagnostic is a `cpp_compiler` error saying an included file was not found means Ivy's front-end check and C++ generation passed, and this host cannot build the test binary: the generated C++ includes a header this host lacks, as every test on the standard library's `udp_impl` meets `linux/if_packet.h` on a host without it. Nothing in the model is wrong. Say so in your reply, naming the test and the missing header, then update phase to `"3"` via `ivy_workflow_state(action="set", workflow="refine", phase="3", protocol="<protocol>")` as on success, and move to Phase 4. The same reason with no such diagnostic, Ivy's `ivyc` not importable by the server, is not this result: nothing was generated.

#### On a compile that did not finish

A result whose `outcome` reads INCOMPLETE means the compile did not finish, so nothing was decided about the model: it never takes the diagnose branch, never counts a Phase 7 attempt, and never reaches Phase 4, whatever this branch does next. Read its `reason`:

- `aborted` (the run died with no error diagnostic, its detail quoting the exit message, or the Ivy engine ended while it ran, as the message then says) or `queue_timeout` (the compile waited too long for a slot): recompile once, since a crash or a full queue can pass on a busy machine.
- `timeout` (the run hit its budget, `timed_out: true`): do not recompile, since the same budget repeats it. Name the test in your reply and say that `compile_timeout` in the workspace's `.ivy-lsp.yaml` raises the budget at each server's next start: `/mcp` for a compile this session's MCP process runs, a fresh session for one its Language Server runs, the usual route. Both are the user's acts. Then stop at Phase 3.
- `still_computing` (the reply was lost while the engine lives, and the compile may go on): stop at Phase 3 at once. The reply reads `**Recoverable**: false`: no later call is answered from that compile, and a recompile could run beside it. Say in your reply that it may still finish, and that `ivy_status(mode="progress")` lists it.
- `cancelled`: stop at Phase 3 at once.

A second INCOMPLETE on the same test stops refine at Phase 3 too.

#### On a tool failure

A result whose `outcome` reads an ERROR with no branch above is a tool failure: the tool could not compile, and nothing in the model was judged. It never takes the diagnose branch, never counts a Phase 7 attempt, and never reaches Phase 4. Read its `reason`:

- `invalid_argument` or `file_not_found` (the call names a parameter or a value the tool does not take, or a path that does not exist: refine's own mistake): check the test's `relative_path` against the workspace root, correct it or the argument the detail names, and recompile once. A second refused call stops refine at Phase 3.
- `ivy_crashed` (Ivy itself died on a Python exception, which the detail quotes): stop at Phase 3 at once. The fault is Ivy's, not the call's.
- `internal_error` (the server's own fault, no caller's mistake): stop at Phase 3 at once and quote the reply's message.
- `environment_missing` with no diagnostics (Ivy's `ivyc` is not importable by the server's interpreter) or `ivy_install_mismatch` (the server imports Ivy from outside the canonical root): stop at Phase 3 at once, quote the reply's message, and set `next_dispatch_hint` to `triage: <the reason> on <test_file>`. The server's interpreter needs repair, not the model.

**Stopping at Phase 3.** A stop on any branch above ends as Phase 7's "Abandon this file" does: append `progress{kind: "escalation", summary: "Stop <test_file> at Phase 3: <status> <reason>", context: "<what the reply said>"}`, emit `[ivy-refine] Phase 3 INCOMPLETE (<reason>).` or `[ivy-refine] Phase 3 ERROR (<reason>).`, and exit through On Completion, which clears with `outcome="completed"`. The hint is the one its branch names, or `null`.

Only a FAIL `diagnostic_error` takes the diagnose branch below: an error with `source: ivy_check`, a `cpp_compiler` error that is not a missing include, or a missing header beside any other error. An ERROR `staging_failed` never takes it: it takes the staging-failure branch above.

#### On compile FAIL

1. Load `Skill(skill="panther-ivy-plugin:verification-failures")` for the compile-error catalog and counterexample-pattern index.
2. Diagnose the error inline against the catalog (the refiner agent owns this — no separate dispatch is needed because `verification-failures` is preloaded).
3. Go on at Phase 6: classify the failure, then end the run as "When you cannot ask" says there, with the fix you recommend for the compile error in the briefing. The Phase 7 attempt counter counts a fix to a compile error too.

### Phase 4 — Execute

<HARD-GATE>
Do NOT proceed to `ivy_verify` if Phase 3 (Compile) did not return success
on the target file. The one exception is an ERROR `environment_missing`
whose every error diagnostic is a `cpp_compiler` error saying an included
file was not found (Phase 3, "On a missing host header"): it proceeds to
`ivy_verify`.
</HARD-GATE>

Run the compiled test:

```
ivy_verify(relative_path=<test_file>, protocol=<protocol>)
```

#### Verify result is journalled by the tool

`ivy_verify` journals one `verify_result{status, isolate}` per isolate it checked, itself, whenever a workflow is active for the file's protocol: PASS when at least one of the isolate's checks was evaluated and none failed, FAIL (with `reason: check_failed`) when any failed, the run's own status when the run reached no per-isolate verdict (INCOMPLETE when it timed out or died, FAIL with `reason: diagnostic_error` when the model failed to load, ERROR with `reason: invalid_argument` when Ivy refused the isolate and with `reason: ivy_crashed` when Ivy itself crashed) — under the requested isolate, or under the sentinel isolate `*` when the run was un-narrowed — for the requested isolate of a single run, VACUOUS with `reason: empty_scope` when Ivy never entered it and VACUOUS with `reason: no_obligations` when Ivy entered it and found nothing to prove, and no event for any other isolate it merely enumerated. A fan-out's sub-run on an isolate (or an action) with nothing to prove journals no event; its `warnings` say `verify_result not journalled: isolate 'X' holds nothing to prove` (or `… action A of isolate I holds nothing to prove`). Do not append `verify_result` by hand. If the result carries a `warnings` entry beginning `verify_result not journalled:`, read it: it names the reason (no active workflow, no protocol resolved, nothing verified, isolates with no evaluated check, a unit with nothing to prove) and the fix is to set the workflow or the workspace, never to write the event manually.

Still read `check_results.isolate_summary` before reporting a run as clean: one `ivy_verify` run covers many isolates, and this project has already paid once for treating library isolates passing, with the protocol isolate itself unchecked, as a protocol-level result. The journal records what was checked, not what you meant to check.

#### G4 is owed

An `ivy_verify` that reads PASS, FAIL or VACUOUS makes G4 owed: a hook records it, and the loop votes on it when you return. Go on to your natural end, append no gate row, set `gate_status` to `"OWED"` and name G4 and the file in `claim`. A dispatch that carries a held G4's dissent starts at Phase 6, with the dissent as its hypothesis.

The load-bearing purpose of G4 is to catch **false `SOUND`** — an `ivy_verify` reply reading `**Outcome**: PASS` when the proof obligation collapsed via unsound `assume`, trusted-isolate leakage, or solver wall-timeout masqueraded as pass (catalog `#401`, `#402`, `#403`, `#404`). What the critics audit: `references/failure-diagnosis.md` § "G4 verification gate".

For an end-to-end walkthrough of one verify cycle (compile → FAIL with counterexample → inline counterexample interpretation → fix → re-verify → SOUND → completion-gate) showing the verbatim `ivy_verify` reply, the catalog-`#410` application, and the unified diff, Read `references/worked-example-quic-handshake.md`.

#### On PASS

1. Update phase to `"4"`, Phase 4 being finished, via `ivy_workflow_state(action="set", workflow="refine", phase="4", protocol="<protocol>")`.
2. Report in the §8 terminal-state format from `.claude/rules/journaling-contract.md`: `[ivy-refine] Phase 4 PASS (G4 owed).`
3. Propose one next step in `next_dispatch_hint`: `review: coverage and quality of <test_file>` when the dispatch speaks of coverage or quality, `experiment: run <test_file> against an implementation` when the model is ready for one, or `null` when the dispatch asked for this verification alone. The loop shows it, and the user takes it or not.

Then proceed to completion, which clears the active-workflow flag with `outcome="completed"`.

#### Knowledge Gate: Post-Execution

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: verification pass/fail patterns and what drove the outcome. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

#### On FAIL

Move to Phase 6. Update phase to `"4"` via `ivy_workflow_state(action="set", workflow="refine", phase="4", protocol="<protocol>")`.

#### On a verify that gives no verdict

A result whose `outcome` reads INCOMPLETE or ERROR is no verdict on the model: it never takes the diagnose branch, never counts a Phase 7 attempt, and owes no G4. Read its `reason`, as in Phase 3:

- `aborted` or `queue_timeout`: verify once more. When an `aborted` reply says that the Ivy engine ended, no run is left to come back to, so do not look for it in `ivy_status(mode="progress")`: the second call runs from the start.
- `invalid_argument`, `file_not_found` or `unknown_action`: correct the argument the detail names (for `unknown_action` the name given as `action`, which Ivy does not export), or the path, and verify once more.
- `timeout`: verify once more with a larger `timeout`, since the same one repeats the cut. The tool refuses one above its own budget, and the reply names that budget.
- `still_computing` (the reply was lost, and the run may go on): a reply that reads `**Recoverable**: false` stops refine at once. Else make the same call again. When that reply is lost too, ask `ivy_status(mode="progress")` and find this call's rows (`ivy_verify`, the same file and `isolate`). One of them in flight, or the last one `done`: make the same call once more, and stop if it gives no verdict either. Otherwise stop, and say in your reply what the table showed, or that no table came.
- `environment_missing` or `ivy_install_mismatch`: stop at once, with the hint `triage: <the reason> on <test_file>`.
- `ivy_crashed`, `internal_error`, `cancelled` or any other reason: stop at once, and quote the detail.

A second result without a verdict on the same test stops refine too, with the hint its reason names, a first lost reply included. Only when both replies were lost is the call looked into first, as above: the second reads `still_computing` with `**Recoverable**: true`, and the first read so too, or said that the Ivy engine ended. A stop ends as "Stopping at Phase 3" says, with Phase 4 in the escalation row and the line: `[ivy-refine] Phase 4 INCOMPLETE (<reason>).` or `[ivy-refine] Phase 4 ERROR (<reason>).`. A cut run may already list a failed check: name it in your reply. The flag keeps phase `"3"`: Phase 4 did not finish.

#### On VACUOUS

The run finished and proved nothing of what it was asked: `empty_scope` (Ivy never entered the isolate) or `no_obligations` (it found nothing to prove). It is no pass, and it takes no diagnose branch. Update phase to `"4"` via `ivy_workflow_state(action="set", workflow="refine", phase="4", protocol="<protocol>")`, report `[ivy-refine] Phase 4 VACUOUS (G4 owed).`, and say in `claim` which isolate or file that is and whether it should hold properties. Then go to On Completion; the hint is `null`.

### Phase 6 — Diagnose

#### Structural fixes

If a fix is structural (a layer is wrong or missing) rather than a patch, do not request a patch: clear the active-workflow flag, end on the terminal-state line, and set `next_dispatch_hint` to `build: <layer> needs a structural fix`, with the reason in the reply. The loop dispatches the builder at its normal authoring entry. Unless your dispatch carries the user's choice of a structural fix, this exit is not yours: follow "When you cannot ask" below, which puts the structural fix in your briefing and ends with `next_dispatch_hint` `null`.

#### Counterexample interpretation (inline)

When `ivy_verify` returns FAIL with a counterexample, the refiner agent interprets it inline — `verification-failures` is preloaded at agent spawn. There is no separate diagnostic-agent dispatch:

1. Load the catalog: `Skill(skill="panther-ivy-plugin:verification-failures")` for the numbered counterexample-pattern index, debugging methodology, and claim-resolution gate.
2. Walk the counterexample trace step-by-step, mapping each step to a catalog pattern (e.g., `#410` missing-guard, `#420` invariant-induction-gap, `#430` array-bounds-state-coupling).
3. For structural / include-graph concerns, run `ivy_diagnostics(mode="structural")`. When that does not settle them, end the run with the hint `review: audit the structure of <file>`: the loop dispatches the reviewer, then the refiner again with its findings.
4. Cite the catalog pattern by number in the diagnosis you write into your reply. Catalog pattern numbers are referenced verbatim from `verification-failures`; do not coin new numbers locally.

#### When patterns disagree

When the interpretation is ambiguous (multiple catalog patterns plausible, or the trace does not cleanly match any single pattern), write each reading into the briefing with the evidence that would tell them apart, and offer an exploration: `ask the user: explore the cause of <failure> with three agents?` takes the place of the `null` hint below. The loop dispatches you again at this phase, with the findings in `prior_findings` when the user said yes.

#### Classify the failure

Classify into one of three categories:

- **Invariant violation** — a property that should hold does not. The counterexample trace shows a reachable state where an invariant or `require` is falsified.
- **Type error** — type mismatch, missing type interpretation, or unresolved type in the model.
- **Structural issue** — include path problems, missing modules, circular dependencies, unresolved symbols.

#### When you cannot ask

The refiner agent holds no `AskUserQuestion`, so no question of yours reaches the user, and an answer would never come. Taking the first option of the Phase 7 briefing yourself would act on a fix nobody chose. Unless your dispatch carries the fix the user chose, report and stop, on every route into this phase: a FAIL, an UNSOUND verdict or an ABSTAIN. Write your diagnosis and the Situation Briefing — Fix Strategy into your reply, with the fix you recommend as its first option, a structural fix included, and apply and request no fix. Update phase to `"6"` via `ivy_workflow_state(action="set", workflow="refine", phase="6", protocol="<protocol>")`, clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, end on the terminal-state line with the verdict that brought you here, and set `next_dispatch_hint` to `null`, or to the exploration offered above. Do not wait. The loop relays your briefing, and the user picks the fix.

When your dispatch carries the fix the user chose from that briefing, resume at Phase 7 and run it as written: Step 1 counts the attempt, and Step 2 requests the fix.

### Phase 7 — Fix loop (attempt-counter accountability)

<HARD-GATE>
Entry to the fix loop is gated by the attempt-counter cap. Before any fix is
requested from the builder, evaluate the gate (Step 1 below). If the cap has
fired, return the question Step 1 names and DO NOT request the fix.
</HARD-GATE>

#### Situation Briefing — Fix Strategy

Phase 6 writes this **Situation Briefing** (a structured pre-action context dump) into the reply:

- **What happened:** Summarize the diagnosis: failure classification, root cause hypothesis, catalog pattern cited.
- **Options**, the one you recommend first:
  - "Apply the recommended fix from the diagnosis" (describe the specific fix)
  - "Try a different fix approach" (when a second pattern is plausible, name its fix)
  - "Fix it manually — I'll handle this"
  - "Abandon this test and move on"

#### Step 1: Attempt-counter gate evaluation

1. Compute the attempt key as the test file path relative to the protocol directory.
2. Read the journal (`ivy_workflow_state(action="get_journal", last_n=200)`), walk backward to the most recent `progress{kind: "override_attempt_cap", key: <same>}` entry (`override_idx`), then count `progress{kind: "fix_attempt", key: <same>}` entries after `override_idx`.
3. If `count >= 3`, DO NOT request the fix. End the run (§ Terminal state) with the hint `ask the user: keep trying <test_file>, abandon it, or rethink the structure?` and the attempts so far in `claim`. The dispatch that brings the answer does this first:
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

The cap value (3) is documented inline; raise it only via the `override_attempt_cap` progress event so the change is journal-visible. A G4 ABSTAIN (inconclusive: on the user's fix, start at Phase 6 with its dissent as the hypothesis): see `references/failure-diagnosis.md` Steps 1–2.

#### Step 2: Apply the fix

**The builder applies it.** The refiner agent is read-only on specification files (`disallowedTools: ["Edit","Write"]`) by design: the refiner diagnoses, the builder edits. Do not attempt an Edit — it will be refused. You reach this step only when your dispatch carries the fix the user chose (Phase 6, "When you cannot ask"). Then:

1. Compose the rewrite request in your reply: the file, the line, and the concrete change to make — not just the symptom. A request the builder cannot act on without re-deriving the diagnosis wastes the round trip.
2. Set `next_dispatch_hint` to `build: apply the fix at <file>:<line>`.
3. Clear active-workflow per the terminal HARD-GATE (`.claude/rules/journaling-contract.md` §5) and END TURN.

The loop dispatches the builder with the request and then the refiner again, in the same turn, and refine resumes at Step 3. Each round trip costs two dispatches, so batch the whole diagnosed fix into one request rather than one per line.

`NO_FIX_WITHOUT_VERIFY` binds: no claim of resolution without a fresh `ivy_verify` / `ivy_compile` result on the edited spec.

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
  verdict [shape=diamond, label="Outcome?\n(G4 is owed)"];
  iut_proposal [shape=box, label="propose one\nnext step"];
  diag [shape=box, label="Phase 6\nDiagnose\n(inline catexp)"];
  fix [shape=box, label="Phase 7\nFix\n(attempt-counter)"];
  cap [shape=diamond, label="attempts >= 3?"];
  done [shape=doublecircle];
  start -> preflight -> test_sel -> compile -> exec -> verdict;
  compile -> diag [label="FAIL"];
  compile -> done [label="did not finish /\ntool failure:\nstop"];
  verdict -> iut_proposal [label="PASS"];
  verdict -> diag [label="FAIL"];
  verdict -> done [label="VACUOUS, or\nno verdict:\nstop"];
  iut_proposal -> done [label="hint in reply"];
  diag -> done [label="cannot ask:\nbriefing in reply\nhint null"];
  diag -> fix [label="the fix the\nuser chose"];
  fix -> cap;
  cap -> done [label="cap fired\nreturn the question"];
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

- **Progress**: After completing a meaningful sub-step (e.g., compile success, verify result, fix attempt N), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

- **Fix attempts**: Every Phase 7 fix-apply increments the attempt counter via:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "fix_attempt", "key": "<file>", "attempt": <int>}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying attempt counters and gate verdicts.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`. If the run proposes another workflow next (the next step you propose on a Phase 4 PASS, or the fix the user chose needs the builder), it is named in `next_dispatch_hint` and the loop dispatches it; otherwise the hint is `null`.

## Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit `[ivy-refine] {phase} {verdict}.` → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. The per-refine specifics:

<HARD-GATE>
The terminal state of refine is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `experiment: run <test_file> against an implementation` (Phase 4 PASS, the model is ready for a real implementation).
- `review: coverage and quality of <test_file>` (Phase 4 PASS, the dispatch speaks of coverage or quality).
- `build: apply the fix at <file>:<line>`, with the rewrite request in the reply. Inside the read-only refiner agent this is the Phase 7 exit when the dispatch carries the fix the user chose; the loop dispatches the refiner again after the builder's edit.
- `build: <layer> needs a structural fix` (diagnosis surfaced a structural fix, and the user chose it).
- `ask the user: rebuild the index for <test_file>?` (Phase 3 stopped on a staging failure whose cause repeated; on a yes the main conversation rebuilds the index, then dispatches the refiner again at Phase 3).
- `triage: <the reason> on <test_file>` (Phase 3 or 4 stopped on a tool failure of the server's interpreter: Ivy not importable, or an install mismatch).
- `triage: <what the probe said>` (Phase 1, the stack-health probe failed, or a tool failed twice).
- `review: audit the structure of <file>` (Phase 6, a structural concern the reviewer must settle).
- `build: write a test for <what is to be tested>` (Phase 2, the test asked for does not exist).
- `ask the user: which protocol?` (Phase 1), or `ask the user: keep trying <test_file>, abandon it, or rethink the structure?` (Phase 7, the attempt cap fired).
- `ask the user: explore the cause of <failure> with three agents?` (Phase 6, the patterns disagree).
- `ask the user: <the question>` (a choice about the protocol only the user can settle: § Journal Requirements).
- `null` (nothing more asked, or the refiner could not ask and wrote its diagnosis and fix strategy into the reply: Phase 6, "When you cannot ask"; or Phase 3 or 4 stopped on a branch that names no hint; or a VACUOUS verify).

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `experiment-ops`, `review-ops`,
`triage-ops`) directly from refine. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends.
</HARD-GATE>

## Failure recovery

For MCP tools (`ivy_compile`, `ivy_verify`, `ivy_workspace`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, end the run with the `triage:` hint of § Terminal state. Note: `ivy_verify` is NOT auto-retried by the read-only retry hook (not idempotent).

## Integration

- **Called by:** orchestrator on refine dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "verify this", "check my spec", "diagnose this counterexample"; after build's layers are written, and after an experiment whose trace points at the spec (the loop dispatches both).
- **Single-shot alternative:** call `ivy_verify` directly for a one-off verification without workflow state; see `commands/README.md` for the four commands that do exist.
- **Proposes next:** `experiment` (post-PASS IUT validation), `review` (post-PASS coverage / quality follow-up), `build` (a diagnosed fix, or a structural one), `triage` (a failed probe).
- **Knowledge skills loaded:** `verification-failures` (Phase 3 compile-error catalog, Phase 6 counterexample interpretation, claim-resolution gate), `ivy-toolkit` (tool selection).
- **Inline patterns:** Situation Briefing (Phase 7 fix strategy, written into the reply). A candidate learning is recorded at the Knowledge Gates in Phase 4 and Phase 7. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`.
- **Failure-recovery contract:** `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_FIX_WITHOUT_VERIFY`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).

## References

- `references/glossary.md` — Calibrated definitions of `SOUND`, `ABSTAIN`, MPE, iron law, knowledge gate.
- `references/failure-diagnosis.md` — Phase 6 diagnosis procedure, attempt-counter recovery protocol, what the G4 critics audit.
- `references/worked-example-quic-handshake.md` — End-to-end refine cycle walkthrough (compile → FAIL → counterexample interpretation → fix → re-verify → SOUND).

<!-- Restored inline 2026-09-09: this table lived in .claude/rules/*-anti-patterns.md,
     whose `paths:` glob was documented as auto-loading on skill entry. Measured: `paths:`
     globs fire on Read, never on Skill() invocation, so it never loaded. The skill body is
     the delivery mechanism that is proven to work. -->

## Red Flags — Refine

| Thought | Reality |
|---|---|
| "ivy_verify returned PASS, we're done" | PASS alone is necessary but not sufficient — whitelisted `assume`, trusted-isolate leak, or solver wall-timeout masquerade can produce a false one. The loop's G4 vote comes before the pass is relayed, so the reply says `OWED`. |
| "I can fix the failure without re-verifying" | `NO_FIX_WITHOUT_VERIFY`: every fix loops back through Phase 3 (compile) and Phase 4 (verify). No claim of resolution without fresh tool output. |
| "Three failed attempts, one more should do it" | Phase 7 caps fix attempts at 3 per test file. Above the cap, return the question Phase 7 names — do not silently retry. The cap is journaled via `progress{kind: fix_attempt}` for cross-session accountability. |
| "STALENESS_RULE doesn't apply, I just edited one file" | A tool result is stale if any file in the include closure changed since the result's timestamp. Re-run before claiming PASS, transitioning phases, or proposing a concrete patch. |
| "I'll inline-Edit the .ivy file from inside the refiner agent" | The refiner agent has `disallowedTools: ["Edit","Write"]`. Put the rewrite request in the reply, and name `build` in `next_dispatch_hint` only when the dispatch carries the fix the user chose; otherwise the hint is `null` (Phase 6, "When you cannot ask"). The loop dispatches the builder. |
| "WARNING/INFO findings can be ignored" | They surface in the resolution lifecycle. Name each in the reply with its fix, or return the question whether to defer it: only the user defers, and the site then carries one `# DEFERRED t-<ticket id>` line naming the work ticket. Do not silently skip. |
