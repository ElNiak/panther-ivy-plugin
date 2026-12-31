---
description: Maintainer reference for the three gate-verdict outputs (SOUND, UNSOUND, ABSTAIN) across G0-G8. The runtime copies live in the dispatching hooks and skill bodies; this file is where a maintainer checks them against one another.
paths: ["hooks/**", "skills/**/SKILL.md"]
---

<purpose>
**This is a maintainer reference, not a runtime delivery.** Until 2026-09-09 it
claimed to be the latter, and the claim was false in a way that mattered.

Every gate's dispatch directive told the model to aggregate verdicts into
SOUND / UNSOUND / **ABSTAIN**, and then routed only SOUND and UNSOUND. The
ABSTAIN routing lived here, behind `paths: ["**/skills/*/SKILL.md"]`, which
fires on a *Read of a SKILL.md* and therefore never at gate-dispatch time.
`gate_handlers.py` even said "follow the .claude/rules/gate-verdicts.md G0b
section routing" — a pointer to content that was not in context. A model
handed an unrouted ABSTAIN improvises, and the likeliest improvisation is the
one this file explicitly forbids: treating it as a soft pass.

Each gate's routing now lives where the gate fires:

Each row below was verified by reading the named file on 2026-09-09, and the G0,
G6 and fan-out rows again on 2026-09-23 — this table is the sort of delivery
claim the rest of this file got wrong, so it states only what was checked.

