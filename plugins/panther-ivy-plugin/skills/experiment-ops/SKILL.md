---
name: experiment-ops
description: "Operating procedure preloaded into the ivy-experimenter-agent at spawn. Use when the ivy orchestrator dispatches the experimenter agent for IUT execution + 9-step trace analysis (NCT phase 10). Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Experiment Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-experimenter-agent`. Configures and runs an IUT experiment (compiled Ivy test against a real implementation), collects logs/pcap/qlog, and applies the 9-step trace analysis. The orchestrator dispatches this agent; this body teaches the agent how to operate. Formal verification (compile → ivy_verify → diagnose → fix) is OUT of scope: when trace analysis attributes a failure to a spec bug, this skill proposes refine in its reply and the loop dispatches it.

Read `references/iut-output-analysis.md` once for the full 9-step trace-analysis procedure. The definition of "iron law" is in `skills/refine-ops/references/glossary.md`, which is written plugin-wide despite where it lives.

Gate-verdict semantics (`SOUND` / `UNSOUND` / `ABSTAIN`) arrive **with each gate's dispatch directive**, inlined by the hook that fires it. `.claude/rules/gate-verdicts.md` is the maintainer reference and does **not** auto-load here: a `paths:` glob fires on a Read of a matching file, never on `Skill()`.

## Phases

### Phase 0 — Plan-mode option framings

The loop offers these when it authors a plan. You ask none of them:

- "Draft a plan for the IUT experiment we want to run"
- "Draft a plan to investigate this trace failure"
- "Clarify which IUT to run against"
- "Learn the 9-step trace analysis procedure first"

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="<protocol>")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="experiment", phase="0", protocol="<protocol>")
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

#### Step 1: Stack + experiment health check

Run a read-only stack-health probe via `ivy_status()`, and confirm the protocol's experiment-config directory is populated:

```
ivy_status()
ls experiment-config/protocols/<protocol>/   # (via Bash) — confirm at least one *.yaml exists
```

If the probe is clean, proceed. If it fails, end the run: clear the flag, end on the terminal-state line, and set `next_dispatch_hint` to `triage: <what the probe said>`. The loop dispatches triage, then the experimenter again.

#### Step 2: Detect target protocol + active test

Resolve protocol from `IVY_WORKSPACE_ROOT` / `ivy_workspace(action="get")` / `protocol-testing/` scan. Resolve the test from the dispatch context (`target_files` field on the agent dispatch) or, if it names none, end the run (§ Terminal state) with the hint `ask the user: which test?` and the candidates from `protocol-testing/{protocol}/{protocol}_tests/` in the reply.

#### Step 3: Update state

Update phase to `"1"` via `ivy_workflow_state(action="set", workflow="experiment", phase="1", protocol="<protocol>")`.

### Phase 2 — IUT selection

#### Step 1: Scan available IUTs

List `panther/plugins/services/iut/{protocol}/` for available IUT plugin directories.

#### Step 2: Take the IUT

Run against the IUT the dispatch names. When it names none, take the only one Step 1 found, or, when there are several, end the run with the hint `ask the user: which implementation, <the IUTs found>?`, the one you recommend first. Name in the reply the IUT, the test and any prior run of the pair in the journal.

#### Step 3: Update state

Update phase to `"2"` via `ivy_workflow_state(action="set", workflow="experiment", phase="2", protocol="<protocol>")`.

### Phase 3 — Configure experiment

If an `experiment-config/protocols/<protocol>/<config>.yaml` already covers the selected test + IUT, reuse it. Otherwise, generate one from a template:

- For NCT: copy `experiment-config/base/experiment_config_example_minimal.yaml` and substitute the test/IUT pair.
- For NACT (apt): use the apt-attack-patterns template (`Skill(skill="panther-ivy-plugin:apt-attack-patterns")`).
- For NSCT: use the Shadow-NS template (`skills/methodology/references/nsct-experiment-template.md`).

Update phase to `"3"` via `ivy_workflow_state(action="set", workflow="experiment", phase="3", protocol="<protocol>")`.

### Phase 4 — Execute IUT

<HARD-GATE>
`ivy_iut_test` is the one path for an IUT run. Do NOT execute Ivy binaries directly, and start no
run from Bash.
</HARD-GATE>

```
ivy_iut_test(protocol=<detected>, test_name=<from Phase 1>, iut_name=<selected>, config_path=<from Phase 3>)
```

