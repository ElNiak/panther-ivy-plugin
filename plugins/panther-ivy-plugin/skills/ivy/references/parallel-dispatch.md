# Parallel dispatch — single-message multi-Agent pattern

When dispatching multiple agents that share no state and run independently (e.g., 3 gate critics for an asymmetric vote), invoke them in a SINGLE message with multiple `Agent` tool calls. The harness runs them in parallel; sequential dispatch wastes wall-clock time.

## Pattern

Use the gate's owning critic agent and dispatch it three times. Example for G0 (plan-gate); G0b uses `g-fidelity-critic`, G6 uses `g-knowledge-critic`:

```
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic", prompt="<verbatim critic prompt incl. dispatch-context>")
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic", prompt="<verbatim critic prompt incl. dispatch-context>")
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic", prompt="<verbatim critic prompt incl. dispatch-context>")
```

A gate the orchestrator drains (G0b, G1 to G5) answers a `gate_dispatched` row, and each description also names that row's `event_id`: `description="G4 critic 1 (dispatch 3f9a1c2b7d4e)"`. The hook binds the tally to that row, and the vote files in that row's home.

All three calls go in the same assistant turn. Each agent forks its own context with no awareness of the others. Each returns a verdict (SOUND / UNSOUND / ABSTAIN) plus a reason and citation.

## Aggregation

**The tally is mechanical, and its result reaches you.** `hooks/scripts/record/return-shape.py`, registered on `PostToolUse` and `PostToolUseFailure` for the `Agent` tool, counts each critic return against the gate its dispatch `description` names, applies the rule below on the third, writes the `gate_verdict` journal entry, and puts one line in your context in the same turn:

```
[ivy-gate] <G> <OUTCOME> by <n>-of-3 asymmetric vote (<tally>); <action> -- appended to journal at <path>
```

**Route on that line.** A reply the hook cannot read — no `VERDICT_*` token, an empty reply, a critic that did not complete, or one that errored — is recorded in `<tally>` as `UNREADABLE` and counted as an ABSTAIN vote, and the reply is journalled as `error{pattern: return_shape_violation}`. So a fan-out always closes on its third return, and an ABSTAIN decided with an `UNREADABLE` in it carries `abstain_reason: unreadable_reply`.

