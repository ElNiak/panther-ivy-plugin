# Journaling Contract

Canonical contract for how every routable surface in the panther-ivy-plugin maintains the workflow
journal at `.panther-ivy/workflow-journal.yaml` and the active-workflow YAML at
`.panther-ivy/active-workflow`. Load-bearing: ops-skills, the orchestrator, hook scripts and the
cleanup script all converge on the rules below.

This file has no `paths:` frontmatter, so it auto-loads on the first Read of any file in the plugin
tree. **Keep it short — every word here is resident for the whole session.** Two companions carry
what is not needed on every turn:

- `.claude/rules/journaling-writers.md` — the full event registry, the hook-output prefix
  table, and the failure-mode detail. For anything that *writes* an event. Delivered to specialists
  by the SubagentStart directive and to maintainers by a `hooks/**` glob.
- `.claude/rules/journaling-internals.md` — write locking, rotation, session ownership, the
  PROJECT.md schema, the session-activity flag and the statusline's per-session files. Maintainer-only.

If this file is missing, unreadable, or stripped of a required section header, the SessionStart
precondition hook (`journaling/contract-check.py`) reports `[ivy-contract] BROKEN` on the hook
protocol (user line plus model context) and exits 0; the plugin still loads. (Until 2026-09-22 this
said it "exits 2 and blocks the plugin from loading"; the runtime never honoured that — hook-review
tickets 25 and 32.) The SubagentStart injection hook (`journaling/contract-inject.py`) emits only a ~1.7 KB directive naming
this file and the writers companion, plus the `[ivy-format]` citation and severity card (subagents
never see the output style); it never injects either body, and never exits non-zero.

## 1. Surface taxonomy

**Where a row goes** (journal map ticket 06, landed by 16 on 2026-09-22): a row is filed in the
**home** of the workflow it belongs to — `protocol-testing/<protocol>/.panther-ivy/` for the
protocol the writer names, or the flag this session owns — never by the workspace's `active_group`
and never by the artifact's path. Work that concerns no protocol lives in the **plugin home**,
`protocol-testing/.panther-ivy/`, addressed as `protocol="plugin"`. Every engine write (`set`,
`clear`, `set_build`, `append_journal`) requires `protocol` and is refused without it; hook writers
resolve through `WorkflowContext.current(protocol, session_id)`; readers sweep every home with
`find_active_flags()`. One session owns one flag: a `set` in another home supersedes it.

