---
name: review-ops
description: "Operating procedure preloaded into the ivy-reviewer-agent at spawn. Use when the ivy orchestrator dispatches the reviewer agent for RFC coverage audit, quality scoring, traceability mapping, and IUT trace analysis. Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Review Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-reviewer-agent`. Audits an Ivy protocol model along three concerns — RFC coverage (traceability), structural quality, and post-IUT trace fidelity. The agent runs the Coverage path inline using `ivy_coverage` / `ivy_extract_requirements`, runs the Quality path inline using `ivy_quality` plus its own audit from three viewpoints, absorbs RFC requirement extraction and audit inline (no separate traceability dispatch), and reads the G5 trace-analysis verdict when an IUT run is in scope. The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Phases

### Phase 0 — Plan-mode option framings

The loop offers these when it authors a plan. You ask none of them:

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

Classify what the dispatch asks for into one of three review types, and name the one you took in the reply:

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

If still ambiguous, end the run (§ Terminal state) with the hint `ask the user: which protocol?` and the candidates in `claim`.

#### Step 3: Stack health check (inline preflight)

Run a read-only stack-health probe via `ivy_status()`:

```
ivy_status()
```

If the probe is clean, proceed. If it fails, end the run: clear the flag, end on the terminal-state line, and set `next_dispatch_hint` to `triage: <what the probe said>`. The loop dispatches triage, then the reviewer again.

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
2. **Measure coverage for the protocol under review.** When the path under review is a test file, first call `ivy_analysis(mode="scope", relative_path="<the test file>")`: its include closure is what the file's figure covers, and a null `test_scope` says the file has no figure of its own. Then make two calls:
   ```
   ivy_coverage(mode="gaps", protocol="<protocol>")
   ivy_coverage(mode="stats", protocol="<protocol>", relative_path="<path under review>")
   ```
   The first lists the protocol's uncovered requirements: read `uncoveredRfcRequirements` and the `summary` counts. Its `unguardedStateVars` table lists the model's own variables first, then those an instance makes, each marked `(instance expansion)`: the module may guard such a variable, so read the module before you report it as unguarded. Its `orphanRequirements` and `unguardedStateVars` cover the protocol's folder, since a call that names a protocol and no path reads `protocol-testing/<protocol>/`, as the second call does with that path. An orphan requirement is one whose target no action declaration in the workspace names by its qualified name; a judged orphan is a model fault (a monitor on an action nothing declares, or under another object's path) or a parse gap (the declaration exists where no parse read it), so read the target's declaration before reporting it as a model defect. When `orphanRequirements` is absent, orphans were not judged and a `warnings` entry starting "Orphan requirements were not judged:" says why; report that, never zero orphans. The second gives the counts by level. Its path is `protocol-testing/<protocol>/` when the review is of a protocol, and the test file when the user names one test; the test file's figure is the methodology's per-endpoint figure. An empty scope means no clause in that path carries a tag. The matrix (`mode="matrix"`) lists the named protocol's own requirements, cut at 50 rows. Use `mode="diff"` to compare against a prior run.

   If a test-file path is refused with ERROR `no_test_scope`, the refusal names its cause. Call `stats` again with `protocol-testing/<protocol>/` as the path, report that figure as protocol-wide, and say in your reply which cause the refusal named.

   Report the counts as the result gives them, with its `index_freshness` beside them. A result that is not `fresh` can still count a tag written earlier in the session, so it stands as read. When Grep finds a tag on disk for a requirement the result lists as uncovered, say that the result may predate that tag.