A long run also passes `timeout`, in seconds (120 by default). The tool refuses a value above its budget (360 by default); a longer run needs a raised `tool_timeouts.ivy_iut_test` in `.ivy-lsp.yaml`, so say so in `claim`.

After the run completes, capture the `output_dir` (under `outputs/<date>/<experiment_id>/`) — it is the input to Phase 5 trace analysis.

Update phase to `"4"` via `ivy_workflow_state(action="set", workflow="experiment", phase="4", protocol="<protocol>")`.

### Phase 5 — Collect outputs

Read the experiment outputs in fixed order (per `references/iut-output-analysis.md` § "G5 Trace Analysis Gate" read order):

1. `analysis/ivy_tester_results.json` — structured tester verdict
2. compile log (`logs/compile.log` or equivalent)
3. tester log (Ivy-side stdout/stderr)
4. IUT log (e.g. `picoquic_server.log`, `frr.log`)
5. pcap (`network/dump.pcap`) — wire-level cross-validation

Note `output_dir` and the full read order — they are the evidence base the G5 critics evaluate.

Update phase to `"5"` via `ivy_workflow_state(action="set", workflow="experiment", phase="5", protocol="<protocol>")`.

### Phase 6 — 9-step trace analysis

Apply the 9-step IUT analysis procedure from `references/iut-output-analysis.md`:

1. Parse Ivy assertions (the test's expected protocol behaviour)
2. Parse Ivy stderr for crashes / deser_err / unexpected events
3. Check IUT logs for application-side errors
4. Cross-reference Ivy events with pcap via `tshark` (catalog `#501`); after a run that reports no violation, also make the wire validation of that reference
5. Distinguish IUT bug vs model bug (catalog `#505`)
6. Classify the failure type (compliance violation / IUT crash / tester crash / a run that did not test the IUT)
7. Identify the responsible RFC section / Ivy isolate
8. Propose a fix location (in IUT or in Ivy spec)
9. Decide what to propose next (refine for a spec bug, or surface as an IUT finding)

#### G5 is owed

An `ivy_iut_test` that left an output directory makes G5 owed: a hook records it, and the loop votes on it when you return. Classify the run and record its `iut_result` without waiting for the vote, append no gate row, set `gate_status` to `"OWED"` and name G5 and the output directory in `claim`. A dispatch that carries a held G5's dissent analyses that run again from Phase 5, with the dissent as evidence, and records a fresh `iut_result`.

Primary G5 checks: `#501` (Ivy trace claims event, pcap shows nothing) and `#505` (model bug misattributed to IUT). Full read order, catalog-slice, and discipline contract: `references/iut-output-analysis.md` § "G5 Trace Analysis Gate".

#### Classify the outcome

The experimenter classifies:

- **NO_VIOLATION_FOUND** — Test ran, IUT behaved compliantly, no findings.
- **NON_COMPLIANT** — IUT violated a normative requirement; surface the IUT finding to the user with RFC citation + evidence path.
- **TESTER_CRASH** — Ivy-side issue (deser_err, unhandled message variant). Propose refine (Phase 7).
- **IUT_CRASH** — IUT exited unexpectedly. Surface as IUT bug; do NOT classify as compliance failure.
- **INCONCLUSIVE**: The run did not test the IUT, and no violation or crash was seen first: for example the tester was cut off or printed nothing, it stopped on its own failed generator guard, or it finished without exercising the behaviour under test. PANTHER's grade names the cause; the last case is judged from the trace, even when PANTHER graded the test's own failed final check NON_COMPLIANT. A G5 ABSTAIN is not this class: it leaves the trace review unresolved, and says nothing about whether the run tested the IUT.
- **SPEC_BUG** — Trace analysis attributes the failure to the Ivy spec, not the IUT. Propose refine (Phase 7). A run that did not test the IUT is INCONCLUSIVE, even when the spec is the cause.

#### Record the IUT result

Immediately after classifying — for **every** run, not only violations — record the outcome so `PROJECT.md`'s `last_iut_run` field stays current:

```
ivy_workflow_state(action="append_journal", protocol="<protocol>",
  event_type="iut_result",
  state='{"iut": "<selected IUT name>", "verdict": "<classification>"}')
```

`verdict` is the classification from above. The closed `iut_result.verdict` enum (`.claude/rules/journaling-contract.md` §3) is `NO_VIOLATION_FOUND` / `NON_COMPLIANT` / `TESTER_CRASH` / `IUT_CRASH` / `INCONCLUSIVE` — the five classifications above that describe the IUT run's own outcome. `SPEC_BUG` is a routing classification (which workflow the failure attributes to), not a member of that enum: appending it is harmless — the journal write still succeeds — but `render-project-md.py`'s `VALID_IUT_VERDICT` membership check will not populate `last_iut_run` from it, consistent with SPEC_BUG being a proposal for refine rather than an IUT-side verdict.

Once the IUT result is recorded, update phase to `"6"` via `ivy_workflow_state(action="set", workflow="experiment", phase="6", protocol="<protocol>")`.

### Phase 7 — Report and propose

- **NO_VIOLATION_FOUND / NON_COMPLIANT / IUT_CRASH:** Surface the verdict + evidence to the user; propose one next step in `next_dispatch_hint`, `experiment: run <test> against <another IUT>` or `review: coverage and quality of <test>`, or `null` when the dispatch asked for this run alone. Then end through Close Phase 7 below.
- **TESTER_CRASH / SPEC_BUG:** End through Close Phase 7 below, with `next_dispatch_hint` set to `refine: diagnose from the trace at <output_dir>`. The loop dispatches the refiner with the trace evidence in `prior_findings`.
- **INCONCLUSIVE:** Say why the run did not test the IUT, and claim nothing about the IUT. End through Close Phase 7 below, with `next_dispatch_hint` set to `ask the user: repair the test model, run again with more time, or stop?`, the same text whatever the cause, and with the cause and the three choices in `claim`. In `claim`, put the choice that fits the cause first: more time only when PANTHER says the tester was still running, the repair otherwise. Say there that this is a routing question, and that a repair goes to the refiner and more time to the experimenter. The loop asks.

#### Knowledge Gate: post-experiment

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: non-obvious IUT findings, IUT-bug-vs-spec-bug distinguishers, and any new patterns for the verification-failures or apt-attack-patterns catalogs. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

#### Close Phase 7

Every branch ends here, once the Knowledge Gate is done, in this order (`.claude/rules/journaling-contract.md` §5):

1. Update phase to `"7"`, Phase 7 being finished, via `ivy_workflow_state(action="set", workflow="experiment", phase="7", protocol="<protocol>")`.
2. Clear the flag through § On Completion: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`.
3. Emit the terminal-state line, `[ivy-experiment] Phase 7 PASS (G5 owed).` (§ Terminal state).

## Process Flow

```dot
digraph experiment_ops {
  start [shape=doublecircle];
  preflight [shape=box, label="Phase 1\nPreflight"];
  iut_sel [shape=box, label="Phase 2\nIUT selection"];
  configure [shape=box, label="Phase 3\nConfigure experiment"];
  exec [shape=box, label="Phase 4\nivy_iut_test"];
  collect [shape=box, label="Phase 5\nCollect outputs\n(fixed read order)"];
  analyze [shape=box, label="Phase 6\n9-step trace analysis\n(G5 is owed)"];
  classify [shape=diamond, label="classification?"];
  refine_proposal [shape=box, label="propose refine\non SPEC_BUG / TESTER_CRASH"];
  report [shape=box, label="Phase 7\nReport and propose"];
  done [shape=doublecircle];
  start -> preflight -> iut_sel -> configure -> exec -> collect -> analyze -> classify;
  classify -> refine_proposal [label="SPEC_BUG /\nTESTER_CRASH"];
  classify -> report [label="NO_VIOLATION /\nNON_COMPLIANT /\nIUT_CRASH /\nINCONCLUSIVE"];
  refine_proposal -> done [label="the loop dispatches"];
  report -> done;
}
```

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.

- **Progress**: After completing a meaningful sub-step (e.g., IUT run completed, classification), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying gate verdicts.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, the step after Phase 7's `"7"` (§ Close Phase 7); a dispatch that stops earlier clears at the last phase it recorded. The clear records `workflow_ended {completed}` itself. If the run proposes another workflow next (a spec bug for refine, a coverage review, or a run against another implementation), it is named in `next_dispatch_hint` and the loop dispatches it; after a run that did not test the IUT, the hint is the question to the user (Phase 7); otherwise the hint is `null`.

## Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit the terminal-state line → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. After a full run the line is `[ivy-experiment] Phase 7 PASS (G5 owed).`: PASS says the run and its trace analysis finished, the parentheses name the vote still to come, and the run's classification (`NO_VIOLATION_FOUND`, `NON_COMPLIANT`, …) goes in the reply's `claim`, not on the line. The line names the phase the state row reads, so a dispatch that stopped earlier names the last phase it recorded: `[ivy-experiment] Phase <n> INCOMPLETE (<why>).` The per-experiment specifics:

<HARD-GATE>
The terminal state of experiment is the active-workflow flag cleared, the terminal-state
line emitted, and `next_dispatch_hint` set to one of:
- `refine: diagnose from the trace at <output_dir>` (Phase 6 attributed the failure to the spec or the tester).
- `ask the user: repair the test model, run again with more time, or stop?` (Phase 7, the run did not test the IUT).
- `review: coverage and quality of <test>` or `experiment: run <test> against <another IUT>` (Phase 7, a next step you propose after a run that tested the IUT).
- `ask the user: which test?` (Phase 1) or `ask the user: which implementation, <the IUTs found>?` (Phase 2).
- `ask the user: <the question>` (a choice about the protocol only the user can settle: § Journal Requirements).
- `triage: <what the probe said>` (Phase 1, the stack-health probe failed, or a tool failed twice).
- `null` (nothing more asked; typical on NO_VIOLATION_FOUND).

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `refine-ops`, `review-ops`,
`triage-ops`) directly from experiment. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends.
</HARD-GATE>

## Failure recovery

For MCP tools (`ivy_iut_test`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, end the run with the `triage:` hint of § Terminal state. Note: `ivy_iut_test` is NOT auto-retried by the read-only retry hook (not idempotent).

## Integration

- **Called by:** orchestrator on experiment dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "run this against picoquic", "check the IUT trace", "analyse the last experiment"; after a refine pass when the user picks "Run against a real implementation" (the loop dispatches).
- **Shortcut command alternative:** `/nct-iut-test` for a single-shot experiment without workflow state; see `commands/README.md`.
- **Proposes next:** `refine` (classification SPEC_BUG / TESTER_CRASH), `review` (post-experiment coverage / quality follow-up), `triage` (a failed probe), or the user's choice after a run that did not test the IUT.
- **Knowledge skills loaded:** `apt-attack-patterns` (NACT classification), `ivy-toolkit` (tool selection).
- **Inline patterns:** A candidate learning is recorded at the Knowledge Gate after Phase 7. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`. Outputs land at `outputs/<experiment_date>/<experiment_id>/`.
- **Failure-recovery contract:** `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.

## References

- `references/iut-output-analysis.md` — Phase 5/6 9-step IUT failure analysis (assertions → stderr → IUT logs → pcap), error-code reference, G5 trace-analysis gate read order.

<!-- Restored inline 2026-09-09: this table lived in .claude/rules/*-anti-patterns.md,
     whose `paths:` glob was documented as auto-loading on skill entry. Measured: `paths:`
     globs fire on Read, never on Skill() invocation, so it never loaded. The skill body is
     the delivery mechanism that is proven to work. -->

## Red Flags — Experiment

| Thought | Reality |
|---|---|
| "The IUT trace matches the Ivy log, skip pcap" | Ivy log events do not guarantee wire transmission. Always cross-validate via pcap (G5 catalog `#501`). |
| "This counterexample is a model bug, not the IUT" | Say which trace evidence tells an IUT bug from a model bug (`#505`) before you classify. The G5 critics check the same question on the run alone. |
| "I'll just run ivyc directly to compile the test" | Per `feedback_never_run_ivyc_directly`: always use `ivy_compile` MCP (or `ivy_iut_test` for a full experiment). The CLI lacks staging and include setup. |
| "I'll execute the Ivy binary directly" | Never execute Ivy binaries directly. Use `ivy_iut_test`: a run it did not make has no recorded result and no G5 review. |
| "Tester passed, that's all the analysis I need" | Per `feedback_always_analyze_iut_logs`: run the 9-step analysis (assertions, stderr, IUT logs, pcap) after every IUT run, even on PASS. The verdict by itself is not sufficient. |
| "I'll classify TESTER_CRASH as IUT_CRASH since the symptom looks similar" | Catalog `#505`: misattributing tester crashes to IUT bugs corrupts the bug-finder reputation. Before you classify, cite the lines that tell the two apart: the tester's log ends on its own error (a `deser_err`, an unhandled variant), or the IUT's log shows that the IUT went down. |
| "STALENESS_RULE doesn't apply to IUT runs" | If the spec or IUT was rebuilt since the last run, the result is stale. Re-run before reporting a verdict. |