Until 2026-09-23 this section said "the tally … you cannot see it … count by hand": the count ran on `SubagentStop`, which takes no `hookSpecificOutput`, and `systemMessage` never reaches the model (measured 2026-09-09). `PostToolUse` delivers `additionalContext` to the model (hook-review ticket 27's R2 and R6, landed by ticket 42).

**Fallback — count by hand only when no `[ivy-gate]` line came with the third return,** or the line says `journal append rejected` or `not journalled`, such as `not journalled (no dispatch row bound: <why>)`. The three critic returns land in your own context and the rule below is the specification; count a reply with no readable token as ABSTAIN. **Then check the journal before you write.** `owed_gates(journal, session_id=<this session>)` tells you whether a `gate_verdict` for this fan-out already landed. Append one only if it did not, and **never append a second `gate_verdict` for the same fan-out**. The full drain procedure is `skills/ivy/SKILL.md` § "Phase 1.4 — Owed gates"; this paragraph exists so a reader who arrives here first does not write a duplicate.

The rule is reproduced below because it is the specification the hook implements — and because the hook cannot act on it: halting and re-dispatching are yours.

Read the three verdicts. The vote is asymmetric: a single UNSOUND citing concrete file:line is informative and overrides quiet majority. Apply this order:

- ≥2 UNSOUND → halt and surface to user via AskUserQuestion (retry, override with rationale, or abandon).
- ≥2 SOUND **and no UNSOUND dissent** (so all three are SOUND, or 2 SOUND + 1 ABSTAIN) → proceed.
- ≥2 ABSTAIN → ABSTAIN; gather more evidence (re-read the artefact, broaden include closure, populate `prior_findings`) and re-dispatch.
- Any other distribution (notably 2 SOUND + 1 UNSOUND, 1 SOUND + 1 UNSOUND + 1 ABSTAIN, etc.) → ABSTAIN; the dissent must be reconciled before proceeding.

The outcome is computed this way for every gate; the step after it is not. For G0b and G1 to G5, the gates Phase 1.4 drains, every outcome that is not SOUND holds the gate: you read the dissent, say what it means for the model, and ask the user accept or fix, with no second round (`skills/ivy/SKILL.md` § "The hold"). The hook's `[ivy-gate]` line names that step. The halt and the re-dispatch above are G0's and G6's.

## Findings are aggregated separately from the vote

Each critic also returns a `FINDINGS:` list — every candidate it saw, with a severity and a
confidence, including ones below its own `UNSOUND` bar. **You are the downstream filter those lists
are written for**, which is why the rubrics tell critics not to pre-filter: that judgement is made
once with all three lists in view, rather than three times in isolation where a dropped finding is
simply lost. The lists do not touch the tally — `record/return-shape.py` reads only the `VERDICT_*`
token.

Union the three, dedupe on `file:line` + id, and surface any ERROR-severity finding to the user even
when the gate proceeds — proceeding is a statement about the gate, not a claim that nothing was
found. On ABSTAIN read them first: they usually name the evidence gap a re-dispatch has to close. Do
not write them into `gate_verdict.patterns`, which records what the *verdict* cites.

## Verbatim critic prompt requirement

Each critic gets the EXACT same prompt — no per-agent adaptation. The prompt must include the populated `<dispatch-context>` block per the agent's body and `agent-dispatch.md`. Verbatim spawn prompts are the asymmetric-vote discipline: any per-agent adaptation biases the vote.

## Failure recovery

**A gate critic is never retried on its own.** A critic that returns malformed output, an empty reply, or an error has already voted: the hook tallies it `UNREADABLE`, which counts as ABSTAIN, and the gate closes on the third return. Re-dispatching that one critic would be a fourth vote: once the gate has closed, the retry opens a fresh tally that never reaches three and is discarded as abandoned at the next user prompt. If the outcome is ABSTAIN, the whole fan-out's ABSTAIN routing applies: gather evidence and re-dispatch all three, within the gate's ABSTAIN cycle cap. (Until 2026-09-23 this section sent a failed critic through `agent-dispatch.md`'s auto-retry-once; hook-review ticket 27's R4, landed by ticket 42.)

For every other parallel dispatch — specialists, `Explore` — `agent-dispatch.md`'s recovery applies: append `agent_dispatch_failure`, auto-retry once for transient failures, then `AskUserQuestion` for retry/skip/abandon if the retry fails.

## When NOT to use

- Sequential dependencies (output of agent A feeds agent B): use sequential dispatch.
- Single-perspective tasks (one critic suffices): single Agent call.
- Workflow agents (specialist agents that perform work, not vote): single Agent call per dispatch.

## Per-candidate aggregation (G6 only)

`g-knowledge-critic` returns a per-candidate `KEEP / DROP / DEFER` list in addition to the per-batch `VERDICT_*`. Aggregation runs at two levels:

**Per-batch VERDICT (gate-level):** apply the asymmetric-vote rule above (≥2 SOUND / ≥2 UNSOUND / ≥2 ABSTAIN / mixed → ABSTAIN).

**Per-candidate vote (within a SOUND batch):** aggregate KEEP / DROP / DEFER across the three critics for each individual candidate:

- ≥2 KEEP → write `knowledge_captured(...)` with `confidence="high"`.
- ≥2 DROP → no journal write; candidate dropped silently.
- ≥2 DEFER → DEFER the candidate.
- 1-1-1 split (one of each) → DEFER (consistent with the asymmetric-vote convention that mixed votes resolve to ABSTAIN at gate level).

For DEFERred candidates, surface an `AskUserQuestion` in the same orchestrator turn with three options: KEEP (writes `knowledge_captured(...)` with `confidence="user-confirmed"`), DROP (no write), or SKIP (no write; candidate NOT added to the dedup set, so a future G6 invocation may re-vote on it). SKIP is the conservative default for "I'm not sure right now".
