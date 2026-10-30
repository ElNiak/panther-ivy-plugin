---
name: review-ops
description: "Operating procedure preloaded into the ivy-reviewer-agent at spawn. Use when the ivy orchestrator dispatches the reviewer agent for RFC coverage audit, quality scoring, traceability mapping, and IUT trace analysis. Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Review Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-reviewer-agent`. Audits an Ivy protocol model along three concerns — RFC coverage (traceability), structural quality, and post-IUT trace fidelity. The agent runs the Coverage path inline using `ivy_coverage` / `ivy_extract_requirements`, runs the Quality path inline using `ivy_quality` plus a Multi-Perspective Exploration (MPE), absorbs RFC requirement extraction and audit inline (no separate traceability dispatch), and reads the G5 trace-analysis verdict when an IUT run is in scope. The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Phases

### Phase 0 — Plan-mode option framings

`AskUserQuestion` options:

- "Draft a plan to close specific RFC coverage gaps"
- "Draft a plan to refactor the model quality issues we found"
- "Clarify the review scope before writing"
- "Learn the coverage / traceability conventions first"

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="<protocol>")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="review", phase="0", protocol="<protocol>")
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

### Phase 1 — Triage

#### Step 1: Detect review type

Classify the user's intent into one of three review types:

| Review Type | Trigger Keywords |
|-------------|-----------------|
| **Coverage** | "RFC gaps", "how much do I cover", "coverage", "traceability", "requirements" |
| **Quality** | "review my model", "issues", "quality", "check for problems", "audit" |
| **Both** | Ambiguous request, or user explicitly asks for both |

#### Step 2: Detect target protocol

Resolve the protocol in this order:

1. Check the active workspace via `ivy_workspace(action="get")`.
2. Check the `IVY_WORKSPACE_ROOT` environment variable.
3. Scan the current working directory for `protocol-testing/` subdirectories.

If still ambiguous, ask: "Which protocol should I review?"

#### Step 3: Stack health check (inline preflight)

Run a read-only stack-health probe via `ivy_status()`. If it fails, dispatch `ivy-triage-agent` for repair before continuing.

```
ivy_status()
```

`active-workflow` stays on `review` at its current phase throughout. On healthy: proceed. On failure: dispatch the triage agent (`Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent", ...)`) for full repair; when it returns, continue at the current phase.

#### Situation Briefing — Review Type Confirmation

Apply the **Situation Briefing** pattern (a structured pre-action context dump):

- **What happened:** "Detected review type: [Coverage / Quality / Both]. Protocol: [protocol]. Stack health: [passed / required intervention]."
- **What it means:** Explain what this review type will check and approximately how long it takes.
- **Options:** "Proceed with [detected type] review" / "Switch to [other type]" / "Run both coverage and quality"

#### Step 4: Update state

Update phase to `"1"` via `ivy_workflow_state(action="set", workflow="review", phase="1", protocol="<protocol>")`.

### Phase 2 — Execute

<HARD-GATE>
Do NOT enter Coverage or Quality paths without a fresh `ivy_workspace(action="get")`
result this turn. Do NOT skip the `ivy-toolkit` parameter-matrix consult before
the first `ivy_coverage` / `ivy_quality` call — flag-from-memory is a known
source of false-pass verdicts. Coverage and quality outputs are the evidence
bound to `NO_QUALITY_WITHOUT_COVERAGE`; every verdict must cite a fresh result.
</HARD-GATE>

**Tool selection.** Before the first tool call in this phase, load `Skill(skill="panther-ivy-plugin:ivy-toolkit")` and consult its parameter matrix for `ivy_coverage`, `ivy_extract_requirements`, and `ivy_quality`. The toolkit skill owns the canonical tool taxonomy; do not rely on memory for tool flags or modes.

Branch by the review type detected in Phase 1.

#### Coverage Path (inline traceability extraction + audit)

The reviewer agent absorbs RFC requirement extraction and traceability audit inline — there is no separate traceability dispatch. The capability is embedded in this operating procedure.

1. **Extract requirements.** Call:
   ```
   ivy_extract_requirements(mode="structured")
   ```
   For manifest-style output suitable for cross-checking against existing YAML manifests, call instead with `mode="manifest"`.
