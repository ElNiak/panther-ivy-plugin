---
name: experiment-ops
description: "Operating procedure preloaded into the ivy-experimenter-agent at spawn. Use when the ivy orchestrator dispatches the experimenter agent for IUT execution + 9-step trace analysis (NCT phase 10). Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Experiment Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-experimenter-agent`. Configures and runs an IUT experiment (compiled Ivy test against a real implementation), collects logs/pcap/qlog, and applies the 9-step trace analysis with the G5 trace-analysis gate inline. The orchestrator dispatches this agent; this body teaches the agent how to operate. Formal verification (compile → ivy_verify → diagnose → fix) is OUT of scope: when trace analysis attributes a failure to a spec bug, this skill proposes refine in its reply and the loop dispatches it.

Read `references/iut-output-analysis.md` once for the full 9-step trace-analysis procedure. The definitions of MPE and "iron law" are in `skills/refine-ops/references/glossary.md`, which is written plugin-wide despite where it lives.

Gate-verdict semantics (`SOUND` / `UNSOUND` / `ABSTAIN`) arrive **with each gate's dispatch directive**, inlined by the hook that fires it. `.claude/rules/gate-verdicts.md` is the maintainer reference and does **not** auto-load here: a `paths:` glob fires on a Read of a matching file, never on `Skill()`.

## Phases

### Phase 0 — Plan-mode option framings

`AskUserQuestion` options:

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

Run a read-only stack-health probe via `ivy_status()`. If it fails, dispatch `ivy-triage-agent` for repair before continuing. Confirm the protocol's experiment-config directory is populated:

```
ivy_status()
ls experiment-config/protocols/<protocol>/   # (via Bash) — confirm at least one *.yaml exists
```

`active-workflow` stays on `experiment` at its current phase throughout. If the probe is clean, proceed. On failure, dispatch the triage agent for full repair; when it returns, continue at the current phase.

#### Step 2: Detect target protocol + active test

Resolve protocol from `IVY_WORKSPACE_ROOT` / `ivy_workspace(action="get")` / `protocol-testing/` scan. Resolve the test from the dispatch context (`target_files` field on the agent dispatch) or, if absent, ask the user via `AskUserQuestion` to pick from `protocol-testing/{protocol}/{protocol}_tests/`.

#### Step 3: Update state

Update phase to `"1"` via `ivy_workflow_state(action="set", workflow="experiment", phase="1", protocol="<protocol>")`.

### Phase 2 — IUT selection

#### Step 1: Scan available IUTs

List `panther/plugins/services/iut/{protocol}/` for available IUT plugin directories. Group as numbered options.

#### Step 2: Present options via `AskUserQuestion`

Offer the user the numbered IUTs found in Step 1. If only one IUT exists, suggest it directly and ask for confirmation. Per `feedback_use_panther_run`, prefer `panther run` for long-form experiments; `ivy_iut_test` is the MCP shortcut for shorter ones.

#### Situation Briefing — IUT Selection Confirmation

Apply the **Situation Briefing** pattern as the gate checkpoint (do not proceed without explicit confirmation):

- **What happened:** Summarize which IUT(s) were found / selected, the test selected in Phase 1, and any prior runs from the journal.
- **Options:** "Run with selected IUT" / "Pick a different IUT" / "Generate experiment config first" / "Abandon"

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
Per `feedback_use_panther_run`, prefer `panther run` for any experiment that
may exceed 30 seconds. Do NOT execute Ivy binaries directly — always
through `panther run` or `ivy_iut_test`. Per `feedback_monitor_background_panther`,
spawn a Monitor or background subagent on any panther run that may exceed
60 seconds.
</HARD-GATE>

Two execution paths:

**Short-form (likely < 30 s):** use `ivy_iut_test`:
```
ivy_iut_test(protocol=<detected>, test_name=<from Phase 1>, iut_name=<selected>)
```

**Long-form (anything else):** use `Bash` with `panther run`, optionally backgrounded:
```
panther run --config experiment-config/protocols/<protocol>/<config>.yaml
```