| Gate | Routing delivered by | Verified at |
|---|---|---|
| G0b, G2, G3, G5 | `hooks/scripts/posttooluse/gates/gate_handlers.py`, inlined in each dispatch directive | `dispatch_g0b` / `_g2` / `_g3` / `_g5` |
| G4 | `hooks/scripts/record/workflow-error.py`, inlined in the dispatch directive | end of the directive string |
| G0 | `skills/ivy/SKILL.md` (orchestrator body; loads on `Skill()`) | the "G0 plan-gate" paragraph, routes all three verdicts (it read "line 103" until 2026-09-23; the body has grown) |
| G1 | `skills/ivy/SKILL.md`, which fans G1 out | § "The hold", like G0b and G2 to G5 |
| G7, G8 | `skills/ivy/SKILL.md`, which fans both out and sends triage out again on a vote that is not SOUND | § "The gates a phase write records", its table |
| G6 | `skills/ivy/SKILL.md` carries the batch verdict's routing including ABSTAIN, and the per-candidate KEEP/DROP/DEFER aggregation. The gate's off switch is not routing and is not in the skill: `hooks/scripts/record/turn-end.py` reads it, and writes no g6 record while it is off | steps 8 and 9 of the G6 block |
| Every three-critic fan-out (the orchestrator's drain, G0, G6) | `hooks/scripts/record/return-shape.py` on `PostToolUse:Agent`, and on `PostToolUse:SendMessage` when a resumed critic's late reply closes the gate again: its `[ivy-gate]` line names the outcome and the next step (`proceed`, `the gate is held…` for G0b and G1 to G5, `dispatch triage…` for G7 and G8, `halt and surface…`, `gather more evidence and re-dispatch`, `reconcile the dissenting UNSOUND…`, and `wait for <critic>…` while a resumed critic has not been seen to stop: in place of `proceed`, and to be done before any of the others) and reaches the model. A critic in the background is counted on `SubagentStop`, and the late reply of a resumed critic can close the gate again there: that line reaches the user only. The line of a launch, on `PostToolUse:Agent`, sends the orchestrator to this dispatch's `gate_verdict` in the journal, and the line of the `SendMessage` tells it what becomes of the critic's reply, in an open round and in a closed one | `gate_tally.aggregate` and the `emit_hook_output` calls in `_count_vote`, `_count_late_reply` and `_count_late_stop` (added 2026-09-23, hook-review ticket 27's R6, landed by ticket 42) |

**Known residue — struck 2026-09-22 (hook-review ticket 21).** This paragraph
said G6's *batch-level* ABSTAIN routing — re-dispatch, cap at 2 cycles, then halt
with `gate_verdict{gate=g6, verdict=ABSTAIN, abstain_reason="dispatch_failure"}` —
was delivered nowhere, because the orchestrator's step 10 deferred the batch
verdict to `record/return-shape.py`'s `[ivy-gate]` directive. The hook-review
`record/` review (2026-09-18) found that stale. Step 8 of the G6 block in
`skills/ivy/SKILL.md`, which loads on `Skill()`, carries exactly that ABSTAIN
routing. **Since 2026-09-23 the `[ivy-gate]` line reaches the model** — the
count moved from SubagentStop to `PostToolUse:Agent`, which delivers
`additionalContext` (hook-review ticket 27's R2 and R6, landed by ticket 42) —
so step 8 routes on that line and aggregates the three returns itself only
when no line came with the third return. A critic in the background is the
exception: it is counted at its SubagentStop, whose line reaches the user only,
so step 8 then reads the verdict in the journal.

Keep this file in step with those when a routing rule changes. The verdict
*semantics* also ship on every `.ivy` edit via the iron-law card in
`hooks/scripts/workspace/scope.py`.
</purpose>

<context>
The plugin runs adversarial quality gates G0-G8 across plan-mode (G0),
plan-fidelity (G0b), exploration (G1), modeling (G2), test-spec (G3),
verification (G4), trace-analysis (G5), knowledge-capture (G6),
triage-diagnosis (G7), and triage-repair-verify (G8). Every gate dispatch
returns one of three verdicts. The verdict severity system is documented
in `output-styles/ivy-guided.md` § "Citation and formatting"; this rule
expands the calibrated meaning of each verdict and the cross-rule
constraints that bind it.

The previous version of this paragraph said the rule "loaded via
`paths: ["**/skills/*/SKILL.md"]` so any skill activation brings the calibrated
semantics into context". **A `paths:` glob fires on a Read, never on `Skill()`**,
so skill activation brought nothing; only a maintainer reading a `SKILL.md` did.

It also claimed to be referenced by all six ops-skills. Counted 2026-09-09:
**three do** — `refine-ops`, `experiment-ops`, `triage-ops`. `scaffold-ops`,
`review-ops` and `meta-self-mod-ops` never cited it.

Glossary content for `SOUND` and `ABSTAIN` is defined in
`skills/refine-ops/references/glossary.md` and promoted here because the same
calibrated semantics apply across all the ops skills, not just refine.
</context>

## Three verdict states

| Verdict | Meaning |
|---|---|
| **SOUND** | Tool result and critic vote agree the property holds. The workflow may proceed past the gate. SOUND is necessary but not sufficient — see `iron-laws.md` for the cross-rule constraints (e.g., `NO_FIX_WITHOUT_VERIFY` requires fresh evidence beyond a SOUND verdict; a SOUND `ivy_verify` may still be invalidated by `STALENESS_RULE` if the include closure changed). |
| **UNSOUND(#NN, reason, file:line)** | Critics identified a violation against catalog pattern `#NN`. Callers MUST resolve the cited `[GAP: #NN]` markers — fix-and-re-verify, or ask the user whether to defer the finding; only the user defers, the record action's `defer` act is written on the answer, and the marker becomes one `# DEFERRED t-<ticket id>` line — before progression. UNSOUND blocks the gate; it does not authorise a skip. Marker emission and resolution lifecycle: `.claude/rules/gap-markers.md`. |
| **ABSTAIN(abstain_reason)** | First-class output signalling insufficient evidence. NOT a synonym for SOUND, WARN, UNSURE, or "proceed cautiously". Callers proceed to their workflow's diagnose phase using `abstain_reason` as the starting hypothesis — they do NOT treat the upstream tool result as authoritative. |

## Workflow-specific ABSTAIN routing

ABSTAIN's calibrated meaning is universal; the routing target is
workflow-specific and stays in the owning skill body:

- **G0b and G1 to G5: every vote that is not SOUND holds the gate.** An ABSTAIN, an UNSOUND,
  and two SOUND against one UNSOUND end the same way: the loop reads the dissent, says what it means for the model, and asks the user accept or fix,
  with no second round of critics. Nothing is dispatched to the refiner, builder, reviewer or
  experimenter on that protocol until the answer, journalled as a `gate_verdict` with
  `vote: user`, releases the hold; `record/agent-dispatch.py` refuses such a dispatch past one.
  Runtime copy: `skills/ivy/SKILL.md` § "The hold". A fix then takes the gate's own repair:
  `[GAP: #NN]` markers for G1, G2 and G3; the refine Diagnose phase with `abstain_reason` as the
  starting hypothesis for G4, whose upstream `ivy_verify` is not authoritative; the full artifact
  set for G5, with a caveat naming the trace dimension that could not be attributed, and never a
  report of the run as clean; the three drift options for G0b, override being an accept.
  **An UNSOUND vote of G1 to G5 also opens one GAP work ticket per cited finding, and those
  outlast the answer**: the gate's next fan-out on the file it judged is refused
  (`record/agent-dispatch.py` denies its critics) while any of them is open and not deferred. On
  another file the gate runs. An open G5 ticket refuses every trace review, since each judges the
  folder of a new run, and a ticket whose judged file is not known refuses its gate on every file.
  A ticket clears when it is closed `done` after the repair fixed its finding, or when the user
  defers it; only the user defers. Same runtime copy.
- G7 and G8 join no hold: whether a server is down is not a modelling call, so the
  orchestrator sends triage out again. ABSTAIN on G7 (the diagnosis, before the restart
  question) → triage diagnoses again with broader log capture; cap at 2 consecutive
  ABSTAIN cycles, then the user is asked, stating plainly that the diagnosis is
  unverified and naming what the critics could not establish. Do not present it as
  confirmed — the next thing the user is asked is whether to approve a repair
  based on it. *(Ruled 2026-09-09. This entry previously carried the "halt; do
  NOT present; loop back with `CITATION_FAIL`" text, which is G7's
  **UNSOUND** routing — the two files had assigned the same routing to
  different verdicts, and ABSTAIN means unverified, not refuted, so
  `CITATION_FAIL` evidence may not exist at all.)* ABSTAIN on G8
  (the repair, before it is relayed) → triage runs its recovery check three times and
  the majority stands with no second vote; without one the result is relayed with a caveat
  naming the unverified post-fix indicator. A repair triage itself calls failed gets no
  G8 review: the orchestrator closes its row as a labelled skip.
- `meta-self-mod-ops`: ABSTAIN on either audit of its three-loop →
  the meta agent edits again for the cited issues, then runs both
  audits again.
- **A gate closed again is the same round.** A `gate_verdict` that carries `supersedes` counts the
  late reply of a critic resumed with `SendMessage`; it answers the dispatch of the row it names.
  The last row of such a chain gives the outcome, and the chain counts once: a superseding ABSTAIN
  is no new cycle toward a cap of two.

## Cross-rule constraints

- `iron-laws.md` — `NO_FIX_WITHOUT_VERIFY` binds: a SOUND verdict alone
  does not license a fix-resolution claim; a fresh `ivy_verify` /
  `ivy_compile` result on the edited spec must follow the fix.
  `STALENESS_RULE` binds: a SOUND tool-result is stale if any file in the
  include closure changed since the result's timestamp.
- `gap-markers.md` — UNSOUND verdicts emit `[GAP: #NN]` markers; the
  resolution loop (fix, or the user defers) is documented there.
- `agent-dispatch.md` — gate dispatches use the asymmetric 2-of-3
  vote; on critic dispatch failure (timeout, context exhaustion, partial
  output), the rule's failure-recovery contract applies. Auto-retry
  budgets: Sonnet 90 s, Opus 180 s.
- `output-styles/ivy-guided.md` § "Citation and formatting" — gate verdicts are one of
  three orthogonal severity systems. SOUND/UNSOUND/ABSTAIN does not map
  to PASS/FAIL/WARN (tool-outcome system) or ERROR/WARNING/INFO
  (finding-severity system). An UNSOUND gate verdict may cite multiple
  ERROR-severity findings; an ABSTAIN is not a WARN.
- `journaling-contract.md` §3 — `gate_verdict` is a closed-list journal
  event type with required fields `gate`, `verdict`, `vote`; its optional
  fields are listed in the event table of `journaling-writers.md`.
  `record/return-shape.py` writes it on the third critic return, and one
  more that supersedes it for each late reply it counts. The orchestrator
  writes one itself when the hook could not, and for the user's answer to
  a held gate; critics themselves do NOT write the journal (per contract
  §1).

## Restatement is required, not forbidden

This section used to be an "anti-paraphrase rule" instructing skills never to
restate the verdict meanings, on the premise that this file was in context
whenever they ran. **It was not** (see `<purpose>`), so the rule's effect was to
suppress the only copies that actually reached the model. Dropped 2026-09-09.

Restate freely where a gate fires. What matters is that the restatements stay
true, so these three readings remain wrong wherever they appear:

- "ABSTAIN means proceed cautiously" — ABSTAIN is insufficient evidence, not a
  soft pass and not a WARN.
- "SOUND means done" — SOUND is necessary, not sufficient; `STALENESS_RULE` and
  `NO_FIX_WITHOUT_VERIFY` still bind.
- "UNSOUND can be ignored if minor" — UNSOUND blocks the gate until every
  `[GAP: #NN]` is fixed or the user has deferred it.

When a routing rule changes, update the runtime copy named in the `<purpose>`
table **and** this file in the same change.

<integration
  cited-by="skills/refine-ops, skills/experiment-ops, skills/triage-ops, skills/verification-failures, hooks/scripts/posttooluse/gates/gate_handlers.py (counted 2026-09-09; scaffold-ops, review-ops and meta-self-mod-ops do NOT cite it, despite an earlier version of this attribute claiming all six did)"
  related-rules=".claude/rules/iron-laws.md, .claude/rules/gap-markers.md, .claude/rules/agent-dispatch.md, .claude/rules/journaling-contract.md"
  glossary-source-superseded="skills/refine-ops/references/glossary.md (gate-verdict subset only; MPE / iron law entries remain in the glossary)"/>

### G0 — plan-soundness (per-plan)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | Approved plan is internally consistent (no contradictory assumptions, all referenced files exist, ordering avoids broken intermediate states). | In the same turn, set the plan's workflow at `plan_approved`'s `phase_before_plan` and dispatch its specialist; no other row is written. |
| UNSOUND(#NN, reason, plan-section) | Soundness gap: a missing prerequisite, false assumption, unverifiable claim, or ordering error. | **Halt plan execution.** Surface the gap to user with direct plan quotes; require revision via plan-mode re-entry. |
| ABSTAIN | Critics had insufficient evidence (mixed votes, unreadable plan file, dependency files inaccessible). | Re-dispatch `g-plan-critic` ×3 with refined input. After 2 ABSTAIN cycles, halt and surface. |

### G0b — plan-fidelity (per-action)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | Action conforms to first task of approved plan. | Proceed. Subsequent actions in the same plan task do not re-fire G0b — only the *first* action after `plan_approved` triggers it. |
| UNSOUND(#NN, drift, plan-task) | Action drifted from the plan's first task. The drift cite is mandatory: file path, planned vs observed, and the plan task that was violated. | **Halt next actions.** Surface drift to user with direct code+plan quotes, citing the violated `plan-task`. User options (the only three): (a) **revert** — `git restore <file>` to undo the action, then resume from plan-mode; (b) **override** — an accept: journal it as the hold's answer, `gate_verdict{gate: "g0b", verdict: "sound", vote: "user"}` (the gate id in lower case, as the hold reads it), and continue without the gate, appending nothing else; (c) **return to plan-mode** — keep the action's filesystem effect, but force a fresh plan that incorporates the drift. |
| ABSTAIN | Critics had insufficient evidence (mixed votes, missing CITATION_PASS spot-checks, unreadable file state). | **Held**, no second round: the loop reads the dissent, says what it means for the model, and asks the user accept or fix; the answer, a `gate_verdict` with `vote: user`, releases the hold. The three drift options above are the question; override is an accept. |

### G2 — modeling (per-layer)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | Layer file conforms to verification-failures catalog ranges #200-249 + #250-299 (+ #260-289 if NSCT). | The builder is dispatched for the next layer. |
| UNSOUND(#NN, reason, file:line) | Catalog violation found in the layer file. | Write `[GAP: #NN <reason>]` markers at the cited file:line locations per `.claude/rules/gap-markers.md` (orchestrator only — never let a critic edit the file). Do not proceed to the next layer until each `[GAP:]` is fixed or the user defers it; only the user defers, and the marker then becomes `# DEFERRED t-<ticket id>`. |
| ABSTAIN | Critics could not establish soundness with available evidence. | **Held**, no second round: the loop reads the dissent, says what it means for the model, and asks the user accept or fix; the answer, a `gate_verdict` with `vote: user`, releases the hold. |

### G3 — test-spec (per-test-spec)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | Test spec conforms to catalog ranges #200-208 + #256-259 + #300-399; the coverage result leaves no MUST requirement of the RFC requirement manifest uncovered. | The builder is dispatched to go on; the refiner compiles and verifies the test. |
| UNSOUND(#NN, reason, file:line) | Test spec gap (typically: silently fails to cover a MUST requirement, or over-constrains the generator). | Write `[GAP: #NN <reason>]` markers at the cited file:line locations. Do not proceed until resolved. |
| ABSTAIN | Insufficient evidence to bless the test spec. | **Held**, no second round: the loop reads the dissent, says what it means for the model, and asks the user accept or fix; the answer, a `gate_verdict` with `vote: user`, releases the hold. |

### G4 — verification (per-ivy_verify-result)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | `ivy_verify` replied `**Outcome**: PASS`; no counterexamples; all invariants hold. | The orchestrator relays the pass the refiner returned. |
| UNSOUND(#NN, reason, isolate) | `ivy_verify` replied `**Outcome**: FAIL` (counterexample present, invariant violation, or compile error). | **Held**: on a fix, the refiner is dispatched at its Phase 6 (Diagnose), with the dissent as its hypothesis: read the counterexample, classify the failure pattern (#NN per `verification-failures` catalog), draft a fix candidate. |
| ABSTAIN | Verifier output ambiguous (timeout without counterexample, partial run). | **Held**, no second round: the loop reads the dissent, says what it means for the model, and asks the user accept or fix; the answer, a `gate_verdict` with `vote: user`, releases the hold. The upstream `ivy_verify` result is not authoritative. |

### G5 — trace-analysis (per-IUT-run)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | The streams bear out the run's reported verdict, whichever it is. | The orchestrator relays the result the experimenter returned. |
| UNSOUND(#NN, reason, spec-file:line) | The streams do not bear out the run's reported verdict. The cite must reference the *spec* file:line, not the artifact path — the spec is the mutable target. | **Held**: write `[GAP: #NN <reason>]` markers at the cited spec locations; on a fix, the experimenter analyses the run again. The hardest G5 call is distinguishing real IUT bugs from model bugs; when attribution is genuinely ambiguous, return ABSTAIN rather than commit to an incorrect story. |
| ABSTAIN | Critics could not establish attribution (real IUT bug vs. model bug). | **Held**, no second round: the loop reads the dissent, says what it means for the model, and asks the user accept or fix; the answer, a `gate_verdict` with `vote: user`, releases the hold. Never report the run as clean. |

### G6 — knowledge-capture (per-session)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | At least one candidate learning is novel, load-bearing, and portable enough to capture. | Per-candidate aggregation runs: ≥2 KEEP votes → append `knowledge_captured(...)` event with `confidence=high`; ≥2 DROP → no journal write; ≥2 DEFER (or 1-1-1 split) → AskUserQuestion(KEEP / DROP / SKIP) — KEEP writes with `confidence=user-confirmed`, DROP and SKIP do not write. |
| UNSOUND | No candidate is worth capturing this session (all are either already known, not load-bearing, or too session-specific to generalize). | No `knowledge_captured` events appended; `gate_verdict{gate=g6, verdict=UNSOUND}` is the journal trail for "we considered and rejected". |
| ABSTAIN | Critics could not vote (dispatch failed or all returned ABSTAIN). | Re-dispatch ×3; cap at 2 cycles → halt with `gate_verdict{gate=g6, verdict=ABSTAIN, abstain_reason="dispatch_failure", dispatch_event_id=<the g6 record's event_id>}`; that batch is not offered again, and the next turn end's fresh candidates form the next batch. UX-cost note: G6 dispatches inline on cold-start-eligible session-resume turns (~90s wall-clock). To stop new g6 records, turn the `enable_knowledge_capture` plugin option off, or set `IVY_DISPATCH_G6` to an off spelling (`0`, `false`, `no`, `off`). |

### G7 — triage diagnose (per-diagnosis)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | The diagnosis matches the actual state of the component. | The orchestrator asks the user triage's restart question. |
| UNSOUND(#NN, reason, evidence) | The evidence refutes the diagnosis. | The question is not asked: triage is dispatched to diagnose again from the evidence the critics cite. |
| ABSTAIN | Diagnosis ambiguous (multiple plausible root causes; insufficient evidence to commit). | Triage is dispatched to diagnose again with broader log capture; cap at 2 cycles → the question is asked, labelling the diagnosis unverified and naming what could not be established. Never present it as confirmed: the user's next decision is whether to approve a repair based on it. Delivered by `skills/ivy/SKILL.md`, not by this file. |

### G8 — triage repair-verify (per-repair-result)

| Verdict | Meaning | Routing |
|---|---|---|
| SOUND | The post-fix indicators show that the repair took effect. | The orchestrator relays the result, and dispatches the calling workflow's specialist again when triage names one in `next_dispatch_hint`. |
| UNSOUND | The indicators refute the repair (the original failure, or a new one). | Triage is dispatched to its Reflection Gate with the new evidence. |
| ABSTAIN | Verification result inconclusive (intermittent failure, environmental flake). | Triage runs its recovery check 3×; the majority wins with no second vote. Without one, the result is relayed with a caveat and the user decides. |