2. **Measure coverage for the protocol under review.** Make two calls:
   ```
   ivy_coverage(mode="gaps", protocol="<protocol>")
   ivy_coverage(mode="stats", protocol="<protocol>", relative_path="<path under review>")
   ```
   The first lists the protocol's uncovered requirements: read `uncoveredRfcRequirements` and the `summary` counts. Its `orphanRequirements` and `unguardedStateVars` cover the protocol's folder, since a call that names a protocol and no path reads `protocol-testing/<protocol>/`, as the second call does with that path. The second gives the counts by level. Its path is `protocol-testing/<protocol>/` when the review is of a protocol, and the test file when the user names one test; the test file's figure is the methodology's per-endpoint figure. An empty scope means no clause in that path carries a tag. The matrix (`mode="matrix"`) lists the named protocol's own requirements, cut at 50 rows. Use `mode="diff"` to compare against a prior run.

   If a test-file path is refused with ERROR `no_test_scope`, the refusal names its cause. Call `stats` again with `protocol-testing/<protocol>/` as the path, report that figure as protocol-wide, and say in your reply which cause the refusal named.

   Report the counts as the result gives them, with its `index_freshness` beside them. A result that is not `fresh` can still count a tag written earlier in the session, so it stands as read. When Grep finds a tag on disk for a requirement the result lists as uncovered, say that the result may predate that tag.
3. **Read RFC-tag annotations.** Scan `.ivy` files for `# [rfcNNNN:X.Y]` annotations and align against the extracted requirement set.
4. **Report by priority** — covered/total for MUST, SHOULD, and MAY requirements separately, with uncovered MUST listed first.
5. **Cite the `ivy_coverage` / `ivy_extract_requirements` tool-output reference** in every coverage verdict, per `NO_QUALITY_WITHOUT_COVERAGE`.

#### Quality Path (inline measurement + MPE)

<HARD-GATE>
Do NOT emit a quality verdict without a fresh `ivy_quality(mode="gate")` tool
result this turn. The MPE roles below are calibrated discipline, not an
optional aesthetic check — the reviewer agent dispatches the three Explore
roles in parallel (single message, three Agent calls) and aggregates findings
before classifying severity.
</HARD-GATE>

1. **Run quality measurement.** Call `ivy_quality(mode="suggestions")` for an exhaustive suggestion list, then `ivy_quality(mode="gate")` for the gate's tool outcome: PASS, or FAIL `gate_failed` naming the checks that did not pass. That outcome is a tool outcome, not a gate verdict: cite it as evidence for your own verdict (SOUND / UNSOUND / ABSTAIN). It is the citable evidence for `NO_QUALITY_WITHOUT_COVERAGE` on the quality side.
2. **Multi-Perspective Exploration.** Apply the **Multi-Perspective Exploration (MPE)** pattern. Dispatch 3 sibling `Explore` agents in parallel — single message, three `Agent` tool calls (`Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md` for the canonical dispatch shape). The three roles:

   - **Conservative Architect** — 6-category structural audit: structural correctness (headers, includes, circular deps), type safety (annotations, mismatches, enumerations), invariant completeness (ungrounded vars, missing invariants, strength), action well-formedness (preconditions, postconditions, guards), initialization (`after init` blocks, consistency with invariants), organization (naming, isolate boundaries, duplication).
   - **Pragmatic Engineer** — verification readiness (will `ivy_verify` pass?), include trace correctness (resolved paths, missing modules), layer coherence (consistent use of the 14-layer template).
   - **Adversarial Auditor** — red-team the model: edge cases the structured roles miss, assumptions in the spec, unreachable-but-asserted states.

3. **Aggregate** findings from all three roles before presenting. Bucket by severity: ERROR / WARNING / INFO (per `output-styles/ivy-guided.md` § "Citation and formatting" ("Finding severity")).

#### Both Paths

Run Coverage and Quality paths in parallel — interleave the tool calls so the agent does not idle waiting on one path. Aggregate all findings into a unified report.

#### Update state

Update phase to `"2"` via `ivy_workflow_state(action="set", workflow="review", phase="2", protocol="<protocol>")`.

#### Knowledge Gate: Post-Execution

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: cross-model patterns identified by the structural audit and recurring quality findings worth remembering for future reviews. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

### Phase 3 — Findings

<HARD-GATE>
Do NOT emit a finding-severity verdict without a fresh `ivy_coverage` /
`ivy_quality` citation per `NO_QUALITY_WITHOUT_COVERAGE`. Do NOT mark a
WARNING / INFO finding silently resolved — every finding either gets fixed
(with re-run citation) or is deferred by the user, its site then carrying one
`# DEFERRED t-<ticket id>` line; only the user defers.
</HARD-GATE>

#### Step 1: Present findings

Present findings with severity classification (per `output-styles/ivy-guided.md` § "Citation and formatting" ("Finding severity")):

- **ERROR:** Verification will fail, or the model is unsound. Must fix before committing.
- **WARNING:** Quality concern that a code reviewer would flag. Should fix.
- **INFO:** Improvement that doesn't affect correctness.