In both paths, after the run completes, capture the `output_dir` (under `outputs/<date>/<experiment_id>/`) — it is the input to Phase 5 trace analysis.

### Phase 5 — Collect outputs

Read the experiment outputs in fixed order (per `references/iut-output-analysis.md` § "G5 Trace Analysis Gate" read order):

1. `analysis/ivy_tester_results.json` — structured tester verdict
2. compile log (`logs/compile.log` or equivalent)
3. tester log (Ivy-side stdout/stderr)
4. IUT log (e.g. `picoquic_server.log`, `frr.log`)
5. pcap (`network/dump.pcap`) — wire-level cross-validation

Note `output_dir` and the full read order — they are the evidence base the G5 gate evaluates.

### Phase 6 — 9-step trace analysis + G5 gate

Apply the 9-step IUT analysis procedure from `references/iut-output-analysis.md`:

1. Parse Ivy assertions (the test's expected protocol behaviour)
2. Parse Ivy stderr for crashes / deser_err / unexpected events
3. Check IUT logs for application-side errors
4. Cross-reference Ivy events with pcap via `tshark` (catalog `#501`)
5. Distinguish IUT bug vs model bug (catalog `#505`)
6. Classify the failure type (compliance violation / IUT crash / tester crash)
7. Identify the responsible RFC section / Ivy isolate
8. Propose a fix location (in IUT or in Ivy spec)
9. Decide what to propose next (refine for a spec bug, or surface as an IUT finding)

#### G5 trace-analysis gate (inline dispatch)

The experimenter agent dispatches G5 critics inline immediately after Phase 5 read completes:

<HARD-GATE>
G5 trace-analysis gate (every IUT run, pass or fail): apply the
**Multi-Perspective Exploration (MPE)** pattern. Dispatch
`g-fidelity-critic` ×3 in parallel (single message, three `Agent` calls)
for asymmetric vote, using verbatim G5 prompts
(`skills/ivy/references/critic_prompts/g5_trace.md`), catalog slices
`#100-107` + `#500-559` (+ `#560-589` for NSCT). Critics receive the
read-order paths (Phase 5) but may NOT re-invoke `ivy_iut_test` or
`panther run`. Verdict actions: SOUND advances; UNSOUND writes
`[GAP: #NN]` markers and surfaces them in the user-facing report;
ABSTAIN proceeds with `abstain_reason` cited in the digest.
The PostToolUse hook (`posttooluse/gates/run-gate.py --id g5`) is a backstop — the experimenter
is responsible for inline dispatch and must not defer to the hook for
the primary G5 invocation. Dispatch shape:
`Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md`.
</HARD-GATE>

Primary G5 checks: `#501` (Ivy trace claims event, pcap shows nothing) and `#505` (model bug misattributed to IUT). Full read order, catalog-slice, and discipline contract: `references/iut-output-analysis.md` § "G5 Trace Analysis Gate".

#### Classify the outcome

After G5 returns, the experimenter classifies:

- **NO_VIOLATION_FOUND** — Test ran, IUT behaved compliantly, no findings.
- **NON_COMPLIANT** — IUT violated a normative requirement; surface the IUT finding to the user with RFC citation + evidence path.
- **TESTER_CRASH** — Ivy-side issue (deser_err, unhandled message variant). Propose refine (Phase 7).
- **IUT_CRASH** — IUT exited unexpectedly. Surface as IUT bug; do NOT classify as compliance failure.
- **SPEC_BUG** — Trace analysis attributes the failure to the Ivy spec, not the IUT. Propose refine (Phase 7).

#### Record the IUT result

Immediately after classifying — for **every** run, not only violations — record the outcome so `PROJECT.md`'s `last_iut_run` field stays current:

```
ivy_workflow_state(action="append_journal", protocol="<protocol>",
  event_type="iut_result",
  state='{"iut": "<selected IUT name>", "verdict": "<classification>"}')
```

`verdict` is the classification from above. The closed `iut_result.verdict` enum (`.claude/rules/journaling-contract.md` §3) is `NO_VIOLATION_FOUND` / `NON_COMPLIANT` / `TESTER_CRASH` / `IUT_CRASH` — the four classifications above that describe the IUT run's own outcome. `SPEC_BUG` is a routing classification (which workflow the failure attributes to), not a member of that enum: appending it is harmless — the journal write still succeeds — but `render-project-md.py`'s `VALID_IUT_VERDICT` membership check will not populate `last_iut_run` from it, consistent with SPEC_BUG being a proposal for refine rather than an IUT-side verdict.

### Phase 7 — Report and propose

- **NO_VIOLATION_FOUND / NON_COMPLIANT / IUT_CRASH:** Surface the verdict + evidence to the user; offer follow-ups via `AskUserQuestion` ("Run another IUT?" / "Run another test?" / "Done").
- **TESTER_CRASH / SPEC_BUG:** Clear active-workflow, end on the terminal-state line, and set `next_dispatch_hint` to `refine: diagnose from the trace at <output_dir>`. The loop dispatches the refiner with the trace evidence in `prior_findings`.

#### Knowledge Gate: post-experiment

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: non-obvious IUT findings, IUT-bug-vs-spec-bug distinguishers, and any new patterns for the verification-failures or apt-attack-patterns catalogs. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

## Process Flow

```dot
digraph experiment_ops {
  start [shape=doublecircle];
  preflight [shape=box, label="Phase 1\nPreflight"];
  iut_sel [shape=box, label="Phase 2\nIUT selection"];
  configure [shape=box, label="Phase 3\nConfigure experiment"];
  exec [shape=box, label="Phase 4\npanther run /\nivy_iut_test"];
  collect [shape=box, label="Phase 5\nCollect outputs\n(fixed read order)"];
  analyze [shape=box, label="Phase 6\n9-step trace analysis\n+ G5 gate"];
  classify [shape=diamond, label="classification?"];
  refine_proposal [shape=box, label="propose refine\non SPEC_BUG / TESTER_CRASH"];
  report [shape=box, label="Phase 7\nReport and propose"];
  done [shape=doublecircle];
  start -> preflight -> iut_sel -> configure -> exec -> collect -> analyze -> classify;
  classify -> refine_proposal [label="SPEC_BUG /\nTESTER_CRASH"];
  classify -> report [label="NO_VIOLATION /\nNON_COMPLIANT /\nIUT_CRASH"];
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

- **Progress**: After completing a meaningful sub-step (e.g., panther run completed, G5 verdict, classification), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying gate verdicts.

## Background Execution

When `panther run` would block for minutes (typical for full handshake-cycle tests), spawn a background subagent or Monitor. Per `feedback_monitor_background_panther`, on any panther run or Docker build in background spawn a Monitor or subagent for completion notification. The staleness rule applies: re-run if any input file was edited since the background run started.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")` — the clear records `workflow_ended {completed}` itself. If the run proposes another workflow next (a spec bug for refine, or a coverage review the user asked for), it is named in `next_dispatch_hint` and the loop dispatches it; otherwise the hint is `null`.

## Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit `[ivy-experiment] {phase} {verdict}.` → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. The per-experiment specifics:

<HARD-GATE>
The terminal state of experiment is the active-workflow flag cleared, the terminal-state
line emitted, and `next_dispatch_hint` set to one of:
- `refine: diagnose from the trace at <output_dir>` (Phase 6 attributed the failure to the spec or the tester).
- `review: coverage and quality of <test>` (Phase 7, the user asked for a review on PASS).
- `null` (nothing more asked; typical on NO_VIOLATION_FOUND).

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `refine-ops`, `review-ops`,
`triage-ops`) directly from experiment. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends.
</HARD-GATE>