| Surface | Writes journal? | Writes active-workflow YAML? |
|---|---|---|
| `skills/ivy/SKILL.md` (orchestrator) | YES — `plan_approved` (delegated to plan-mode rule), `knowledge_captured` (after G6 SOUND), `progress` with `kind: "classification"` (one for each prose turn it shows a typed twin), `progress` with `kind: "candidate_learning"` (its Knowledge Gate, when a turn taught one); `workflow_ended {abandoned}` through `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned")` on the warm-resume Idle choice and on a typed `/ivy stop` | YES — `set` on dispatch; the matching ops-skill clears at terminal |
| `skills/{scaffold,refine,experiment,review,triage,meta-self-mod}-ops/SKILL.md` | YES — `phase_transition`, `progress`, `gate_verdict` (for hook-internal G4/G5), `error`; a choice the model settles goes through the record action, which writes the `decision` pointer row | The orchestrator wrote `set` before dispatch; ops-skill clears at terminal |
| `skills/{methodology,ivy-syntax,ivy-toolkit,specification-patterns,propagation-patterns,apt-attack-patterns,verification-failures,reference-drift}/SKILL.md` | NO (knowledge and maintainer-audit skills are read-only references) | NO |
| `agents/ivy-{refiner,experimenter,builder,reviewer,triage,meta}-agent.md` | NO directly — invokes its preloaded ops-skill which writes | NO directly |
| `agents/g-{plan,fidelity,knowledge}-critic.md` | NO — returns `VERDICT_*` (or `KEEP/DROP/DEFER` for `g-knowledge-critic`); `record/return-shape.py` tallies the three and writes the single `gate_verdict` | NO |
| `commands/{nct-health,nct-iut-test}.md` | YES via the underlying ops-skill (triage / experiment) | YES via the underlying ops-skill |
| Hook scripts | YES — `session_start` (`cleanup/stale-workflow.py`, only on actual resume), `turn_end` (`record/turn-end.py`, on every Stop while a workflow is active — the row named `session_end` until 2026-09-21; old rows keep that name when read), `workflow_ended {expired}` (`cleanup/stale-workflow.py`, written inside `clear_active_workflow` on the stale-clear — never a `session_start` there, since 2026-09-21), `gate_dispatched` (`posttooluse/gates/run-gate.py --id g0b\|g2\|g3\|g5` via `posttooluse/gates/gate_handlers.py`, `record/workflow-error.py` for G4, `record/g1-blueprint-done.py` for G1 when an accepted `set` ends the builder's blueprint phase (`workflow="build"`, `phase="2"`), `record/turn-end.py` for G6 at a turn end with a fresh batch while knowledge capture is on — the orchestrator writes neither since hook-review ticket 33), `error` (`record/workflow-error.py`), `progress{kind: mcp_retry}` (`mcp/retry.py`), `progress{kind: agent_dispatch_start}` (`record/agent-dispatch.py`, at a specialist's dispatch; `agent_dispatch_failure` is caller-written, not hook-written — per `.claude/rules/agent-dispatch.md`), `gate_verdict` (`record/return-shape.py`, on the third verdict of a G0/G0b/G6 critic fan-out — see §6), `gate_dispatched` for **g0, g7 and g8** (`record/agent-dispatch.py`'s `_JOURNALLED_GATES`, on the first critic of each fan-out; this cell said "g0 only" until 2026-09-22, hook-review ticket 21), `decision` as a determination's pointer row and `ticket_opened` (`record/askuserquestion.py`, for each framed question the user answered, left open or dismissed (a dismissal read from the transcript at the next prompt or the session's end), in the home the framing names or the session's own; and `record/return-shape.py`, for what a G1–G5 vote settled, in the home of the dispatch the vote answers — §6.2) | `cleanup/stale-workflow.py` clears stale; no other hook writes |

`progress{kind: fix_attempt}` is written by `refine-ops/SKILL.md` Phase 7 (the fix-attempt counter loop), not by a hook. Attribution matters when grepping the journal for diagnostic context.

`record/turn-end.py` (Stop) and `render/summary/main.py` (SessionEnd) gate their output on a **per-session activity flag** (`journaling-internals.md` §11); the SessionEnd summary also accepts this session's own journal rows or ivy-tools calls as activity, so a flag kept where that run does not look cannot hide a session's work. With no activity they emit an `[ivy-noop]` confirmation and return without journal writes or lint output. The activity flag is **not** a journal event; it is a side-channel state file documented in `journaling-internals.md` §11.


## 2. Per-turn lifecycle (decision tree)

```dot
digraph journaling_lifecycle {
  rankdir=LR;
  user_turn      [shape=doublecircle, label="user turn arrives"];
  plan_mode      [shape=diamond, label="plan-mode\nactive?"];
  plan_branch    [shape=box, label="plan-authoring branch\n(per plan-mode.md);\nPhase 1.5 SKIPPED"];
  orch_phase1    [shape=box, label="orchestrator Phase 1\nread active-workflow YAML\nread journal last_n=20"];
  plan_check     [shape=diamond, label="fresh\nplan_approved?"];
  plan_gate      [shape=box, label="G0 PLAN GATE\n1. g-plan-critic x3\n2. on SOUND: ivy_workflow_state(set,\n   plan's workflow, phase_before_plan)\n3. dispatch matching agent"];
  cold_start     [shape=box, label="COLD START\n1. classify intent from prompt\n2. ivy_workflow_state(set, target, '0')\n3. dispatch matching agent"];
  agent_run      [shape=box, label="subagent runs ops-skill\n(SubagentStart hook injects\nthis contract,\ngated by agent_type)"];
  ops_writes     [shape=box, label="ops-skill writes:\nphase_transition / decision /\nprogress / gate_verdict / error"];
  terminal_check [shape=diamond, label="phase done?"];
  terminal       [shape=box, label="ops-skill terminal HARD-GATE\n1. clear_active_workflow(outcome)\n   -> writes workflow_ended\n2. emit terminal-state msg\n3. reply names the next step"];
  return         [shape=box, label="orchestrator returns to user;\nturn ends"];

  user_turn -> plan_mode;
  plan_mode -> plan_branch [label="yes"];
  plan_mode -> orch_phase1 [label="no"];
  plan_branch -> return;
  orch_phase1 -> plan_check;
  plan_check -> plan_gate  [label="yes"];
  plan_check -> cold_start [label="no"];
  plan_gate -> agent_run;
  cold_start  -> agent_run;
  agent_run -> ops_writes;
  ops_writes -> terminal_check;
  terminal_check -> terminal [label="yes"];
  terminal_check -> ops_writes [label="no, continue phase"];
  terminal -> return;
}
```


### PROJECT.md and warm-resume

`protocol-testing/<protocol>/PROJECT.md` is a derived per-protocol snapshot the orchestrator reads at
session entry. Warm-resume's "is this workflow finished" test is `mode != "idle"` alone, and `mode`
derives from whether `.panther-ivy/active-workflow` is present — every ops-skill clears that file at
its terminal HARD-GATE (§5), so the file's presence is what distinguishes an interrupted workflow
from a finished one. PROJECT.md is never hand-edited. Schema, regeneration trigger and failure modes:
`journaling-internals.md` §10.

## 3. Event payload schemas

The event-type list is **closed**: an unknown type is rejected without a write (the hook's
`append_journal_event` returns False and warns via `push_warning`; the MCP tool returns an
`error_response`). A known type missing a required field warns but is still written.

**The full registry lives in `.claude/rules/journaling-writers.md` §3.** Read it before
writing any event type not listed below. The three types the main-thread orchestrator writes itself
are kept here so it never needs that file:

| Event type | Required | Optional |
|---|---|---|
| `plan_approved` | `workflow` (caller), `phase_before_plan`, `plan_file` (abs path) | `supersedes` (list) |
| `knowledge_captured` | `rule_file`, `summary` | `g6_cycle`, `kept_count`, `dropped_count` |
| `progress` (how a prose turn was classified, or a candidate learning) | `kind` (`"classification"` or `"candidate_learning"`; the knowledge-capture extractor reads only the second), `summary` | `context`, `prompt_excerpt` (the opening of the user's message, at most 512 bytes), `twin`, `route`, `corrects` (the `event_id` of the row this one overrides) |

The orchestrator never appends `decision`: that row is a determination's pointer, written by the determination's own writer (the record action, the question recorder or the gate tally writer).

`workflow_ended` (`outcome`, `workflow`, `last_phase`; optional `idle_for_s`, `detail`) is **never
appended directly**: the clear writes it — `ivy_workflow_state(action="clear", protocol="<protocol>", outcome=…)` and the
hook library's `clear_active_workflow(outcome=…)` — so no caller can end a workflow without the
journal recording why (§5). `context_switch` was retired on 2026-09-21: nothing had written it since
2026-04-28, and its archived rows stay readable because the registry is consulted only on writes.
`pending_dispatch` and `workflow_resumed` were retired with the orchestrator's last instruction to
write them: after a SOUND plan gate it sets the plan's workflow and dispatches in the same turn.
Their archived rows stay readable the same way, read back exactly as written.

Every row's envelope is `{ts, type, workflow, phase, payload, event_id, session_id}` on both
surfaces. `session_id` is the bare Claude Code id of the session that wrote the row, or `null`: hook
writers take it from the hook payload; the engine writes `null` and returns the `event_id`(s) it
wrote, and the PostToolUse hook `record/journal-stamp.py` stamps those rows (journal map tickets 02
and 14, 2026-09-21). `null` reads as "not mine" — never as a match.

Adding a new event type requires editing `_VALID_EVENT_TYPES` and `_EVENT_PAYLOAD_SCHEMA` — and
`_EVENT_VALUE_ENUMS` for any field whose value is drawn from a fixed list, whoever picks it,
`_FIELD_SHAPES` for any field that must be a path or a list of references (a failing value or
element is warned about and written as `null`; journal map ticket 15) — in **both**
`hooks/scripts/lib/workflow_state/context.py` and `ivy_lsp/mcp/tools/workflow_state.py`, the registry
table in `journaling-writers.md`, and the corresponding case in
`tests/test_journal_schema_validation.py` plus its ivy-lsp mirror — in the same change.

## 4. Idempotency, plan-mode, and concurrency

When plan mode is active (detected per `plan-mode.md` § Detection signals), the orchestrator's
Phase 1.5 is skipped entirely and it drops to plan authoring. The `plan_approved` row it appends
before `ExitPlanMode` is what the next turn's G0 plan-gate reads; nothing else crosses the turn.

Write locking (§4.2), session ownership of the active-workflow file (§4.3) and journal rotation
(§4.4) are in `journaling-internals.md`. The one rule a caller must know: **every journal writer goes
through `append_journal_event`**, which holds an advisory `flock`; a writer that bypasses it races
the ones that do, and a racing write is silently dropped.

## 5. Terminal-state HARD-GATE (every ops-skill)

Before ending its turn, every ops-skill MUST do exactly this in this order:

1. `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`. The clear itself appends `workflow_ended` with that `outcome`, so the journal records *why* every workflow ended: `completed` here; `abandoned` on the abandon paths in `agent-dispatch.md` and `mcp-tool-reliability.md` and on the warm-resume Idle choice; `expired` and `superseded` are computed by the stale-clear hook and by `set` over a different live workflow, never passed by a skill. A clear with no `outcome` still clears, writes `unspecified` and warns — a refused clear would leave the zombie flag the event exists to end. Optional `detail="<free text>"` rides beside the outcome, capped at 500 characters.
2. Emit the user-facing terminal-state message in the format `[ivy-{workflow}] {phase} {verdict}.` (§8).
3. END TURN — do not `Skill()` into another ops-skill, do not `Agent()` dispatch.

What should run next goes in the reply's `next_dispatch_hint` (§6.1), `null` when the work is complete; the orchestrator reads it and dispatches. Direct `Skill()` or `Agent()` calls between ops-skills are forbidden — the orchestrator owns dispatch.

Per `.claude/rules/skill-conventions.md` and the project's `feedback_autoload_rule_no_pointer_stub`, ops-skill bodies (scaffold-ops, refine-ops, experiment-ops, review-ops, triage-ops, meta-self-mod-ops) retain only their per-workflow Terminal sections with concrete `next_dispatch_hint` examples. The abstract HARD-GATE rule above lives only in this contract document; it is not duplicated in the ops-skill bodies.


## 6. Subagent return shapes (canonical)

Two existing shapes are canonical for plugin subagents. New plugin agents MUST match one of them.

**These are now read back.** `hooks/scripts/record/return-shape.py` validates a specialist's reply
against §6.1 and the auditor's against §6.3 on `SubagentStop`, and a critic's against §6.2 on
`PostToolUse:Agent` / `PostToolUseFailure:Agent` (since 2026-09-23, where it also tallies the vote —
§6.2), and on a non-conforming reply emits
`[ivy-return]` and — when a workflow is active — appends
`error{pattern: "return_shape_violation", agent, contract_section, violations}`. Until 2026-09-07
nothing checked either shape: the orchestrator consumes the reply as prose, so an agent that omitted
`next_dispatch_hint` or invented a `gate_status` was indistinguishable from one that complied, and
the divergence surfaced later as a dispatch that failed to chain.

The check reports and does not block, deliberately. On either event the agent has already run and its
work is already on disk, so refusing the reply would achieve nothing; what is achievable is that the
violation is visible in the transcript and durable in the journal. It is tolerant about framing (JSON
inside prose or a fence is fine) and strict about content, and an empty specialist or auditor reply
is not a violation — 184 of 503 archived SubagentStop records carry no message at all. **An empty
critic reply is one** (§6.2): it cannot vote, so it is tallied `UNREADABLE` and journalled.

### 6.1 Specialist agents

`agents/ivy-{refiner,experimenter,builder,reviewer,triage,meta}-agent.md` all return:

```
Return ≤ 800 words total. JSON shape:
{
  "claim": "1-3 sentence verdict — what was attempted, outcome, gate state (≤ 60 words)",
  "evidence_paths": ["protocol-testing/<file>:<line>", "..."],   // ≤ 6 entries
  "gate_status": "SOUND | UNSOUND | ABSTAIN | NOT_APPLICABLE",
  "next_dispatch_hint": "≤ 30 words; null if work is complete",
  "tool_invocations": 0   // integer count, no transcript
}
```

The orchestrator reads `claim` and `next_dispatch_hint` to drive its next dispatch; `evidence_paths` and `tool_invocations` are surfaced to the user; `gate_status` reflects the most recent gate verdict relevant to the agent's run.

**`evidence_paths` is not restricted to `protocol-testing/`.** The example above shows spec paths because five of the six specialists cite specs, but `ivy-experimenter-agent` cites run artifacts — `outputs/<exp_id>/<file>:<line>`, the IUT log, the pcap, `test_results.yaml` — and that is correct, not drift. Its evidence for a trace verdict *is* the run output; pointing at a spec line instead would cite something the run did not produce. The rule the field encodes is "a path a reader can open to check the claim", and the exemplar is one specialist's instance of it, not its definition.

The orchestrator does NOT use the return shape to learn which journal events the agent's ops-skill wrote — it reads the journal directly. The journal is the single source of truth; the return shape is a verdict summary, not a write log.

### 6.2 Critic agents

The three gate critics return a `VERDICT_*` line. The block below is the **advisory** template for
it — the shape to reach for, not a schema to conform to. What is actually required is the
`VERDICT_SOUND` / `VERDICT_UNSOUND` / `VERDICT_ABSTAIN` token, which is the only part
`record/return-shape.py` reads back and the only part the 2-of-3 vote needs.

**Canonical is the underscore; the validator also tolerates `VERDICT: <value>` since 2026-09-11.**
That tolerance is not a second contract — it is a failure mode being downgraded. The ten rubrics under
`skills/ivy/references/critic_prompts/` printed the colon form while `VERDICT_RE` matched only the
underscore, so a critic obeying its own rubric produced a reply the tally could not parse: the gate
then **silently never finished**, because `is_complete()` never saw a third verdict. Three of six live
fan-outs wrote no `gate_verdict` at all (map #3, ticket 09, finding 4). The rubrics now emit the
canonical token and `tests/test_critic_rubric_verdict_tokens.py` keeps them there; the parser stays
forgiving so the next drift degrades to "tallied anyway" instead of stalling a gate in silence. The three critics do
**not** return one identical shape, and that is the ruled-correct state rather than drift to be
tidied away:

```
VERDICT_<value>(#0X, "<reason>", "<scope>")

Reasoning:
- <evidence 1>
- <evidence 2>

Recommendation (only on UNSOUND):
- <specific fix>
```

`g-knowledge-critic` additionally emits a per-candidate `KEEP / DROP / DEFER` list before the per-batch VERDICT.

**Its UNSOUND carries two fields, not three, and that is correct.** It returns
`VERDICT_UNSOUND(#0X, "<reason>")` with no `"<scope>"`, because its verdict is *per-batch* — a
judgement about the whole set of candidate learnings — and a batch has no single file:line scope to
name. The template's third field assumes a verdict about one artifact, which is true of the other
two critics and false of this one. Requiring a `<scope>` here would force it to invent one.

Only `g-plan-critic` carries an `## Output Format` section in its body; the other two do not. That
is a consequence of the template being advisory, not an omission to fix.

`record/return-shape.py`, registered on `PostToolUse` and `PostToolUseFailure` for the `Agent` tool, counts each critic return into the tally of the gate its dispatch `description` names, aggregates the three via the 2-of-3 vote in `references/parallel-dispatch.md`, and writes the single `gate_verdict` event. The orchestrator must NOT append a second `gate_verdict` for the same fan-out. **For G1–G5 it is also the gate tally writer** (`lib/workflow_state/gate_records.py`): each return keeps its verdict line, `resolvedModel` and reply (preserved as an agent reply), and after the `gate_verdict` it writes a gate determination for a SOUND or UNSOUND vote (its pointer is a `decision` row), a work ticket per distinct `#NN` at `file:line` an UNSOUND vote's replies cite, or a question ticket for an ABSTAIN, each with a `ticket_opened` row whose opener is the `gate_verdict`. G0, G0b, G6, G7 and G8 write no record.

**A vote files in the home of the dispatch it answers.** When the first critic of a G0b, G1–G5 or G6 fan-out is dispatched, `record/agent-dispatch.py` binds the tally to its `gate_dispatched` row: the row whose `event_id` the `description` names (`G4 critic 1 (dispatch <event_id>)`), else this session's one unpaired, still-owed dispatch of that gate across every home. The preserved replies, any violation row, the `gate_verdict` (which carries `dispatch_event_id`) and the gate's records go to that row's home with its `workflow` and `phase`, whatever flag is live by then. A fan-out bound to nothing writes nothing, and its line ends `not journalled` with `no record written (no dispatch row bound: <why>)`. G0, G7 and G8 file in the home of the flag this session owns.

**Unreadable replies vote ABSTAIN.** A reply with no `VERDICT_*` token — including an empty one — a critic whose result is not `completed`, and a critic that errored (`PostToolUseFailure`) are each tallied as the literal `UNREADABLE`, counted as ABSTAIN by the vote, and journalled as `error{pattern: "return_shape_violation", contract_section: "§6.2"}`. The `tally` field keeps `UNREADABLE` as recorded; `vote` counts it as ABSTAIN; a verdict of ABSTAIN reached with an `UNREADABLE` in the tally carries `abstain_reason: "unreadable_reply"`. So a fan-out always closes on its third return. Until 2026-09-23 an unreadable reply was never tallied and its gate stalled at two of three with no verdict; the probe `gate-fanout-unreadable-RED2-e94f204` recorded exactly that (hook-review ticket 27's R4 and R8, landed by ticket 42).

**The hook's `[ivy-gate]` line reaches the orchestrator, and the orchestrator routes on it.** On the third return the hook emits `[ivy-gate] <G> <OUTCOME> by <n>-of-3 asymmetric vote (<tally>); <action> -- appended to journal at <path>` as `systemMessage` for the user **and** `additionalContext` for the model; `PostToolUse` delivers the latter in the same turn. **This section said the opposite until 2026-09-23** — "the orchestrator has to run that vote itself" — and was right then: the count ran on `SubagentStop`, which is absent from `_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`, and `systemMessage` never reaches the model (measured 2026-09-09 by two contained `claude -p` probes). Hook-review ticket 27's R2 and R6 moved the count (landed by ticket 42).

**Fallback:** if no `[ivy-gate]` line came with the third return, or it says the journal append was rejected or not journalled, the orchestrator aggregates the three returns itself — they land in its own context, and the vote is specified in `skills/ivy/references/parallel-dispatch.md` — and writes the `gate_verdict` only after checking the journal holds none. The two steps the hook can never perform — halting to ask the user, and re-dispatching — are always the orchestrator's.

**An abandoned fan-out is discarded, not completed.** A tally still short of three when the next user prompt arrives is discarded by `prompt/style.py` (UserPromptSubmit) with no `gate_verdict`, and both the user and the model are told `[ivy-gate] <G> fan-out abandoned (<k> of 3 returned); tally discarded, gate still owed`. The gate stays owed and is re-fanned from an empty tally. No age guard is needed: a prompt queued while critics run fired `UserPromptSubmit` only after every critic had returned (one headless measurement, ticket 42 Step 0.2; an interactive queue is unmeasured). Hook-review ticket 27's R5, landed by ticket 42.


### 6.3 The blind read-back auditor

`agents/ivy-readback-auditor.md` returns **prose**: ordinary English describing what one predicate
literally asserts, given comment-masked Ivy source and nothing else.

```
<two to five sentences of prose, longer when the predicate needs it>
```

It fits neither shape above, and the difference is not cosmetic — **it renders, it does not judge**.
A rendering is an input to a comparison a human performs; a verdict is the comparison. The auditor
never sees the requirement its predicate is supposed to implement, so it is not merely discouraged
from judging, it is structurally unable to.

Three fields the other two shapes carry are therefore **forbidden here, not optional**:

- **no verdict** — no `VERDICT_SOUND` / `VERDICT_UNSOUND` / `VERDICT_ABSTAIN` token;
- **no confidence score**;
- **no `gate_status`**.

Also no headings, no bullet lists, no recommendation, and **no word cap** — unlike §6.1's 800, the
auditor's own prompt says to go longer when a predicate needs it, because several conjuncts plus a
quantifier range plus a construct note plus a vacuity note do not compress into five sentences, and
compressing them is exactly where literalness dies.

**The auditor takes no part in any 2-of-3 vote.** It is not dispatched three times, no fan-out
aggregates it, and `record/return-shape.py` must never tally it. The hooks enforce that by kind, not
by description: `record/agent-dispatch.py` opens a tally only for a `critic`-kind dispatch, and
`record/return-shape.py` counts only a `critic`-kind return, so an `auditor` feeds no gate whatever
its description says. Until 2026-09-23 this paragraph warned that a read-back under a gate-shaped
description (`gate_from_description` word-boundary-matches `G` followed by a digit) would make
`pending_gate()` see two open gates and stop tallying every real gate; `pending_gate()` is gone —
each critic return now names its own gate (hook-review ticket 27's R2, landed by ticket 42). Keep the
convention anyway, as hygiene: dispatch it as `Agent(description="read-back <protocol>:<line>", …)`,
never with `G` + a digit anywhere in that string.

It writes no journal event. §1's surface table does not list it, and its dispatch stub says so
directly; the orchestrator records what it returns.

`classify()` (`lib/hook_utils/agent_identity.py`) gives it its own `auditor` kind, distinct from
`specialist` and `critic`, and `journaling/contract-inject.py` injects a dedicated auditor stub that
deliberately mentions neither "verdict" nor any file path. `lib/return_shape.py::validate_auditor_return`
reads this section back, asserting the **absence** of the three forbidden fields.

## 7. Hook output prefixes

Hook scripts emit twin-key output via `hook_utils.emit_hook_output`: `systemMessage` for what the
user must see, `additionalContext` for background the model should have. Writers of persistent state
compose their `systemMessage` from the T1/T2/T3 templates.

**The full prefix table is in `journaling-writers.md` §7**, and the complete marker table (including
non-journal markers) is in `.claude/rules/output-style.md`. The discipline is enforced by
`tests/test_observability_write_discipline.py`.

## 8. User-facing terminal-state message format

Every ops-skill MUST emit a one-liner before its `clear_active_workflow` call:

```
[ivy-{workflow}] {phase} {verdict}.
```

Examples:

- `[ivy-refine] Phase 4 PASS (G4 SOUND, 2-of-3).`
- `[ivy-build] Phase 4 PASS.`
- `[ivy-review] Phase 3 PASS.`
- `[ivy-triage] Repair complete.`

The line says how the phase ended; what should run next goes in `next_dispatch_hint` (§5).

Verdicts use the appropriate severity system per `output-styles/ivy-guided.md` § "Citation and formatting": tool-outcome (`PASS / FAIL / WARN`) for mechanical results; gate-verdict (`SOUND / UNSOUND(#NN) / ABSTAIN`) for adversarial-vote outcomes.


## 9. Failure modes

Three that a caller can hit at runtime: an **unknown plugin agent name** makes the injection hook
emit `[ivy-journal] ERROR: unknown panther-ivy-plugin agent <name>; contract NOT injected` and inject
nothing, and dispatch proceeds without a contract (until 2026-09-23 it fell back to the read-only
critic stub — hook-review ticket 27's R3, landed by ticket 42); a **gate fan-out abandoned short of
three returns** is discarded at the next user prompt with no `gate_verdict`, and the gate stays owed
(§6.2); a **journal write that bypasses `append_journal_event`** races the locked writers and is
silently dropped.

Contract-file preconditions, the injection hook's non-blocking design, and legacy active-workflow
name migration are in `journaling-writers.md` §9.
