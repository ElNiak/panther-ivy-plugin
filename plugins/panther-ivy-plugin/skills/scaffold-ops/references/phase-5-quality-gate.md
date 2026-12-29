# Build — Phase 5 Quality Gate Detail

Phase 5 quality-gate procedure plus the related per-file G2/G3 gate semantics that feed the quality assessment. Read when running a quality-gate cycle.

## G2 / G3 Gates Fire Per-File (Phase 3 prerequisite)

A `Write`/`Edit` on one of the protocol's own `.ivy` files makes its gate owed, and the loop fans it out once the builder has ended (`scaffold-ops/SKILL.md` § "When an owed gate stops this dispatch"). The critics read the rubrics under `skills/ivy/references/critic_prompts/`:

- `*.ivy` (non-test): G2 modeling critics (catalog slice `#200-249` + `#250-299` + NSCT `#260-289`).
- `*_test_*.ivy`: G3 test-spec critics (catalog slice `#200-208` + `#256-259` + `#300-399`).

On `VERDICT_UNSOUND`, the orchestrator writes `[GAP: #NN <reason>]` markers inline at the cited locations. Before starting the next layer, resolve every `[GAP:]` marker open across the current Phase 3 lifecycle — not just markers from the most recent write. Each marker is either fixed in place or, when the user defers its finding, replaced by one `# DEFERRED t-<ticket id>` line naming the GAP ticket. Only the user defers: return the question (`ask the user: defer <finding>?`), and when a dispatch brings the answer, write the record action's `defer` act citing it. On `VERDICT_ABSTAIN`: ABSTAIN is insufficient evidence — **never a soft pass and never a WARN**. The loop holds the gate and asks the user accept or fix. It does **not** license starting the next layer.

## Phase 5 — Quality Gate Detail

### Step 1: Read the reviewer's findings

The findings arrive in the dispatch's `prior_findings`: the loop dispatched `ivy-reviewer-agent` for the quality audit (structural correctness, type safety, invariant completeness, action well-formedness, initialization, organization) and the RFC coverage of the blueprint's target RFC(s). When they are missing, end the run with the hint `review: audit the quality and RFC coverage of <protocol>`; the loop dispatches you again with the result.

Add what `ivy_patterns(protocol="<protocol>", mode="check")` lists as a missing layer of the 14-layer template, when the blueprint planned that layer.

### Step 2: Sort the findings

Classify by severity per `output-styles/ivy-guided.md` § "Citation and formatting":
<severity class="finding" value="ERROR"/> /
<severity class="finding" value="WARNING"/> /
<severity class="finding" value="INFO"/>.

### ERROR findings are the user's to settle

<checkpoint type="gate" id="phase-5-error-findings">
If any <severity class="finding" value="ERROR"/> findings are produced, fix none and accept none by yourself. End the run (`SKILL.md` § Terminal state) with the hint `ask the user: fix the ERROR findings now, or accept them?`. Put in `claim` how many findings there are at each severity, whether coverage suffices for the methodology, and which answer you recommend; list the ERROR findings in the reply. With no ERROR finding, go on.
</checkpoint>

### Step 3: Handle fixes

When a dispatch brings the answer that they are to be fixed:

- For structural issues (type safety, invariants, initialization): loop back to Phase 3 to fix the affected layers.
- For verification issues (failed properties, counterexamples): loop back to Phase 4 to re-verify.
- For coverage gaps: add missing monitors inline, and say in `claim` that the coverage is to be measured again: the reviewer measures it.

### Step 4: Update state

Update phase to `"5"` via `ivy_workflow_state(action="set", workflow="build", phase="5", protocol="<protocol>")`.

### Knowledge Gate: Post-Quality-Gate

**KNOWLEDGE GATE (KG)**: Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: architecture decisions solidified during quality review and `ivy-reviewer-agent` findings worth remembering. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.