## Failure recovery (sub-agent dispatches)

Experiment dispatches `g-fidelity-critic` ×3 (Phase 6 G5 inline gate) and may dispatch MPE Explore agents on ambiguous classifications. Apply the canonical failure-recovery contract from `.claude/rules/agent-dispatch.md` for every dispatch:

- Agent-dispatch telemetry is written by `hooks/scripts/record/agent-dispatch.py` on SubagentStart/Stop. Do not append it manually.
- Use the per-tier timeout (Sonnet: 90 s; Opus: 180 s).
- On `timeout` / `context_exhaustion` / `partial` / `malformed`: classify, append `agent_dispatch_failure`, auto-retry once. On second failure or `tool_not_found` / `explicit_error`: present `AskUserQuestion(retry-manually | skip | abandon)`.

For MCP tools (`ivy_iut_test`, `ivy_workflow_state`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to triage. Note: `ivy_iut_test` is NOT auto-retried by the read-only retry hook (not idempotent).

## Integration

- **Called by:** orchestrator on experiment dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "run this against picoquic", "check the IUT trace", "analyse the last experiment"; after a refine pass when the user picks "Run against a real implementation" (the loop dispatches).
- **Shortcut command alternative:** `/nct-iut-test` for a single-shot experiment without workflow state; see `commands/README.md`.
- **Calls:** `triage` (preflight only), `g-fidelity-critic` (Phase 6 G5 inline), MPE Explore agents (ambiguous classification).
- **Proposes next:** `refine` (classification SPEC_BUG / TESTER_CRASH), `review` (post-experiment coverage / quality follow-up).
- **Knowledge skills loaded:** `apt-attack-patterns` (NACT classification), `ivy-toolkit` (tool selection).
- **Inline patterns:** Situation Briefing (Phase 2 IUT-selection confirmation), Multi-Perspective Exploration (Phase 6 G5 trace gate). A candidate learning is recorded at the Knowledge Gate after Phase 7. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion. Multi-Agent dispatch shape: `Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md`.
- **MCP tools used:** `ivy_iut_test`, `ivy_workspace`, `ivy_workflow_state`, `ivy_diagnostics`. Bash for `panther run` long-form experiments.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`. Outputs land at `outputs/<experiment_date>/<experiment_id>/`.
- **Failure-recovery contract:** `.claude/rules/agent-dispatch.md` for sub-agent dispatches; `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Hook backstop:** `posttooluse/gates/run-gate.py --id g5` (G5 PostToolUse on `ivy_iut_test`) fires as backstop for trace analysis. Primary G5 dispatch is inline in Phase 6.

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
| "This counterexample is a model bug, not the IUT" | Distinguish IUT bug vs. model bug via the G5 trace gate (`#505`). Do not classify without the gate. |
| "G5 will fire from the post-tool hook, I'll skip the inline dispatch" | The experimenter dispatches G5 inline on every IUT-test outcome. The `posttooluse/gates/run-gate.py --id g5` hook is a backstop only; inline dispatch is what the workflow consumes for its verdict. |
| "I'll just run ivyc directly to compile the test" | Per `feedback_never_run_ivyc_directly`: always use `ivy_compile` MCP (or `panther run` for full experiments). The CLI lacks staging and include setup. |
| "I'll execute the Ivy binary directly" | Per `feedback_use_panther_run`: never execute Ivy binaries directly. Use `panther run` (preferred for long-form) or `ivy_iut_test` (MCP shortcut). |
| "panther run is taking a while, let me kill it and retry" | Per `feedback_monitor_background_panther`: spawn a Monitor or background subagent on any panther run that may exceed 60 seconds. Do not kill mid-run; outputs are partial and the failure may be intermittent. |
| "Tester passed, that's all the analysis I need" | Per `feedback_always_analyze_iut_logs`: run the 9-step analysis (assertions, stderr, IUT logs, pcap) after every panther run, even on PASS. The verdict by itself is not sufficient. |
| "I'll classify TESTER_CRASH as IUT_CRASH since the symptom looks similar" | Catalog `#505`: misattributing tester crashes to IUT bugs corrupts the bug-finder reputation. Cite the G5 verdict before classifying. |
| "STALENESS_RULE doesn't apply to IUT runs" | If the spec or IUT was rebuilt since the last run, the result is stale. Re-run before reporting a verdict. |
