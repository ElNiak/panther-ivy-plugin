# Parallel dispatch — single-message multi-Agent pattern

When dispatching multiple agents that share no state and run independently (e.g., 3 gate critics for an asymmetric vote), invoke them in a SINGLE message with multiple `Agent` tool calls. The harness runs them in parallel; sequential dispatch wastes wall-clock time.

## Pattern

Use the gate's owning critic agent and dispatch it three times. Example for G0 (plan-gate); G0b uses `g-fidelity-critic`, G6 uses `g-knowledge-critic`:

```
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic 1", prompt="<verbatim critic prompt incl. dispatch-context>")
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic 2", prompt="<verbatim critic prompt incl. dispatch-context>")
Agent(subagent_type="panther-ivy-plugin:g-plan-critic", description="G0 critic 3", prompt="<verbatim critic prompt incl. dispatch-context>")
```

A gate the orchestrator drains (G0b, G1 to G5, G7, G8) answers a `gate_dispatched` row, as G6 does, and each description also names that row's `event_id`: `description="G4 critic 1 (dispatch 3f9a1c2b7d4e)"`. The hook binds the tally to that row, and the vote files in that row's home.

Number the critics of every gate, and send them in the order 1, 2, 3: the number is how the hook tells a critic that goes on with the open round from the first one of a new round.

All three calls go in the same assistant turn. Each agent forks its own context with no awareness of the others. Each returns a verdict (SOUND / UNSOUND / ABSTAIN) plus a reason and citation.

## Aggregation

**The tally is mechanical, and its result reaches you.** `hooks/scripts/record/return-shape.py`, registered on `PostToolUse` and `PostToolUseFailure` for the `Agent` tool, counts each critic return against the gate its dispatch `description` names, applies the rule below on the third, writes the `gate_verdict` journal entry, and puts one line in your context in the same turn:

```
[ivy-gate] <G> <OUTCOME> by <n>-of-3 asymmetric vote (<tally>); <action> -- appended to journal at <path>
```

**Route on that line.** A reply the hook cannot read — no verdict of its own (a quoted one does not count), an empty reply, an empty hand-back, a critic that did not complete, or one that errored — is recorded in `<tally>` as `UNREADABLE` and counted as an ABSTAIN vote, and the reply is journalled as `error{pattern: return_shape_violation}`. So a round whose three dispatches the hook recorded closes on its third return, whatever its critics say, and an ABSTAIN decided with an `UNREADABLE` in it carries `abstain_reason: unreadable_reply`. A critic that ended by calling `SubagentHandback` is read from its hand-back, not from the pointer its result shows you. When one report gives several verdicts of its own and they differ, the strictest counts (UNSOUND, then ABSTAIN, then SOUND), and the `gate_verdict` names that critic in `disagreements`.

**A critic in the background votes when it stops.** Claude Code can run a critic in the background, also when you did not ask for it: its call then returns at once, with a launch instead of a report. A launch is no vote. The hook keeps it, says so in one `[ivy-gate] recorded 1 critic launch …` line, and counts the critic's report when the critic stops. No `[ivy-gate]` line reaches you at a stop. So wait until all three have been reported as finished (a hand-back reaches you just before its critic stops, and so before its vote is counted), then read this round's `gate_verdict` in the journal and route on its `verdict`: the next step is the one the rule below and the paragraph after it give. **The journal can still hold an earlier round's.** This round's names your dispatch row in its `dispatch_event_id` and is newer than the launches. For G0, whose `gate_verdict` names no dispatch, and for a second round on the same dispatch row, as G6 has after an ABSTAIN, only the time tells them apart: the line of each launch gives its own in UTC, to compare with the row's `ts`. **The row does not name what the vote of G1 to G5 recorded**, which the closing line would have named: Grep the gate's home, `protocol-testing/<protocol>/.panther-ivy/determinations/` and `tickets/`, for the row's own `event_id`. Each file that holds it is a record of this vote, its stem the id: the determination, the GAP tickets of an UNSOUND vote, or the question ticket of an ABSTAIN. Do this before you ask about a hold; when no file holds it, no record was written, and say so. Count by hand, as below, only when the journal holds no `gate_verdict` for this round, as after a critic that stopped with no report, or one that runs in a process or session of its own. Do not dispatch the critic again while it runs. **A prompt of the user leaves the round open while one of its critics, launched or resumed, has not been seen to stop**, and says so: `[ivy-gate] <G> fan-out kept (<k> of 3 returned): <n> of its critics have not been seen to stop; …`. The owed-gates read still prints such a gate as `owed`: answer the user, and do not fan it out again, because a second fan-out drops the round and its votes. The round ends at a prompt that finds none of its critics running, or no dispatch, resumption or vote of it in the last ten minutes: `[ivy-gate] <G> fan-out abandoned …`, and the gate is then fanned out again.