For contested findings, follow the structured discussion pattern from `Skill(skill="panther-ivy-plugin:verification-failures")` (claim-resolution gate).

#### Gate checkpoint on ERROR findings

If ERROR findings were produced, ask: "These ERRORs were found: [list]. Fix them now? Run verify on flagged files?" Wait for explicit confirmation before any fix path.

#### Reflection Gate — Post-Findings Direction

Apply the **Reflection Gate** pattern (pause and re-evaluate before escalating):

- **Current state:** "[N] critical, [N] important, [N] suggestion findings across [coverage / quality / both] analysis."
- **Re-evaluate:** Do the findings suggest a different workflow is needed?
  - Many structural issues — `build` workflow to fix the model architecture.
  - Verification failures — `refine` workflow to diagnose specific failures.
  - Coverage gaps only — stay in `review` to address gaps.
- **Alternative workflows:** `build` (structural fixes), `refine` (targeted verification), stay in `review` (address findings inline).

#### Step 2: Handle user response

**If the user wants fixes:** For a structural fix (a layer is wrong or missing), do not fix inline: name `build` in `next_dispatch_hint` with the layer and the reason; review is for audit, not construction. Otherwise guide fixes inline using the structural-audit recommendations, then re-run the analysis that found the issue (fresh `ivy_coverage` or `ivy_quality` citation) to confirm resolution.

After any `Write` / `Edit` on a `.ivy` file during this inline-fix path, check whether it drew the `workspace/scope.py` PreToolUse hook's `[ivy-workspace-scope] WARNING`: the hook warns and never blocks, so the edit has landed outside the active workspace. If it did, append `progress{kind: "workspace_edit_out_of_scope", file: "<path>", workspace_active: "<current>"}` to the journal and present `AskUserQuestion` per `.claude/rules/mcp-tool-reliability.md`: switch workspace to the file's group, clear workspace restrictions, or abandon the fix (revert the edit). This paragraph described a block until 2026-09-22 (hook-review ticket 21).

**If the user wants verification:** Review does not dispatch refine. Set `next_dispatch_hint` to `refine: verify <the flagged files>`, clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")` and end the turn; the loop dispatches the refiner. If the loop dispatches review again afterwards, the refine outcome is readable from the journal (`gate_verdict`, `progress`).

**If the user accepts as-is:** Proceed to completion.

Per the Terminal-state HARD-GATE in `.claude/rules/journaling-contract.md` §5: clear active-workflow, then emit the user-visible terminal-state line in the §8 format `[ivy-review] {phase} {verdict}.` — for example `[ivy-review] Phase 3 PASS.` END TURN.

#### Knowledge Gate: Post-Findings-Resolution

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: workflow refinements from the resolution process and fix strategies that worked or did not. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

### Phase 4 — Trace analysis (post-IUT, optional)

Entered when review is dispatched on IUT-test results. Skip this phase entirely if no IUT run is in scope.

G5, the trace-analysis gate, is the loop's: its hook fires on every completed `ivy_iut_test`, whichever workflow is active, and `skills/experiment-ops/SKILL.md` § "G5 trace-analysis gate (inline dispatch)" describes the gate. This skill dispatches no critics for it. Read the journal's most recent G5 `gate_verdict`:

- **SOUND** — IUT/model fidelity confirmed; proceed to completion.
- **UNSOUND(#NN)** — write `[GAP: #NN]` markers and feed back into Phase 3 findings; the trace-fidelity finding is treated as ERROR severity unless the user defers it, after which its site carries one `# DEFERRED t-<ticket id>` line.
- **ABSTAIN** — report the trace analysis as inconclusive, never as clean, and ask the user whether to re-run the IUT test or accept inconclusive. For a re-run, set `next_dispatch_hint` to `experiment: re-run the IUT test`.

Events in the Ivy log do not guarantee wire transmission. The pcap cross-check belongs to the gate, so do not classify a model bug against an IUT bug without its verdict.

## Process Flow

```dot
digraph review_ops {
  start [shape=doublecircle];
  triage [shape=box, label="Phase 1\nTriage"];
  classify [shape=diamond, label="Review type?"];
  coverage [shape=box, label="Phase 2\nCoverage path"];
  quality [shape=box, label="Phase 2\nQuality path + MPE"];
  both [shape=box, label="Phase 2\nBoth paths"];
  findings [shape=box, label="Phase 3\nFindings"];
  trace [shape=box, label="Phase 4\nRead G5 verdict\n(if IUT)"];
  errors [shape=diamond, label="ERROR severity?"];
  fix [shape=box, label="Inline fix\n(re-run cite)"];
  done [shape=doublecircle];
  start -> triage -> classify;
  classify -> coverage [label="Coverage"];
  classify -> quality [label="Quality"];
  classify -> both [label="Both"];
  coverage -> findings;
  quality -> findings;
  both -> findings;
  findings -> trace [label="IUT in scope"];
  findings -> errors [label="no IUT"];
  trace -> errors;
  errors -> fix [label="ERROR + user fixes"];
  errors -> done [label="accept / the user defers"];
  fix -> findings;
}
```

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.

- **Progress**: After completing a meaningful sub-step (e.g., coverage measured, MPE aggregated), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying gate verdicts and coverage/quality runs.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`. If the run proposes another workflow next (targeted verification of a flagged finding, a structural fix), it is named in `next_dispatch_hint` and the loop dispatches it; otherwise the hint is `null`.

## Terminal state

<HARD-GATE>
The terminal state of review is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `refine: verify <the flagged files>` (Phase 3, the user asked for targeted verification).
- `build: <layer> needs a structural fix` (review surfaced structural fixes that belong in build).
- `experiment: re-run the IUT test` (Phase 4, the trace analysis was inconclusive and the user asked for a re-run).
- `null` (nothing more asked).

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `refine-ops`, `experiment-ops`,
`triage-ops`) directly from review. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends. Structural fixes belong in `build`,
not here.
</HARD-GATE>

## Failure recovery (sub-agent dispatches)

Review dispatches `Explore` MPE agents (Phase 2 quality path, three roles). Apply the canonical failure-recovery contract from `.claude/rules/agent-dispatch.md` for every dispatch:

- Agent-dispatch telemetry is written by `hooks/scripts/record/agent-dispatch.py` on SubagentStart/Stop. Do not append it manually.
- Use the per-tier timeout (Sonnet: 90 s; Opus: 180 s).
- On `timeout` / `context_exhaustion` / `partial` / `malformed`: classify, append `agent_dispatch_failure`, auto-retry once. On second failure or `tool_not_found` / `explicit_error`: present `AskUserQuestion(retry-manually | skip | abandon)`.

For MCP tools (`ivy_coverage`, `ivy_quality`, `ivy_extract_requirements`, `ivy_workspace`, `ivy_workflow_state`, `ivy_analysis`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to triage. Read-only ivy_* tools (`ivy_coverage`, `ivy_status`, `ivy_diagnostics`, `ivy_model_info`) are auto-retried once via the `mcp/retry.py` PostToolUseFailure hook; write-side tools are not.

## Integration

- **Called by:** orchestrator on review dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "review my model", "check coverage", "what MUSTs am I missing?"; after a refine pass, for a coverage / quality follow-up, and after an IUT run (the loop dispatches both).
- **Calls:** `triage` (preflight only via Skill), `Explore` ×3 MPE roles (Phase 2 Quality path).
- **Proposes next:** `refine` (post-findings targeted verification), `build` (post-findings structural fixes), `experiment` (an IUT re-run after an inconclusive trace analysis).
- **Knowledge skills loaded:** `verification-failures` (Phase 3 contested-finding claim resolution), `ivy-toolkit` (tool selection).
- **Inline patterns:** Situation Briefing (Phase 1 review-type confirmation), Multi-Perspective Exploration (Phase 2 quality MPE), Reflection Gate (Phase 3 post-findings direction). A candidate learning is recorded at the Knowledge Gates in Phase 2 and Phase 3. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion. Multi-Agent dispatch shape: `Skill(skill="panther-ivy-plugin:ivy")` `references/parallel-dispatch.md`.
- **MCP tools used:** `ivy_workspace` (protocol detection), `ivy_coverage`, `ivy_extract_requirements`, `ivy_quality`, `ivy_workflow_state`, `ivy_analysis`.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`.
- **Failure-recovery contract:** `.claude/rules/agent-dispatch.md` for sub-agent dispatches; `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_QUALITY_WITHOUT_COVERAGE`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Hook:** `posttooluse/gates/run-gate.py --id g5` fires G5 on `ivy_iut_test`; Phase 4 reads its verdict and dispatches nothing.

## References

This skill keeps its operating procedure inline. For canonical Ivy term definitions (`SOUND`, `ABSTAIN`, MPE, iron law, knowledge gate), Read `skills/refine-ops/references/glossary.md` — the calibrated definitions are shared across ops skills. For G5 trace-analysis read order and catalog slices, Read `skills/experiment-ops/references/iut-output-analysis.md`.
