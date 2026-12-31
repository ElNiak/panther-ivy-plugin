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
| `skills/ivy/SKILL.md` (orchestrator) | YES — `plan_approved` (delegated to plan-mode rule), `knowledge_captured` (after G6 SOUND), `progress` with `kind: "classification"` (one for each prose turn that uses an ivy tool, before any other ivy-tools call; `record/typed-twin.py` shows the twin of a specialist route's row — Workflow Navigation Landing 39), `progress` with `kind: "candidate_learning"` (its Knowledge Gate, when a turn taught one); `workflow_ended {abandoned}` through `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned")` on the warm-resume Idle choice and on a typed `/ivy stop` | YES — `set` on dispatch; the matching ops-skill clears at terminal |
| `skills/{scaffold,refine,experiment,review,triage,meta-self-mod}-ops/SKILL.md` | YES — `phase_transition`, `progress`, `error`; a choice the model settles goes through the record action, which writes the `decision` pointer row | The orchestrator writes the establishing `set` before dispatch; the ops-skill sets each phase it finishes and clears at terminal |
| `skills/{methodology,ivy-syntax,ivy-toolkit,specification-patterns,propagation-patterns,apt-attack-patterns,verification-failures,reference-drift}/SKILL.md` | NO (knowledge and maintainer-audit skills are read-only references) | NO |
| `agents/ivy-{refiner,experimenter,builder,reviewer,triage,meta}-agent.md` | NO directly — invokes its preloaded ops-skill which writes | NO directly |
| `agents/g-{plan,fidelity,knowledge}-critic.md` | NO — returns `VERDICT_*` (or `KEEP/DROP/DEFER` for `g-knowledge-critic`); `record/return-shape.py` tallies the three and writes the `gate_verdict` | NO |
| `commands/{nct-health,nct-iut-test}.md` | YES via the underlying ops-skill (triage / experiment) | YES via the underlying ops-skill |
| Hook scripts | YES — `session_start` (`cleanup/stale-workflow.py`, only on actual resume), `turn_end` (`record/turn-end.py`, on every Stop while a workflow is active — the row named `session_end` until 2026-09-21; old rows keep that name when read), `workflow_ended {expired}` (`cleanup/stale-workflow.py`, written inside `clear_active_workflow` on the stale-clear — never a `session_start` there, since 2026-09-21), `gate_dispatched` (`posttooluse/gates/run-gate.py --id g0b\|g2\|g3\|g5` via `posttooluse/gates/gate_handlers.py`, `record/workflow-error.py` for G4, `record/phase-gates.py` for G1, G7 and G8 when a `set` ends the builder's blueprint (`build`, `"2"`), triage's diagnosis (`triage`, `"2"`) or its repair (`triage`, `"3"`), `record/turn-end.py` for G6 at a turn end with a fresh batch while knowledge capture is on — the orchestrator writes neither since hook-review ticket 33), `error` (`record/workflow-error.py`), `progress{kind: mcp_retry}` (`mcp/retry.py`), `progress{kind: agent_dispatch_start}` (`record/agent-dispatch.py`, at a specialist's dispatch; `agent_dispatch_failure` is caller-written, not hook-written — per `.claude/rules/agent-dispatch.md`), `gate_verdict` (`record/return-shape.py`, on the third verdict of any gate's critic fan-out — see §6), `gate_dispatched` for **g0** only (`record/agent-dispatch.py`'s `_JOURNALLED_GATES`, on the first critic of the fan-out), `decision` as a determination's pointer row and `ticket_opened` (`record/askuserquestion.py`, for each framed question the user answered, left open or dismissed (a dismissal read from the transcript at the next prompt or the session's end), in the home the framing names or the session's own; and `record/return-shape.py`, for what a G1–G5 vote settled, in the home of the dispatch the vote answers — §6.2) | `cleanup/stale-workflow.py` clears stale; no other hook writes |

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
`error_response`). A known type missing a required field warns but is still written. The hook's
append also returns False, with a warning that names the journal and the reason, when the journal
cannot be written.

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

1. `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`. The clear itself appends `workflow_ended` with that `outcome`, so the journal records *why* every workflow ended: `completed` here; `abandoned` on the abandon paths in `agent-dispatch.md` and `mcp-tool-reliability.md` and on the warm-resume Idle choice; `expired` and `superseded` are computed by the stale-clear hook and by `set` over a different live workflow, never passed by a skill. A clear with no `outcome` still clears, writes `unspecified` and warns — a refused clear would leave the zombie flag the event exists to end. The one refusal is `pretooluse/builder-clear-phase.py`'s, of a builder's `completed` clear below `"3"` after its dispatch closed a work ticket done, or claimed one and wrote a file a G2 or G3 gate now owes, and it refuses only until the `set` its reason names is made. Optional `detail="<free text>"` rides beside the outcome, capped at 500 characters.
2. Emit the user-facing terminal-state message in the format `[ivy-{workflow}] {phase} {verdict}.` (§8).
3. END TURN — do not `Skill()` into another ops-skill, do not `Agent()` dispatch.

What should run next goes in the reply's `next_dispatch_hint` (§6.1), `null` when the work is complete; the orchestrator reads it and dispatches. Direct `Skill()` or `Agent()` calls between ops-skills are forbidden — the orchestrator owns dispatch.

Per `.claude/rules/skill-conventions.md` and the project's `feedback_autoload_rule_no_pointer_stub`, ops-skill bodies (scaffold-ops, refine-ops, experiment-ops, review-ops, triage-ops, meta-self-mod-ops) retain only their per-workflow Terminal sections with concrete `next_dispatch_hint` examples. The abstract HARD-GATE rule above lives only in this contract document; it is not duplicated in the ops-skill bodies.


## 6. Subagent return shapes (canonical)

Two existing shapes are canonical for plugin subagents. New plugin agents MUST match one of them.

**These are now read back.** `hooks/scripts/record/return-shape.py` validates a specialist's reply
against §6.1 and the auditor's against §6.3 on `SubagentStop`, and a critic's against §6.2 on
`PostToolUse:Agent` / `PostToolUseFailure:Agent` (since 2026-09-23, where it also tallies the vote —
§6.2; a critic that runs in the background is read on its `SubagentStop`), and on a non-conforming reply emits `[ivy-return]` and — when a workflow is active — appends
`error{pattern: "return_shape_violation", agent, contract_section, violations}`. A resumed critic is
read on its `SubagentStop`, and on `PostToolUse:SendMessage` once its fan-out has closed, and an unreadable late reply is no violation (§6.2). Until 2026-09-07
nothing checked either shape: the orchestrator consumes the reply as prose, so an agent that omitted
`next_dispatch_hint` or invented a `gate_status` was indistinguishable from one that complied, and
the divergence surfaced later as a dispatch that failed to chain.

The check reports a violation and does not block on it, deliberately. On either event the agent has
already run and its work is already on disk; what is achievable is that the violation is visible in the
transcript and durable in the journal. One report is asked for again first, below. It is tolerant about
framing (JSON inside prose or a fence is fine) and strict about content, and an empty specialist or auditor
reply is not a violation — 184 of 503 archived SubagentStop records carry no message at all. A subagent
that ends by calling `SubagentHandback` is read from its hand-back, never from the pointer: a critic
from its `Agent` result's `handbackReport.text` when `handback` is `"send"`, a specialist or the
auditor, whose stop then carries an empty `last_assistant_message`, from that call's `input.message`
in its own transcript. A stop with no message, and no hand-back or an empty one, is not a violation
(hook-review ticket 48); its `[ivy-noop]` says that no hand-back was found, or that the one found
holds no text, and never that the reply conforms. **An empty critic reply is one** (§6.2): it cannot
vote, so it is tallied `UNREADABLE` and journalled.

**A stop that is sent back is not read.** A specialist or auditor that stops on plain text can be sent
back by the runtime to call `SubagentHandback`, and then stops twice for one return. The first stop
records nothing and says the hand-back is pending; the stop after it is read. What tells them apart is
the runtime's own `[handback-send-enforce]` row in the agent's transcript, right after that text. A
text the runtime lets through is the reply, and is read.

**A specialist's report with no JSON object is asked for again, once.** At the `SubagentHandback` call,
`hooks/scripts/pretooluse/report-object.py` refuses it, before the caller sees it. A specialist that ends
on plain text instead gets one more turn at its first stop, from `record/return-shape.py`; that stop
records nothing, and the next one is read. Both ask for the same report with the object added, and name
the object's keys. The object is owed even when the work could not be done. An agent is asked once,
wherever it was asked: the mark is the side-state slot `REPORT_ASKED`, one for each agent id, so an agent
that was asked and is resumed later is not asked again. The next report without an object goes through and
is a violation as before. An empty `{}` is no object: it is how a report writes an Ivy stub's body.
Nothing is asked of a critic or the auditor, for an object that is wrong, partial or does not parse, for an
empty report, or when the mark cannot be saved.

### 6.1 Specialist agents

`agents/ivy-{refiner,experimenter,builder,reviewer,triage,meta}-agent.md` all return:

```
Return ≤ 800 words total. JSON shape:
{
  "claim": "1-3 sentence verdict — what was attempted, outcome, gate state (≤ 60 words)",
  "evidence_paths": ["protocol-testing/<file>:<line>", "..."],   // ≤ 6 entries
  "gate_status": "SOUND | UNSOUND | ABSTAIN | OWED | NOT_APPLICABLE",
  "next_dispatch_hint": "≤ 30 words; null if work is complete",
  "tool_invocations": 0   // integer count, no transcript
}
```

The orchestrator reads `claim` and `next_dispatch_hint` to drive its next dispatch; `evidence_paths` and `tool_invocations` are surfaced to the user; `gate_status` is `OWED` when the run made a gate owed, which `claim` names: the orchestrator fans it out before it relays the reply. `NOT_APPLICABLE` is a run that owes no review.

**`evidence_paths` is not restricted to `protocol-testing/`.** The example above shows spec paths because five of the six specialists cite specs, but `ivy-experimenter-agent` cites run artifacts — `outputs/<exp_id>/<file>:<line>`, the IUT log, the pcap, `analysis/ivy_tester_results.json` — and that is correct, not drift. Its evidence for a trace verdict *is* the run output; pointing at a spec line instead would cite something the run did not produce. The rule the field encodes is "a path a reader can open to check the claim", and the exemplar is one specialist's instance of it, not its definition.

The orchestrator does NOT use the return shape to learn which journal events the agent's ops-skill wrote — it reads the journal directly. The journal is the single source of truth; the return shape is a verdict summary, not a write log.

### 6.2 Critic agents

The three gate critics return a `VERDICT_*` line. The block below is the **advisory** template for
it — the shape to reach for, not a schema to conform to. What is actually required is the
`VERDICT_SOUND` / `VERDICT_UNSOUND` / `VERDICT_ABSTAIN` token, or its form in ordinary letters below:
the only part the 2-of-3 vote needs. `record/return-shape.py` also keeps the reason under the label
in the template, when there is one.

**One report, one verdict.** A report can quote an earlier verdict beside its own, so only a token that
starts a line, or a cell of a table row whose first character is `|`, is read. A token starts a line
when only white space, list marks (`-`, `*`, `+`, `•`, `1.`, `1)`, `(1)`), a ticked box (`[x]`), heading
marks, emphasis marks (`*` or `_`), code marks or a `Verdict:` or `Final verdict:` label stand before it.
`Verdict: UNSOUND` in ordinary letters, in any case and with or without `Final`, counts too, but only
when the line holds nothing else. When a report has none of these, its first token that is not quoted is
read; one after an unticked box (`[ ]`) counts only when the report gives no other verdict. A code block
is no quotation, because critics put their own verdict in one, and a table that lists the possible
verdicts, or those of earlier rounds, is read like any other.

**A quoted verdict never counts**: not in a block quote (`>`), and not between quotation marks on its own
line, `"…"`, `“…”`, `'…'`, `‘…’` or `«…»`. One left open runs to the end of the line, except a straight
`'`: that is also an apostrophe, so with no closing mark it quotes only a verdict right after it. A straight
mark after a letter, a digit, a closing bracket or the end of a sentence opens nothing, unless a verdict
stands right after it, and an escaped mark opens nothing. Five limits: a quotation that opened on a line
above, or in other marks, is not recognised; a word that starts with an apostrophe (`'tis`) opens a
quotation when a later word on the line ends in one; a word that ends in an apostrophe, or an inch mark,
ends the quotation it stands in; so does an inner quotation in the same marks; and in a table row a `|`
starts a new cell even between quotation marks.

If the verdicts read disagree the strictest counts, UNSOUND over ABSTAIN over SOUND, and the
`gate_verdict` row names the critic in `disagreements`. One line that gives the counted verdict is kept,
because a finding's pattern and place are read from it. It is the first line starting with that verdict that
names a finding, or a later one that repeats its pattern and reason and adds the place; a first one whose
fields cannot be read is kept as it is, and opens no ticket. Tokens in a table cell or in mid-sentence are
asked only when no line starts with a `VERDICT_*` token of that verdict, because a table or a sentence often
tells of an earlier round; a quoted token and one after an unticked box are passed over. When nothing names a
finding the first line is kept, and a report that gives its verdict only in a sentence is read from the first
such sentence alone. Two limits. An earlier round's finding is taken for the critic's own when it starts a
line above it, or stands below a verdict that names no finding or in a table, or when it is a sentence below
a verdict in ordinary letters. And a report that names several findings still gives one.

**A resumed critic fills only its own unreadable vote.** No `PostToolUse:Agent` fires for a critic resumed with
`SendMessage`, so its reply is read on its `SubagentStop`, from its text or from the `SubagentHandback` in its
own transcript that is newer than its vote. A readable verdict takes the place of that critic's own `UNREADABLE`
vote; no other vote is ever replaced, and one critic never has two. While its round is open, the vote changes
in the tally and nothing is journalled. In a closed fan-out of this session the gate closes again: the new
`gate_verdict` carries `supersedes`, the `event_id` of the row it replaces. The line of a stop reaches the user
only. So a closed fan-out is also asked on `PostToolUse:SendMessage`, whose line reaches the orchestrator: when
the message waited for the critic, it says what the reply changed, whichever of the two events counted it, and
also when the stop counted it while the round was still open. When the critic has stopped again since, with
another verdict, the line says instead that its vote stands. When a stop counted the reply, the message's
result gives the gate's line to the orchestrator alone and the user a short one, `[ivy-gate] <G> <critic> was
counted when it stopped`; the orchestrator's says too that this vote stands and that another answer from that
critic changes nothing. A message that returned while the critic still runs finds no newer hand-back: its line
says to read the round's newest `gate_verdict` once that critic and any other resumed one of the round are reported as
finished, and that the vote stands when none is newer than the row it names. When a
newer round, the user's answer or a settled record has overtaken the fan-out, or it wrote no `gate_verdict`,
the line gives that in place of the gate's own. A message that reached a critic of a round still open, one
launched in the background or with a vote, gets a line on both channels as well. When the vote is `UNREADABLE`,
or the critic stopped without one, the answer is counted at the critic's stop, and after an `UNREADABLE` vote
the third one can close the gate before that. When the critic has not been seen to stop, its next stop gives
the vote. When the vote was read, it stands and another answer changes nothing; the first such line after a
stop has counted the answer says that too, `<critic> was counted when it stopped (<VERDICT>, <k> of 3 returned)
and stands; another answer changes nothing`. For G1–G5 a new determination supersedes the first vote's, or closes the
question ticket an undecided vote opened; a decided vote that becomes undecided withdraws its determination,
and the withdrawal asks the user. The reply is not counted, and one line says so, when it gives no readable
verdict, when its vote was already read, when a newer `gate_dispatched` or `gate_verdict` of the gate on the
same file stands in that home, whoever wrote it, when the user has settled the question, when the round's own `gate_verdict`
has been rotated out of the live journal, because a newer row may have left with it, and when the critic's
first call failed and nothing names its agent. A failed call's result names none, so the vote takes the agent
from the meta file whose `toolUseId` is that call. With no such file the answer cannot be told to be that
critic's: the line of a message that reached the critic says so, and the round can still close as SOUND over
it. It is no return-shape violation. A second fan-out of the same
dispatch writes no row before it closes, so while a tally of the gate is open in this session, whatever home
it answers for, it counts as a newer round. An abandoned
one does so until a prompt of the user discards it, and a later message to the critic is then counted; for G0
an abandoned one still counts as newer when its first critic wrote a `gate_dispatched` row. A
closed fan-out is kept for this for 24 hours, at most twelve in a session; one that could not be kept says so
on its own line. A round can close while the stop of its resumed critic is read, or be closing as the stop
comes: the stop waits up to a second for the closed fan-out. When the round takes longer to be kept, or while a
critic of another open round still owes its result, that stop counts nothing. A later message to the critic
then counts its hand-back; an answer in plain text is lost. The stop of a critic in the background that is
processed before the result of its launch counts nothing either, because the tally does not know that critic
yet, although the launch's line promises the count. The gate then stays owed until a later message makes the
critic stop again: that stop counts its newest hand-back, and an answer it gave in plain text before is lost
here too. A message gets no line, and so no word to wait for the critic, when its result comes while the closed
fan-out is being kept.
While the stop of a critic without a vote is still being read, that critic counts as one that has not stopped,
and its message gets the line of one. For a critic with an
`UNREADABLE` vote the message gets its line, but the stop being read then clears the note of the resumption. In
each case the answer is counted at the critic's next stop all the same, unless its round is open, no other
critic of it runs and a prompt of the user discards it first; the gate then stays owed. A message that comes
back before its critic is done can still bring the line of an answer that an earlier stop counted. A message to
any other target gets no line. When a kept fan-out or an open round holds a
vote that left no agent id, a critic whose `description` names another dispatch than that round's is not
taken for its author, so it gets no line either.

**A gate closed again is one round.** A `gate_verdict` that carries `supersedes` answers the dispatch of the
row it names. The last row of such a chain gives the outcome, but a reader that counts rounds counts the
chain once: the next G6 batch starts where the batch voted on ended, an unsound vote is one candidate
learning, and the Session summary lists the vote once.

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

JUSTIFICATION:
- <evidence 1>
- <evidence 2>

Recommendation (only on UNSOUND):
- <specific fix>
```

**The label is the rubrics' own.** They print `JUSTIFICATION:` under a SOUND and an UNSOUND and `REASON:`
under an ABSTAIN, and `record/return-shape.py` keeps the first paragraph under that label, after the first
line that starts with the verdict, else after the line it keeps; when no line starts with it, after the first
cell or sentence that gives it, else after the line it keeps. It is the critic's reason in a gate
determination's rationale and in an ABSTAIN's question ticket. The paragraph ends at a blank line, at a line
that is only a code fence, or where the report's next part starts. When only the other verdict's label is
there, its text is taken; with neither label the verdict line's own `"<reason>"` stands there, and without
that the record says `not given`. The label is read in upper case and at the start of a line, where only white
space and the marks `-`, `*`, `_` and `#` may stand before it: `Justification:`, `1. JUSTIFICATION:` and one
between code marks are not read. A GAP ticket always takes the verdict line's fields.

`g-knowledge-critic` additionally emits a per-candidate `KEEP / DROP / DEFER` list before the per-batch VERDICT.

**Its UNSOUND carries two fields, not three, and that is correct.** It returns
`VERDICT_UNSOUND(#0X, "<reason>")` with no `"<scope>"`, because its verdict is *per-batch* — a
judgement about the whole set of candidate learnings — and a batch has no single file:line scope to
name. The template's third field assumes a verdict about one artifact, which is true of the other
two critics and false of this one. Requiring a `<scope>` here would force it to invent one.

Only `g-plan-critic` carries an `## Output Format` section in its body; the other two do not. That
is a consequence of the template being advisory, not an omission to fix.

`record/return-shape.py`, registered on `PostToolUse` and `PostToolUseFailure` for the `Agent` tool, counts each critic return into the tally of the gate its dispatch `description` names, aggregates the three via the 2-of-3 vote in `references/parallel-dispatch.md`, and writes the `gate_verdict` event. The orchestrator must NOT append a second `gate_verdict` for the same fan-out. **For G1–G5 it is also the gate tally writer** (`lib/workflow_state/gate_records.py`): each return keeps its verdict line, labelled reason, critic number, `resolvedModel` and reply (preserved as an agent reply), and after the `gate_verdict` it writes a gate determination for a SOUND or UNSOUND vote (its pointer is a `decision` row), a work ticket per distinct `#NN` at `file:line` an UNSOUND vote's replies cite, or a question ticket for an ABSTAIN, each with a `ticket_opened` row whose opener is the `gate_verdict`. G0, G0b, G6, G7 and G8 write no record.

**A vote files in the home of the dispatch it answers.** When the first critic of a fan-out of any gate but G0 is dispatched, `record/agent-dispatch.py` binds the tally to its `gate_dispatched` row: the row whose `event_id` the `description` names (`G4 critic 1 (dispatch <event_id>)`), else this session's one unpaired, still-owed dispatch of that gate across every home. Two files owed the same gate in one home are never guessed between: the fan-out is bound to nothing, and the reason names their ids. The preserved replies, any violation row, the `gate_verdict` (which carries `dispatch_event_id`) and the gate's records go to that row's home with its `workflow` and `phase`, whatever flag is live by then. A fan-out bound to nothing writes nothing, and its line ends `not journalled` with `no record written (no dispatch row bound: <why>)`. G0 files in the home of the flag this session owns.

**Unreadable replies vote ABSTAIN.** A reply that gives no verdict of its own in one of the forms above — an empty one and one that only quotes a verdict included — a hand-back whose report is empty, a critic whose result is not `completed`, and a critic that errored (`PostToolUseFailure`) are each tallied as the literal `UNREADABLE`, counted as ABSTAIN by the vote, and journalled as `error{pattern: "return_shape_violation", contract_section: "§6.2"}`. The `tally` field keeps `UNREADABLE` as recorded; `vote` counts it as ABSTAIN; a verdict of ABSTAIN reached with an `UNREADABLE` in the tally carries `abstain_reason: "unreadable_reply"`. So a round whose three dispatches the tally records closes on its third return, whatever its critics say. Until 2026-09-23 an unreadable reply was never tallied and its gate stalled at two of three with no verdict; the probe `gate-fanout-unreadable-RED2-e94f204` recorded exactly that (hook-review ticket 27's R4 and R8, landed by ticket 42).

**A launch is no vote.** Claude Code can run a critic in the background, whether or not the dispatch asked for it. The `Agent` result then comes back as the critic starts, with the status `async_launched`, `remote_launched` or `teammate_spawned`: it is not tallied and is no violation. The tally keeps the critic by its agent id, and its `SubagentStop` gives the one vote, from its text or its hand-back as a specialist's is read. A stop that the runtime sends back is not counted, nor is one with neither text nor a hand-back, or with an empty hand-back: `[ivy-noop] <G> critic reply not tallied: <why>`, and the gate stays owed. So does the gate of a critic that runs in a process or session of its own, because no stop of it reaches this session's hook, and of one whose launch the open tally cannot keep, as when it names no agent: `[ivy-gate] <G> critic <n> launch not recorded: <why>`, on both channels. A round of critics in the background closes with the same `gate_verdict` and records as any other.

**The hook's `[ivy-gate]` line reaches the orchestrator, and the orchestrator routes on it.** On the third return the hook emits `[ivy-gate] <G> <OUTCOME> by <n>-of-3 asymmetric vote (<tally>); <action> -- appended to journal at <path>` as `systemMessage` for the user **and** `additionalContext` for the model; `PostToolUse` delivers the latter in the same turn. While a resumed critic has not been seen to stop, `<action>` is `wait for <critic>, resumed and not seen to stop at this vote: …` after a SOUND, and after any other outcome `; before that, wait for <critic>, …` follows the action; the line of a gate closed again has the same form. **This section said the opposite until 2026-09-23** — "the orchestrator has to run that vote itself" — and was right then: the count ran on `SubagentStop`, which is absent from `_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`, and `systemMessage` never reaches the model (measured 2026-09-09 by two contained `claude -p` probes). Hook-review ticket 27's R2 and R6 moved the count (landed by ticket 42). A round that closes at a `SubagentStop` is the exception: that line reaches the user only, so the line of the critic's launch tells the orchestrator to read this dispatch's `gate_verdict` in the journal once all three have stopped, and to find the vote's records by that row's `event_id`, which each of them holds. The journal can still hold an earlier round's `gate_verdict`: this round's carries the `dispatch_event_id` of its dispatch and is newer than the launches, and only the time tells for G0, whose `gate_verdict` names no dispatch, and for a second round on one dispatch row. So each launch's line, and the line of a launch that was not recorded, gives its UTC time in the form of the envelope's `ts`.

**Fallback:** if no `[ivy-gate]` line came with the third return, or it says the journal append was rejected or not journalled, or the journal holds no `gate_verdict` for this round once three critics in the background have stopped, the orchestrator aggregates the three returns itself — they land in its own context, and the vote is specified in `skills/ivy/references/parallel-dispatch.md` — and writes the `gate_verdict` only after checking the journal holds none for this round. The two steps the hook can never perform — halting to ask the user, and re-dispatching — are always the orchestrator's.

**An abandoned fan-out is discarded, not completed.** A tally still short of three at a prompt of the user, with no critic of it running in the background, is discarded by `prompt/style.py` (UserPromptSubmit) with no `gate_verdict`, and both the user and the model are told `[ivy-gate] <G> fan-out abandoned (<k> of 3 returned); tally discarded, gate still owed; a reply of its critics that comes later is not counted: dispatch three new ones`. The gate stays owed and is re-fanned from an empty tally. A notice that Claude Code delivers as a prompt (`<task-notification>`, `<agent-message …>`, `[Cross-session idle notice] …`, `[Cross-session delivery notice] …`; `is_delivered_notice` in `lib/orchestrator_entry.py`) discards nothing: it can come from an unrelated background task, or arrive between two critics that are dispatched one after another, and it does not say that the fan-out was abandoned. A dead tally therefore outlives a notice, until a prompt of the user or the gate's next fan-out, which drops it: see the next paragraph.

**A prompt of the user keeps a round whose critics still run.** The turn ends while critics run in the background, so the user can type, and what is typed says nothing of the round. A critic counts as running from its launch until it votes or stops, and again from a `SendMessage` that resumes it until its next stop (`running_critics` in `lib/gate_tally.py`). While one does, the round stays open and both the user and the model are told `[ivy-gate] <G> fan-out kept (<k> of 3 returned): <n> of its critics have not been seen to stop; do not fan the gate out again while they run. A prompt later than 10 minutes after the round's last dispatch, resumption or vote discards it`: the owed-gates read still prints the gate as owed. Not every critic's end reaches this session, so the round also ends at the first prompt of the user that finds no dispatch, resumption or vote of it in the last ten minutes. A message that comes back after the stop it led to is noted as a resumption too, so a critic that again gave no readable verdict can keep its round for those ten minutes. Critics in the foreground need no such time: a prompt queued while they run fired `UserPromptSubmit` only after every one had returned (one headless measurement; an interactive queue is unmeasured).

**A vote counts once, and only in the round it was dispatched in.** The tally keeps the `tool_use_id` of each critic's dispatch. A return that carries none of them, or one that has voted, is not counted (a resumed critic's readable answer to its own `UNREADABLE` vote apart): `[ivy-noop] <G> critic return (<verdict>) not tallied: its dispatch is not one of the open <G> round`, or `… its dispatch has voted in the open <G> round`, or, when an earlier version of the plugin opened the tally, `… the open <G> tally records no dispatch, …`. A dispatch starts a new round, from an empty tally, when three critics were already dispatched in the open one or one with its number, when it answers another dispatch row, when the tally names no dispatch, and when a prompt or a notice came or a vote is in and its number does not follow those dispatched. The line of that dispatch then ends `; the open <G> round (<k> of 3 returned) is dropped`. So number the critics of every gate and dispatch all three in the order 1, 2, 3: one sent again on its own opens a round that waits for two more. Where the rule cannot tell, the gate stays owed and the fallback above applies. Critics without a number show no order, so they close a gate only when all three are dispatched before one returns and before a prompt or a notice comes; and a critic that returns before the dispatch hook of one with a lower number ran loses its round to it. One limit goes the other way: a critic whose number follows those of an abandoned round joins it. A new fan-out sent in another order can therefore be decided with old votes, as when critic 3 goes first over a round in which critics 1 and 2 voted, or when it is numbered on from the old one: every fan-out starts again at 1. And a round with a dispatch but no vote is joined, so a fan-out sent over a critic that never returned can leave the gate owed. The hooks of one message can also run in another order than it was sent in: over a round of critics 1 and 2, the new critic 3 can join that round before critic 1 opens the next, and the gate stays owed too.


### 6.3 The blind read-back auditor

`agents/ivy-readback-auditor.md` returns **prose**: ordinary English describing what one predicate
literally asserts, given comment-masked Ivy source, the event the predicate watches when it watches one, and
nothing else. The event opens that input as the line `Event of the predicate: <event>`, which holds names of the
code and nothing from a comment or a path.

```
<two to five sentences of prose, longer when the predicate needs it>
```

It fits neither shape above, and the difference is not cosmetic — **it renders, it does not judge**.
A rendering is an input to a comparison a human performs; a verdict is the comparison. The auditor
never sees the requirement its predicate is supposed to implement, so it is not merely discouraged
from judging, it is structurally unable to.

Three fields the other two shapes carry are therefore **forbidden here, not optional**:

- **no verdict** — no `VERDICT_SOUND` / `VERDICT_UNSOUND` / `VERDICT_ABSTAIN` token anywhere, a quoted
  one included, and no line that is only `Verdict:` and its value;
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

Every ops-skill MUST emit a one-liner after its `clear_active_workflow` call:

```
[ivy-{workflow}] {phase} {verdict}.
```

Examples:

- `[ivy-refine] Phase 4 PASS (G4 owed).`
- `[ivy-build] Phase 3 PASS.`
- `[ivy-build] Phase 3 INCOMPLETE (G3 owed on <file>).`
- `[ivy-review] Phase 3 PASS.`
- `[ivy-experiment] Phase 7 PASS (G5 owed).`
- `[ivy-triage] Phase 3 PASS (G8 owed).`

The line says how the phase ended; what should run next goes in `next_dispatch_hint` (§5).

Verdicts use the appropriate severity system per `output-styles/ivy-guided.md` § "Citation and formatting": tool-outcome (`PASS / FAIL / WARN`) for mechanical results; gate-verdict (`SOUND / UNSOUND(#NN) / ABSTAIN`) for adversarial-vote outcomes. A line may also read `INCOMPLETE` (the run stopped before its end, or its tool gave no verdict), `ERROR` (the tool refused the call or failed, so it judged nothing) or `VACUOUS` (the verify finished and proved nothing of what it was asked).


## 9. Failure modes

Three that a caller can hit at runtime: an **unknown plugin agent name** makes the injection hook
emit `[ivy-journal] ERROR: unknown panther-ivy-plugin agent <name>; contract NOT injected` and inject
nothing, and dispatch proceeds without a contract (until 2026-09-23 it fell back to the read-only
critic stub — hook-review ticket 27's R3, landed by ticket 42); a **gate fan-out abandoned short of
three returns** is dropped by the gate's next fan-out or discarded at a prompt of the user, with no
`gate_verdict`, and the gate stays owed (§6.2); a **journal write that bypasses `append_journal_event`** races the locked writers and is
silently dropped.

Contract-file preconditions, the injection hook's non-blocking design, and legacy active-workflow
name migration are in `journaling-writers.md` §9.