Until 2026-09-23 this section said "the tally … you cannot see it … count by hand": the count ran on `SubagentStop`, whose context goes to the subagent that stops, never to you, and `systemMessage` never reaches the model (measured 2026-09-09). `PostToolUse` delivers `additionalContext` to the model (hook-review ticket 27's R2 and R6, landed by ticket 42).

**Fallback — count by hand only when no `[ivy-gate]` line came with the third return** (for critics in the background, when the journal holds no `gate_verdict` for this round after the third stop), or the line says `journal append rejected` or `not journalled`, such as `not journalled (no dispatch row bound: <why>)`. The three critic returns land in your own context and the rule below is the specification; count a reply with no readable token as ABSTAIN. **Then check the journal before you write.** Run the owed-gates read again (`skills/ivy/SKILL.md` § "The read"). While it prints this dispatch, by its `event_id`, as `owed`, no `gate_verdict` has landed: append yours. The gate printed as `held` on the same file has its `gate_verdict`, and the gate printed as `owed` on the same file under another `event_id` was dispatched again: append none. A row on another file says nothing of this dispatch. When it prints no row for the gate on the same file, or `no answer:`, it cannot say: a verdict landed, or the dispatch is past two hours, or it is a gate this read never lists (G0 and G6). Then read `ivy_workflow_state(action="get_journal", protocol="<protocol>", last_n=20)`, whose newest rows come last, and append only if no `gate_verdict` for the gate on the same file is newer than its dispatch, or than this round's launches when the row was dispatched before (its `dispatch_event_id` names the dispatch, and so the file); when the reply says it was cut, read the file it names first. **Never append a second `gate_verdict` for the same fan-out**. The full drain procedure is `skills/ivy/SKILL.md` § "Phase 1.4 — Owed gates"; this paragraph exists so a reader who arrives here first does not write a duplicate.

The rule is reproduced below because it is the specification the hook implements — and because the hook cannot act on it: halting and re-dispatching are yours.

Read the three verdicts. The vote is asymmetric: a single UNSOUND citing concrete file:line is informative and overrides quiet majority. Apply this order:

- ≥2 UNSOUND → halt and surface to user via AskUserQuestion (retry, override with rationale, or abandon).
- ≥2 SOUND **and no UNSOUND dissent** (so all three are SOUND, or 2 SOUND + 1 ABSTAIN) → proceed.
- ≥2 ABSTAIN → ABSTAIN; gather more evidence (re-read the artefact, broaden include closure, populate `prior_findings`) and re-dispatch.
- Any other distribution (notably 2 SOUND + 1 UNSOUND, 1 SOUND + 1 UNSOUND + 1 ABSTAIN, etc.) → ABSTAIN; the dissent must be reconciled before proceeding.

The outcome is computed this way for every gate; the step after it is not. For G0b and G1 to G5, every outcome that is not SOUND holds the gate: you read the dissent, say what it means for the model, and ask the user accept or fix, with no second round (`skills/ivy/SKILL.md` § "The hold"). The hook's `[ivy-gate]` line names that step. G7 and G8 send triage out again instead, by the table in `skills/ivy/SKILL.md` § "The gates a phase write records". The halt and the re-dispatch above are G0's and G6's.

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

**A gate critic is never retried on its own.** A critic that returns malformed output, an empty reply, an empty hand-back, or an error has already voted: the hook tallies it `UNREADABLE`, which counts as ABSTAIN, and the gate closes on the third return (a critic in the background that stops with no report gives no vote instead, and the gate stays owed). Re-dispatching that one critic would be a fourth vote: while the gate is open, the retry drops the open round with the votes in it; once the gate has closed, it opens a round that never reaches three. The gate's next fan-out drops that round, or a prompt of the user discards it as abandoned. If the outcome is ABSTAIN, the whole fan-out's ABSTAIN routing applies: gather evidence and re-dispatch all three, within the gate's ABSTAIN cycle cap.

**A resumption is not a retry.** A critic you resume with `SendMessage` is the same agent finishing the one vote it was dispatched to cast. A readable verdict it gives then takes the place of its own `UNREADABLE` vote; a vote that already read a verdict never changes, and no critic has two. While its round is still open, the line of the `SendMessage` says so: the vote changes in the tally when the critic stops, and no line reaches you then. **Wait until that critic is reported as finished before you route on the gate**, also when the `[ivy-gate]` line of the third vote comes first: that line then says `wait for <critic>, resumed and not seen to stop at this vote: …`, in place of `proceed` after a SOUND and before the next step of any other outcome, and the critic's answer closes the gate again. No wait is left when that critic was reported as finished after your message. Then read the round's newest `gate_verdict` in the journal and route on it: one that carries `supersedes` has replaced the one that line gave. Once its fan-out has closed, the gate closes again: the new `gate_verdict` names in `supersedes` the row it replaces, and a new `[ivy-gate]` line comes with that `SendMessage`. Route on the new line. **The message can return while the critic still runs.** Its line then says that the critic has handed back no readable verdict, and the answer is counted when the critic stops, which no line tells you: once that critic and any other you resumed in the round are reported as finished, read in the journal this round's newest `gate_verdict`, and route on it. Each answer that is counted supersedes the row that was the newest then, so with two resumed critics the row that supersedes the one the line names need not be the last. A SOUND can become an ABSTAIN this way, so dispatch no specialist on that protocol before you have read it. It is the same round of three votes, so a superseding ABSTAIN is not another ABSTAIN cycle and does not count toward the gate's cap. When no new row is filed, the earlier outcome stands; in most such cases a line says why the reply was not counted.

For every other parallel dispatch — specialists, `Explore` — `agent-dispatch.md`'s recovery applies: append `agent_dispatch_failure`, auto-retry once for transient failures, then `AskUserQuestion` for retry/skip/abandon if the retry fails.

## An exploration the user picked

A specialist never explores with other agents. When a point is open, it ends with `ask the user: explore <question> with three agents?`, and you ask that without a framing. Only on a yes, dispatch three `Explore` agents in one message, each with the same question, the files the specialist's reply cites, and one role:

| Role | The architecture of a model | The cause of a failure | The quality of a model |
|---|---|---|---|
| Conservative Architect | covers every MUST with full invariants, correctness before speed | layer structure, missing abstractions, assume-guarantee contracts | structure, types, invariants, actions, initialization, organization |
| Pragmatic Engineer | only the layers the first end-to-end test needs, then grow | which transition of the state machine allows the bad state | readiness for a verification run, include resolution, layer coherence |
| Adversarial Auditor | attack surface, edge cases, error paths | other inputs that trigger it: a symptom, or a deeper fault | edge cases, assumptions in the spec, asserted states nothing reaches |

Aggregate the three yourself, then dispatch the specialist again with their findings in `prior_findings`. On a no, dispatch it again without them, and say so in the prompt.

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