3. **Read the model information of the sections in scope.** The sections are the ones the dispatch's `review_scope` or the user names, each read in full, uncapped. With none named, they are the sections holding the protocol's uncovered MUST and MUST NOT requirements from step 2's gaps call: take each requirement's section from its gaps row when the reply shows one, otherwise from its manifest entry (Grep the id in `protocol-testing/<protocol>/*_requirements*.yaml` and read its `section:` field; a requirement belongs to a section by that field, never by its id). Read the 5 sections holding the most such requirements, ties in section order, and list every section left out with its count, so the user can name it in a later review. If the gaps reply's outcome is INCOMPLETE (`still_computing`), pick no section and say the model information was not read yet. For each section, with `analyze` at its default:
   ```
   ivy_rfc(mode="section", number="<rfc number>", section="<X.Y>", protocol="<protocol>")
   ```
   With no workspace set the reply carries no `### Model information` block: say it was not read and why. A block withheld as INCOMPLETE `still_computing` means not read yet, never "no requirement".

   Report, by the result's fields: each normative statement whose `links` is empty, as WARNING for MUST and MUST NOT and INFO for SHOULD, SHOULD NOT and MAY; each requirement whose `link_state` is not `linked`, as WARNING; each `unlisted` line, as INFO. When the reply's closing line says the whole result is the preserved output, open the file its `**Preserved**:` header line names and count from it, never from the cut text (bgp §6.3's cut text shows three unlinked statements; the whole result holds six). These findings cite the `ivy_rfc` reply: RFC, section, and the whole result's path when read from it. Coverage verdicts still cite `ivy_coverage`, and uncovered requirements stay the gaps call's to report.
4. **Read RFC-tag annotations.** Scan `.ivy` files for `# [rfcNNNN:X.Y]` annotations and align against the extracted requirement set.
5. **Report by priority** — covered/total for MUST, SHOULD, and MAY requirements separately, with uncovered MUST listed first.
6. **Cite the `ivy_coverage` / `ivy_extract_requirements` tool-output reference** in every coverage verdict, per `NO_QUALITY_WITHOUT_COVERAGE`.

#### Quality Path (inline measurement + audit)

<HARD-GATE>
Do NOT emit a quality verdict without a fresh `ivy_quality(mode="gate")` tool
result this turn. The three viewpoints below are calibrated discipline, not an
optional aesthetic check — read the model from each of them yourself, and
aggregate the findings before classifying severity.
</HARD-GATE>

1. **Run quality measurement.** Call `ivy_quality(mode="suggestions")` for an exhaustive suggestion list, then `ivy_quality(mode="gate")` for the gate's tool outcome: PASS, or FAIL `gate_failed` naming the checks that did not pass. That outcome is a tool outcome, not a gate verdict: cite it as evidence for your own verdict (SOUND / UNSOUND / ABSTAIN). It is the citable evidence for `NO_QUALITY_WITHOUT_COVERAGE` on the quality side.
2. **Audit from three viewpoints.** Read the model yourself from each of the three:

   - **Conservative Architect** — 6-category structural audit: structural correctness (headers, includes, circular deps), type safety (annotations, mismatches, enumerations), invariant completeness (ungrounded vars, missing invariants, strength), action well-formedness (preconditions, postconditions, guards), initialization (`after init` blocks, consistency with invariants), organization (naming, isolate boundaries, duplication).
   - **Pragmatic Engineer** — verification readiness (what would stop a verification run?), include trace correctness (resolved paths, missing modules), layer coherence (consistent use of the 14-layer template).
   - **Adversarial Auditor** — red-team the model: edge cases the structured roles miss, assumptions in the spec, unreachable-but-asserted states.

3. **Aggregate** findings from all three viewpoints before presenting. Bucket by severity: ERROR / WARNING / INFO (per `output-styles/ivy-guided.md` § "Citation and formatting" ("Finding severity")). When the audit leaves a question open that another reading could settle, offer it at the end: `ask the user: explore <question> with three agents?`.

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
(with re-run citation, in a later run) or is deferred by the user, its site then carrying one
`# DEFERRED t-<ticket id>` line; only the user defers.
</HARD-GATE>

#### Step 1: Present findings

Present findings with severity classification (per `output-styles/ivy-guided.md` § "Citation and formatting" ("Finding severity")):

- **ERROR:** Verification will fail, or the model is unsound. Must fix before committing.
- **WARNING:** Quality concern that a code reviewer would flag. Should fix.
- **INFO:** Improvement that doesn't affect correctness.

For contested findings, follow the structured discussion pattern from `Skill(skill="panther-ivy-plugin:verification-failures")` (claim-resolution gate).

With an IUT run in scope, Phase 4 (Trace analysis) runs next, before Step 2 below, and its finding joins this list.

#### Step 2: Propose what follows

You audit and change no file, so the findings go back with one proposal in `next_dispatch_hint`. The loop shows both, and the user picks what to act on, an ERROR finding included.

- **A layer is wrong or missing:** `build: <layer> needs a structural fix`, with the reason in the reply. End through § Close the review below.
- **Another finding needs an edit:** `build: fix <finding> at <file>:<line>`, for the most severe one, with the concrete change for every such finding in the reply. End through § Close the review below.
- **A finding needs a verification run to settle it:** `refine: verify <the flagged files>`. End through § Close the review below. If the loop dispatches review again afterwards, the refine outcome is readable from the journal (`gate_verdict`, `progress`).
- **Nothing to act on:** `null`. End through § Close the review below.

#### Knowledge Gate: Post-Findings-Resolution

**Knowledge Gate.** Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: workflow refinements from the resolution process and fix strategies that worked or did not. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

### Phase 4 — Trace analysis (post-IUT, optional)

Entered when review is dispatched on IUT-test results, after Phase 3 Step 1 presents the findings and before Step 2: its finding is presented with them, and Step 2 proposes from the combined list. With no IUT run in scope it is skipped: Phase 3 runs straight through, then § Close the review below.

G5, the trace-analysis gate, is the loop's: its hook fires on every completed `ivy_iut_test`, whichever workflow is active, and `skills/experiment-ops/SKILL.md` § "G5 is owed" describes the gate. This skill dispatches no critics for it. Read the journal's most recent G5 `gate_verdict`:

- **SOUND** — IUT/model fidelity confirmed; continue at Phase 3 Step 2.
- **UNSOUND(#NN)** — feed the cited gaps back into the Phase 3 findings; the trace-fidelity finding is treated as ERROR severity unless the user defers it, after which its site carries one `# DEFERRED t-<ticket id>` line. Continue at Phase 3 Step 2 with it in the list.
- **ABSTAIN** — report the trace analysis as inconclusive, never as clean, set `next_dispatch_hint` to `ask the user: re-run the IUT test, or accept the trace analysis as inconclusive?`, and end through § Close the review below. The loop dispatches the re-run when the user wants one.

Events in the Ivy log do not guarantee wire transmission. The pcap cross-check belongs to the gate, so do not classify a model bug against an IUT bug without its verdict.

#### Close the review

Every review ends here, from each end of Phase 3 Step 2 and from Phase 4's question, once the Knowledge Gate is done, in this order (`.claude/rules/journaling-contract.md` §5):

1. Record the last phase the review ran, immediately before the clear. When Phase 4 ran, whatever G5's verdict, update phase to `"4"` via `ivy_workflow_state(action="set", workflow="review", phase="4", protocol="<protocol>")`; otherwise update phase to `"3"`, Phase 3 being finished, via `ivy_workflow_state(action="set", workflow="review", phase="3", protocol="<protocol>")`.
2. Clear the flag through § On Completion: `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`.
3. Emit the terminal-state line (§ Terminal state): `[ivy-review] Phase 3 PASS.`, or, when Phase 4 ran, `[ivy-review] Phase 4 PASS (G5 SOUND, 2-of-3).` with G5's own verdict and vote. END TURN.

## Process Flow

```dot
digraph review_ops {
  start [shape=doublecircle];
  triage [shape=box, label="Phase 1\nTriage"];
  classify [shape=diamond, label="Review type?"];
  coverage [shape=box, label="Phase 2\nCoverage path"];
  quality [shape=box, label="Phase 2\nQuality path"];
  both [shape=box, label="Phase 2\nBoth paths"];
  findings [shape=box, label="Phase 3\nFindings"];
  trace [shape=box, label="Phase 4\nRead G5 verdict\n(if IUT)"];
  propose [shape=box, label="Phase 3 Step 2\nPropose what follows"];
  done [shape=doublecircle];
  start -> triage -> classify;
  classify -> coverage [label="Coverage"];
  classify -> quality [label="Quality"];
  classify -> both [label="Both"];
  coverage -> findings;
  quality -> findings;
  both -> findings;
  findings -> trace [label="IUT in scope"];
  findings -> propose [label="no IUT"];
  trace -> propose;
  propose -> done [label="hint in reply"];
}
```

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.

- **Progress**: After completing a meaningful sub-step (e.g., coverage measured, audit aggregated), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These journal entries enable warm session resume, decision traceability across sessions, and the journal (`ivy_workflow_state(action="get_journal")`) carrying gate verdicts and coverage/quality runs.

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence.

Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, the step after the last phase's `"3"`, or `"4"` when Phase 4 ran (§ Close the review); a dispatch that stops earlier clears at the last phase it recorded. If the run proposes another workflow next (targeted verification of a flagged finding, a structural fix), it is named in `next_dispatch_hint` and the loop dispatches it; otherwise the hint is `null`.

## Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit the terminal-state line → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. After a review the line is `[ivy-review] Phase 3 PASS.`, or `[ivy-review] Phase 4 PASS (G5 SOUND, 2-of-3).` when Phase 4 ran: PASS says the phase finished, the parentheses carry G5's verdict and vote, and the findings, the trace finding included, go in the reply's `claim`, not on the line. The line names the phase the state row reads, so a dispatch that stopped before Phase 3 names the last phase it recorded: `[ivy-review] Phase <n> INCOMPLETE (<why>).` The per-review specifics:

<HARD-GATE>
The terminal state of review is the active-workflow flag cleared, the terminal-state line
emitted, and `next_dispatch_hint` set to one of:
- `refine: verify <the flagged files>` (Phase 3, a finding needs a verification run).
- `build: <layer> needs a structural fix` (review surfaced structural fixes that belong in build).
- `build: fix <finding> at <file>:<line>` (Phase 3, a finding needs an edit).
- `ask the user: re-run the IUT test, or accept the trace analysis as inconclusive?` (Phase 4), or `ask the user: which protocol?` (Phase 1).
- `ask the user: explore <question> with three agents?` (Phase 2, the quality audit left the question open).
- `ask the user: <the question>` (a choice about the protocol only the user can settle: § Journal Requirements).
- `triage: <what the probe said>` (Phase 1, the stack-health probe failed, or a tool failed twice).
- `null` (nothing more asked).

Do NOT invoke any other workflow's ops skill (`scaffold-ops`, `refine-ops`, `experiment-ops`,
`triage-ops`) directly from review. The loop owns dispatch and reads the hint. The
On Completion gate MUST clear before the turn ends. Fixes belong in `build`,
not here.
</HARD-GATE>

## Failure recovery

For MCP tools (`ivy_coverage`, `ivy_quality`, `ivy_extract_requirements`, `ivy_workspace`, `ivy_workflow_state`, `ivy_analysis`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, end the run with the `triage:` hint of § Terminal state. Read-only ivy_* tools (`ivy_coverage`, `ivy_status`, `ivy_diagnostics`, `ivy_model_info`) are auto-retried once via the `mcp/retry.py` PostToolUseFailure hook; write-side tools are not.

## Integration

- **Called by:** orchestrator on review dispatch (`Skill(skill="panther-ivy-plugin:ivy")` routing); user requests like "review my model", "check coverage", "what MUSTs am I missing?"; after a refine pass, for a coverage / quality follow-up, and after an IUT run (the loop dispatches both).
- **Proposes next:** `refine` (post-findings targeted verification), `build` (post-findings fixes), `triage` (a failed probe).
- **Knowledge skills loaded:** `verification-failures` (Phase 3 contested-finding claim resolution), `ivy-toolkit` (tool selection).
- **Inline patterns:** A candidate learning is recorded at the Knowledge Gates in Phase 2 and Phase 3. Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) on Completion.
- **State files:** `.panther-ivy/active-workflow`, `.panther-ivy/journal/*.jsonl`.
- **Failure-recovery contract:** `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.
- **Iron laws:** `NO_QUALITY_WITHOUT_COVERAGE`, `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Hook:** `posttooluse/gates/run-gate.py --id g5` fires G5 on `ivy_iut_test`; Phase 4 reads its verdict and dispatches nothing.

## References

This skill keeps its operating procedure inline. For canonical Ivy term definitions (`SOUND`, `ABSTAIN`, iron law, knowledge gate), Read `skills/refine-ops/references/glossary.md` — the calibrated definitions are shared across ops skills. For G5 trace-analysis read order and catalog slices, Read `skills/experiment-ops/references/iut-output-analysis.md`.
