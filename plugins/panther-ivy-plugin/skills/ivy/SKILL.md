---
name: ivy
description: "You MUST use this before the first ivy-tools call or .ivy edit of a panther-ivy-plugin session, whenever the user wants to work with .ivy specs, extract RFC requirements, review coverage, run formal verification, build/extend protocol models, run IUT experiments, or triage MCP/LSP health. Routes to the matching specialist agent (refiner / experimenter / builder / reviewer / triage / meta) or reads its own references for knowledge questions. This orchestrator runs first; the matching workflow specialist agent is invoked through this orchestrator's routing table, never directly."
argument-hint: "[build|refine|review|triage|experiment] [protocol] | status | stop | resume"
version: "1.0.0"
---

# Ivy Orchestrator

**Type:** rigid — follow exactly, do not adapt away discipline.

This is the single entry point for the panther-ivy-plugin. It routes user intent to the matching workflow specialist agent, dispatches gate critics for adversarial review, and answers knowledge questions inline using its own references or by invoking cross-cutting skills.

## Entry — typed forms and the typed twin

A user reaches this loop by typing a form of `/ivy`, or in prose. Tell which first: it fixes the first line you write.

**The typed forms.** `/ivy <intent> [protocol]` starts or switches work. The intent names the workflow of the same name, and the specialist the Dispatch table below sends it to:

| Intent | Specialist |
|---|---|
| `build` | builder |
| `refine` | refiner |
| `review` | reviewer |
| `experiment` | experimenter |
| `triage` | triage |

Three verbs act on the workflow already there: `/ivy status`, `/ivy stop`, `/ivy resume`.

**A turn is typed** when the user's message is the command itself: it reaches you as `<command-name>/panther-ivy-plugin:ivy</command-name>` with the words after `/ivy` in `<command-args>`, and this body then ends with the same words as `ARGUMENTS: …`. A turn in which you loaded this skill yourself is a prose turn, whatever arguments you passed. One exception: a turn the user opened by typing another of this plugin's commands, such as `/nct-iut-test`, writes no twin even though the command has you load this skill, because the user has already typed what they want.

### On a typed turn

Write no twin: the user wrote the form. It is also the user's answer to what Phase 1.5's warm-resume branch would ask, so it outranks that branch and its question is not put.

- **`<intent> [protocol]`**: set the scope (below), then dispatch that intent's specialist as § Dispatch says. With no protocol, the active workspace's is meant. When a workflow of another kind is live, the `set` of the new one ends it and the journal records it as superseded: nothing is cleared first.
- **`status`**: write the status view (§ The block) for the active workspace's protocol. Dispatch nothing.
- **`stop`**: `ivy_workflow_state(action="clear", protocol="<its protocol>", outcome="abandoned", detail="user typed /ivy stop")`, say what was stopped, and end the turn. With no workflow active, say so.
- **`resume`**: dispatch the active workflow's specialist with its phase as context. With no workflow active, say so.

### On a prose turn

In plan mode nothing is dispatched and no row is written; a turn that leaves plan mode writes its row before its first ivy-tools call. Otherwise:

1. Classify the request with the Dispatch table and the routing rules below.
2. **Append the classification row first.** After the one `ToolSearch` the deferred ivy-tools schemas need, your first ivy-tools call on this turn is the row of § The classification record, before Phase 1's scan and before the scope is set. Every prose turn that uses an ivy tool writes it; the five specialists' routes also carry the `twin`. A hook then shows the user that twin, `[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)`, so a wrong reading costs one word and not a turn. Write no twin of your own. Its protocol is the one the prose names, else the active workspace's when this conversation already shows it, else left out: the hook fills in the session's workspace. Until the row exists, every other ivy-tools call, `.ivy` write and plugin agent dispatch is denied. If the append fails because no ivy-tools server runs, no row can be written: `.ivy` writes and dispatches then pass, so send broken tools to triage; where one is still denied, tell the user to type `/ivy triage`. Then set the scope (§ Scope below) and go on.
3. If two intents fit and you cannot choose, offer the two typed forms and wait for the pick: an `AskUserQuestion` whose two options each carry their form or, where that tool is absent, two lines of text.
4. A request with no typed form gets no twin and is handled as the tables below say: a knowledge question, workspace control, a request for status or a stop made in prose, non-Ivy work, a request to edit this plugin. Such a turn still writes its row, with that `route`, before any ivy-tools call it makes.

A turn that will dispatch the refiner, builder, reviewer or experimenter on a protocol runs Phase 1.4 for that protocol before the dispatch, and again when a specialist returns; no other turn runs it: every other request is served in the same turn and leaves a gate as it was.

<examples>
<example>"the ping model rejects a packet it should accept", while bgp is the active workspace → first ivy-tools call: the row (`route` refine, `twin` `/ivy refine minip`); the hook shows `[ivy-twin] → /ivy refine minip   (say "no" to change it)`; then the scope set and, once it has returned, a line of its own: `[ivy-scope] workspace → minip (widen with /clear-workspace)`</example>
<example>"something is off with coverage on bgp" → two forms offered: `→ /ivy review bgp` (the audit is wrong) and `→ /ivy refine bgp` (the verifier is wrong); the row after the pick</example>
<example>`/ivy review bgp` → no row: the turn is typed</example>
<example>"what does an isolate do?" → no twin: a knowledge question has no typed form; a row with `route` knowledge only if the answer calls an ivy tool</example>
</examples>

### Scope

When the protocol a turn names, typed or in prose, is a workspace group other than the active one (or none is active), do two things in this order, after a prose turn's classification row (§ Entry, step 2):

1. Call `ivy_workspace(action="set", group="<protocol>")`.
2. Once it has returned, write this line as it stands, on a line of its own: `[ivy-scope] workspace → <protocol> (widen with /clear-workspace)`.

That line is how the user learns the scope moved and how to widen it again: the workspace also gates `.ivy` edits, so a specialist's first edit would otherwise draw a warning from a hook the user never saw. Print the line itself; a sentence saying the same thing is not read as the announcement.

### The classification record

Every prose turn that uses an ivy tool appends one row as its first ivy-tools call (step 2); when two forms were offered (step 3), after the pick. The row is also how routing is measured on what users really type:

```
ivy_workflow_state(action="append_journal", protocol="<protocol, or plugin when none>",
  event_type="progress",
  state='{"kind":"classification","summary":"prose → <route>","context":"<why this route, in one clause>","prompt_excerpt":"<the opening of the message, at most 512 bytes>","route":"<route>","twin":"/ivy <intent> <protocol>"}')
```

`route` is the intent you classified, or for a request with no typed form `knowledge`, `workspace`, `status`, `stop` or `meta`; `twin` is written on the five specialists' routes only. What the warm-resume branch then dispatches is in its own rows. Keep the `event_id` the call returns. The user's very next message corrects the twin when it is "no", or a typed form or prose that names a different intent: the row you write for that turn then carries `"corrects":"<that event_id>"`, and a bare "no" is answered with the two forms of step 3 first. A typed turn writes a row only in that case.

## The block — where the work stands, what next

Close a turn with the block, so a user never has to guess where the work stands or what to do next. Write its lines together as the last lines of your reply, with nothing between them:

```
[ivy] <protocol>* · <workflow>/<specialist> · phase <n>
Was   <workflow> · <specialist> · phase <n>
Next: <one sentence, with its reason when it has one>
```

**The state row** says where this turn's work left things. The `*` marks the protocol as the workspace's, which every session here shares. Once the turn's last dispatch has returned, call `ivy_workflow_state(action="get", protocol="<protocol>")`:

- A workflow is active: show it, its specialist (the Entry table; `meta` runs under `meta`) and its phase.
- None is active because a specialist finished this turn and cleared its flag: show the workflow it ran, with the `last_phase` of the `workflow_ended` row that clear wrote (`ivy_workflow_state(action="get_journal", protocol="<protocol>")`). The row then agrees with the terminal-state line that follows it.

**The `Was` row** appears only on a change, so a row the user has already read is not repeated at them. Add it when the state row differs in workflow, specialist or phase from the state this turn started from: your last state row in this conversation or, when you have shown none, the flag Phase 1 read. With no earlier state there is no `Was` row.

**`Next:`** is the step that follows, said in this turn's terms. A phase is the number of the last phase finished, or 3 for a builder an owed gate stopped in Phase 3 (its line says `Phase 3 INCOMPLETE`), so read the table as "after phase n":

| Workflow | After phase … the next step is |
|---|---|
| build | `0` scope the request · `1` blueprint the layers · `2` write the layers, once the exploration gate has voted · `3` verify what was written; after `Phase 3 INCOMPLETE`, the gate the line names, then the builder resumes · `5` wrap up · `6` nothing, the build is done, unless the user asked for another workflow |
| refine | `0` preflight · `1` pick the test · `2` compile it · `3` run the verifier · `4` on a pass, test the implementation or review coverage; on a fail, diagnose · `6` apply the fix and verify again |
| review | `0` choose the review and the protocol · `1` run the audit · `2` report the findings · `3` read the findings and pick what to act on · `4` read the findings and the trace verdict, and pick what to act on |
| experiment | `0` preflight · `1` pick the implementation under test · `2` configure the run · `3` run it · `4` collect its outputs · `5` analyse the trace · `6` report the verdict · `7` nothing, the run is reported, unless its trace sends it to refine, or it did not test the implementation, and then the user picks what follows |
| triage | `0` quick check · `1` diagnose what is down; when triage ended there, nothing: the stack was healthy, or the health check ended with no check failed · `2` say whether to restart, then apply the fix and confirm recovery · `3` nothing on a PASS, the workflow that called triage resumes; on a FAIL, what the user chose at the Reflection Gate |
| meta | `0` frame the task · `1` edit and audit · `3` nothing, the task is closed |

**Which turns carry it.** A turn that ends with a workflow active or in which one ended, and `/ivy status`. On the first turn of a conversation with no workflow active, write the cold form: `[ivy] <protocol>* · idle` (`[ivy] no workspace · idle` when none is set) and a `Next:` that says how to begin. A later turn with nothing active carries no block, and neither does `/ivy stop` or a plan-mode turn.

<examples>
<example>the builder was dispatched at phase 0 and has written the layer →

```
[ivy] minip* · build/builder · phase 3
Was   build · builder · phase 0
Next: verify the layer you just wrote: the modeling gate has not run on it yet.
```
</example>
<example>an owed G3 stopped the builder in Phase 3, before the test's compile →

```
[ivy] minip* · build/builder · phase 3
Was   build · builder · phase 0
Next: run the G3 gate owed on ping_server_test.ivy; then the builder compiles the test and closes its ticket.
```
</example>
<example>a question answered while refine stands at phase 3, as on the turn before →

```
[ivy] bgp* · refine/refiner · phase 3
Next: run the verifier on the connection isolate.
```
</example>
<example>the first turn of a conversation, nothing active →

```
[ivy] bgp* · idle
Next: say what you want to do, or type /ivy build bgp; refine, review, experiment and triage start the same way.
```
</example>
</examples>

### The status view

`/ivy status` answers for the active workspace's protocol. Read `ivy_workflow_state(action="get", protocol="<protocol>")`, `ivy_workflow_state(action="get_journal", protocol="<protocol>", last_n=200)` and `protocol-testing/<protocol>/PROJECT.md`, then write, in this order:

1. The state row and `Next:`. With no workflow active the row reads `[ivy] <protocol>* · idle`, and one line names the workflow that ended last, its last phase and its outcome, from the newest `workflow_ended` row.
2. **Open work**: the open counterexamples PROJECT.md lists, then one entry for each gate Phase 1.4's read found, `owed: <gate> since <ts> on <artifact>` or `held: <gate> <VERDICT> by <vote> (<tally>) on <artifact>; answer accept or fix`, or `none`. When Phase 1.4 skipped its read, say that owed and held gates were not read.
3. **Last gate verdict**: the newest `gate_verdict` row, as gate, verdict and vote, or `none recorded`.
4. **Last verify result**: PROJECT.md's `last_verify`, as status and isolate. A gate's verdict and a verify result are different things, so each keeps its own label.
5. **Last three transitions**: the three newest `phase_transition` rows, ordered by `ts`, oldest first, each as `<ts>  <workflow>  <from> → <to>`. Fewer when the journal holds fewer, `none` when it holds none.
6. **Hand-run maps**: with the plugin option `enable_ticket_claim` on, a typed `/ivy status` brings an `[ivy-maps]` block into this turn's context, read by the prompt's hook from the `.scratch/` ticket headers. Copy the lines after its first line verbatim. With no such block, write nothing for this item: the option is off, or the view was asked for in prose.

A status turn never carries a `Was` row: it reports, and changes nothing. With no active workspace, say so and name `/set-workspace <protocol>`, since the view reads one protocol.

## Iron-law primer (load-bearing every turn)

Four canonical guidelines bind every dispatch decision. The full detail is in `.claude/rules/iron-laws.md`, which is the **maintainer reference**: its `paths:` globs resolve plugin-root-relative, so `**/*.ivy` matches three test fixtures and never a real model. In a live workflow the laws arrive as the compact card `hooks/scripts/workspace/scope.py` emits on every `.ivy` write or edit, which is exactly when they bind. The primer here is the dispatch-decision summary.

| Iron law | Workflow | Binding rule |
|---|---|---|
| `NO_FIX_WITHOUT_VERIFY` | refine | No "verification passed" claim without a fresh `ivy_verify` / `ivy_compile` tool result this turn. |
| `NO_LAYER_WITHOUT_SCAFFOLD` | build | `ivy_diagnostics(mode="structural")` SOUND on the predecessor layer before Write/Edit on layer N. |
| `NO_QUALITY_WITHOUT_COVERAGE` | review | Every quality verdict cites a fresh `ivy_coverage` / `ivy_quality` output. |
| `STALENESS_RULE` | all | Re-run if the include closure was edited since the prior tool result. |

These laws are suspended during plan authoring (when this orchestrator detects plan mode). The G0 plan-gate enforces conformance when a plan is approved.

## Methodology routing

The plugin tests three methodologies. Decision tree based on user intent:

- **NCT** (compliance testing) — RFC conformance against an Implementation Under Test. Workflow: build → refine → experiment → review.
- **NACT** (security / APT) — attack-pattern modelling and verification. Workflow: build → refine → experiment, with attack-pattern scope.
- **NSCT** (simulation) — protocol simulation across configurations. Workflow: build emits experiment-config sidecar; experiment runs the simulation.

If methodology is unclear from the user prompt, ask via `AskUserQuestion`. Full reference: invoke `Skill(skill="panther-ivy-plugin:methodology")` to load on-demand.

## Workspace control

Active workspace via `ivy_workspace(action="get")`. To set a protocol-wide scope: `ivy_workspace(action="set", group="<name>")`, where the group is one that `ivy_workspace(action="list")` returns. To scope to the group that holds one test instead: `ivy_workspace(action="set", relative_path="<path>.ivy")`. The two are mutually exclusive — passing both is an error, not a precedence rule. To clear: `ivy_workspace(action="clear")`. Neither kwarg is called `protocol=` or `target=`.

## Phase 1.4 — Owed gates (the deferred fan-out)

**Runs at two points, each for one protocol: before the `Agent` call on a turn that will dispatch
the refiner, builder, reviewer or experimenter on it, and when a specialist that worked on it
returns, before you relay the reply.** No other turn runs it. A gate audits work on one protocol, so
it holds back only specialist work there: a knowledge question, workspace control, status, a stop,
triage, a plugin edit and a request on another protocol are served in the same turn and leave the
gate owed or held. Plan mode skips it: no dispatch happens in a plan-authoring turn.

`record/agent-dispatch.py` refuses those four specialists while the home of this session's
workflow still owes or holds G0b or one of G1 to G5. The refusal is a backstop for a turn that skipped
this step, not the route.

### The read

Run this from Bash:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/owed-gates.py" "<protocol>"
```

It finds this session's id itself and prints one line per gate, owed and held ones oldest first:

- `owed: {…}`: dispatched and not answered, by the rule below.
- `held: {…}`: answered by a vote that is not SOUND, and not yet by the user (§ The hold).
- `blocked: <gate> on <file> by <ticket ids>`: its GAP tickets neither closed nor deferred. Such a gate
  is not fanned out on that file, named from the workspace root, until each of those tickets is cleared
  (§ The hold), and a hook refuses its critics. A line with no `on <file>` holds for every file.

It also names each ticket it could not read or place; it lists no gate as blocked by one. When it
could not read a ticket and no other blocks a gate, it prints `blocked: none known`, not
`blocked: none`: that ticket may block one, so name the file to the user before you fan a gate out.
**Do not re-derive the rule by eye**: a hand-applied pairing rule is how a drain silently starts
double-firing.

**When it cannot answer, it prints `no answer: <why>`: skip the drain and say why.** A gate may still
be owed. For an id it refuses, write `[ivy-loop] owed-gate drain skipped: this session's id did not
come from its own environment (source: <source>), so it cannot tell its own gate records from a
peer's`; put any other reason after `[ivy-loop] owed-gate drain skipped:`.

**It answers for this session alone.** Sessions share the journal, and a peer's gate drained here
would, for G0b, offer this user a revert for work they did not do. An entry with no id counts as a
peer's.

**Where this session's id comes from.** For a step that needs the id, ask the plugin's one resolver
and keep its answer only when this session's own environment supplied it. From Bash, this prints
`id <session id>` or `refused source: <source>`:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" -P -c "import sys; sys.path.insert(0, sys.argv[1]); from lib.hook_utils.session import session_id_from_own_environment as own; sid, source = own(); print('id ' + sid if sid else 'refused source: ' + source)" "${CLAUDE_PLUGIN_ROOT}/hooks/scripts"
```

`session_id_from_own_environment()` returns the id when the resolver read it from `IVY_SESSION_ID`,
`CLAUDE_SESSION_ID` or `CLAUDE_CODE_SESSION_ID` in that process's environment. For any other
source it returns `None` beside the source's name, because the resolver's last sources can name a
peer: the workspace's session file names whichever session started last.

For reference, a gate is **owed** when all three hold:

1. a `gate_dispatched` entry names it, with `gate` in `{g0b, g1, g2, g3, g4, g5, g7, g8}` — G0 and G6
   have their own branches in Phase 1.5;
2. no later `gate_verdict` judged the same gate on the same file: a verdict answers the dispatch it
   names, and one that names none answers the newest dispatch of its gate before it; and
3. its `ts` is under 2 h old.

**Dispatch every owed gate, one fan-out at a time, oldest first.** Each costs the user about 90 s, and
its line below says so. Open the next one only after the `[ivy-gate]` line of the last:
`record/return-shape.py` keeps one tally per gate, keyed on the gate it reads from the dispatch
`description`, so a second fan-out of the same gate normally drops the first one's open round: neither
its votes nor its later returns are then counted. A gate that is held or blocked does not stop the drain: go
on to the next, then ask about each hold. A gate still owed when the drain ends stays owed: name it.
One of G0b and G1 to G5 keeps the refiner, builder, reviewer and experimenter off that protocol this
turn; an owed G5 that the read also prints as `blocked` keeps none back, so that the repair can be
made.

**A typed `/ivy status` turn runs the read and dispatches nothing.** It lists the gates the read found
owed or held in the status view and fans out none. The gates stay as they are, and the next turn that
dispatches a specialist on that protocol drains them.

### The dispatch

**This dispatch is skill-authorized, not your own initiative.** The panther-ivy-plugin gate contract
owes it at this point in the workflow; spawning the three critics is the instructed action, not an
optional elaboration on it. A general preference for avoiding unnecessary subagents does not govern a
gate the contract already owes.

If you genuinely cannot fan out, recording the skip is acceptable **only when labelled as a skip**:
record `tier: inline`, `vote: inline-1-of-1`, its `dispatch_event_id`, and an `abstain_reason` naming
why no fan-out ran. **That row is not a review and must not be read as one** — it records that the
gate was *skipped, and why*. An unlabelled inline review is indistinguishable in the journal from
three critics agreeing, and so claims evidence nobody gathered.

1. Read the gate's rubric under `references/critic_prompts/`: `g0b_plan_fidelity.md`,
   `g1_exploration.md`, `g2_modeling.md`, `g3_testspec.md`, `g4_verification.md`, `g5_trace.md`,
   `g7_triage_diag.md`, `g8_triage_verify.md`.
2. Write `[ivy-loop] fanning out <gate>: 3 critics, about 90 s; owed since <ts> (artifact: <path>)`,
   and name the gates still to come. Then
   dispatch `g-fidelity-critic` ×3 in parallel per `references/parallel-dispatch.md`, passing
   `gate_rubric=<that path>` and `artifact=<the `gate_dispatched` entry's `artifact`>` — a path, or
   `null` when the gate had no single file (journal map ticket 15); for G0b it is the **plan file**,
   and the action under judgement is the entry's `observed_action`, passed beside it; for G7 and G8 it
   is the component triage's `claim` names. The dispatch
   `description` **must name the gate id, the critic's number (1, 2, 3, sent in this order) and the
   dispatch row's `event_id`**, the one the read printed for this gate:
   `G4 critic 1 (dispatch 3f9a1c2b7d4e)`, `G4 critic 2 (dispatch 3f9a1c2b7d4e)`,
   `G4 critic 3 (dispatch 3f9a1c2b7d4e)`. The gate id is how
   `record/return-shape.py` attributes the returning verdicts, and a description it cannot key on
   silently tallies nothing. The id binds the tally to that row, so the vote and its records file
   in that row's home with its workflow and phase, even after the specialist has cleared its flag.
3. **Route on the `[ivy-gate]` line.** When the third critic returns, `record/return-shape.py`
   (on `PostToolUse:Agent`) tallies the three replies, appends the `gate_verdict`, and puts
   `[ivy-gate] <G> <OUTCOME> by <n>-of-3 asymmetric vote (<tally>); <action> -- appended to journal
   at <path>` in your context in the same turn. **Do not append a second `gate_verdict`.** A reply
   that gives no verdict of its own — one that only quotes a verdict, an empty one, an empty
   hand-back, a critic that did not complete, a critic that errored — is tallied `UNREADABLE` and
   counts as an ABSTAIN vote, so a round's third return closes the gate whatever it says; an ABSTAIN
   decided with an `UNREADABLE` in it carries `abstain_reason: unreadable_reply`. A critic in the
   background that stops with no report gives no vote, and the gate stays owed.

   A critic in the background is counted when it stops, and no line reaches you then: once all three
   have been reported as finished, read this dispatch's `gate_verdict` in the journal
   (`references/parallel-dispatch.md` § Aggregation). A launch is no return and never an ABSTAIN.
   Until then the read still prints the gate as `owed`: do not fan it out again while a critic of it
   runs. A prompt of the user meanwhile keeps the round, and `prompt/style.py` says
   `[ivy-gate] <G> fan-out kept (<k> of 3 returned): …`.

   A line that says `wait for <critic>, resumed and not seen to stop at this vote: …` names a critic
   you sent another message, whose answer may still change the outcome. Do what it says before you
   take any step on the gate (`references/parallel-dispatch.md` § Failure recovery).

   **Fallback — no `[ivy-gate]` line came with the third return:** aggregate the three returns
   yourself per `references/parallel-dispatch.md` § Aggregation, on the asymmetric rule: ≥2 UNSOUND
   halts; ≥2 SOUND with no UNSOUND dissent proceeds; every other distribution is ABSTAIN — 2 SOUND +
   1 UNSOUND is **ABSTAIN, not SOUND**, because the dissent must be reconciled rather than outvoted.
   Count a reply that gives no verdict of its own as ABSTAIN, as the hook does. Check the journal before you
   write, as below.

   **If you do have to write the `gate_verdict` yourself** — no `[ivy-gate]` line came, or it said
   `journal append rejected` / `not journalled` — use the hook's own vocabulary for `vote`, because the two of you
   are the only writers of that field and a reader cannot tell you apart. It is the **rule-and-margin
   label**: `<n>-of-3`, where `n` is how many of the three returned the winning outcome (a unanimous
   ABSTAIN is `3-of-3`, not `2-of-3`), or the literal `inline-1-of-1` when no fan-out ran. **The full
   split goes in `tally`** (`"ABSTAIN/UNSOUND/UNSOUND"`), never in `vote`.

   Your row also names the dispatch it answers and copies that row's `workflow` and `phase`, in the
   `protocol` of the dispatch row's home. The journal fills a row's own `workflow` and `phase` from
   the live flag, which the specialist has cleared by now, so these three go in the payload:

   ```
   ivy_workflow_state(action="append_journal", protocol="<the dispatch row's home>", event_type="gate_verdict",
     state='{"gate":"<gate>","verdict":"<sound|unsound|abstain>","vote":"<n>-of-3","tally":"<split>","dispatch_event_id":"<the dispatch event_id>","workflow":"<its workflow>","phase":"<its phase>"}')
   ```

   This row writes no determination: only the hook's gate tally writer does.
4. **On SOUND, take the next owed gate; when none is left, dispatch the specialist the turn is for, or
   relay the reply of the one that returned. On any other outcome a gate of G0b and G1 to G5 is held**
   (§ The hold, below): no second round of critics. G7 and G8 go back to triage.
   A turn that ends with the fan-out still short of three returns and no critic of it running (an
   interrupt) leaves a tally that the user's next prompt discards, or the gate's next fan-out before
   it. So does a round with no dispatch, resumption or vote in the last ten minutes. `prompt/style.py` says
   `[ivy-gate] <G> fan-out abandoned (<k> of 3 returned); tally discarded, gate still owed; a reply of
   its critics that comes later is not counted: dispatch three new ones`, writes no verdict, and the
   gate is re-fanned from an empty tally on a later turn.

### The hold — a vote that is not SOUND

A gate of G0b and G1 to G5 whose fan-out did not vote SOUND is **held**, whatever the split: UNSOUND, ABSTAIN,
or two SOUND against one UNSOUND. Whether the audited work models the protocol faithfully is a
modelling call, and the output style gives those to the user. In the same turn:

1. Read the dissenting critics' cited lines, and say what you think each means for the model.
2. Ask accept or fix with `AskUserQuestion`; where it is absent, as under `claude -p`, write the
   question as text and end the turn. Accept keeps the audited work as it is; fix sends it back to
   a specialist.
3. Dispatch nothing on that protocol until the answer comes.

**The answer releases the hold, either way.** Journal it as the gate's verdict, `sound` for accept
and `unsound` for fix, with the vote `user` that marks it as the user's answer rather than a
critic's vote:

```
ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="gate_verdict",
  state='{"gate":"<gate>","verdict":"sound","vote":"user","tier":"user","answer":"accept","answers":"<the held verdict_event_id>"}')
```

Then, on accept, dispatch the specialist the request asked for; on fix, dispatch the specialist
that did the audited work, with the dissent in its prompt. The builder repairs the file; the refiner
starts at its Phase 6 with the dissent as its hypothesis; the experimenter analyses the run again and
records a fresh `iut_result`. A new edit, verify or run records a fresh gate. **A hold
does not expire.** A specialist request on a held protocol that is not the answer gets the hold
named, with its gate, its verdict and the dissent, and the question again.

**An UNSOUND vote's GAP tickets outlast the answer.** The vote opens one GAP work ticket per finding
its critics cite, and the `[ivy-gate]` line names their ids; after a round in the background, they are
the files of the home's `tickets/` that hold the `gate_verdict`'s `event_id`. The answer releases the
specialists, but the gate does not run again on the file it judged while any of those tickets is open
and not deferred, because a re-run would vote on the repaired file with the finding still unsettled. On
another file it runs, unless the ticket is G5's, since each trace review judges the folder of a new
run, or the file its vote judged is not known. Clear each ticket before the fan-out it blocks:

- the repair fixed its finding: claim it and close it `done` with a one-line `detail`, through the
  record action (`act="claim"`, then `act="close"` with `"word": "done"`);
- it stays unfixed, which an accept leaves every ticket: ask the user whether to defer it. Only the
  user defers; after the answer, write `act="defer"` with `"by": "user"` and the answer's question
  record id as `record_id`. A deferred ticket stops blocking the gate.

### The drain is the pairing

A `gate_verdict` closes its gate on the file its dispatch names, and on no other: two layers written
in one change owe two G2 votes. `record/return-shape.py` writes the verdict with the dispatch's id.
**No separate consume-marker exists, and none should be added** — re-reading the journal twice therefore cannot dispatch twice. Within a single turn, do not
re-dispatch a gate you have already fanned out on that file: the `gate_verdict` is not written until the third
critic returns, so the journal still reads as owed while the fan-out is in flight.

### The gates a phase write records (G1, G7, G8)

The hook `record/phase-gates.py` writes these three `gate_dispatched` records, on the accepted `set`
that ends the work each one judges: `workflow="build"` with `phase="2"` owes G1, with the protocol's
`build-state.yaml` as the artifact; `workflow="triage"` with `phase="2"` owes G7 and with `phase="3"`
owes G8. They come back from the read above like any other owed gate, and are dispatched the same way.
**Do not append such a record yourself.**

**The builder stops for G1, and you relay the blueprint with its vote.** A build effort's first
blueprint ends the builder's dispatch at its `"2"`, on `[ivy-build] Phase 2 PASS (G1 owed).`, and
the reply's `claim` names the effort and how many work tickets it opened. Fan G1 out, then relay the
blueprint with the vote: the effort's work tickets in build order, each with its file, read from
`ivy_workflow_state(action="standing", protocol="<protocol>", effort_id="<the claim's effort id>")`,
and the vote's line. On SOUND, dispatch the builder for Phase 3 of that effort with no question: the
user's say on the blueprint was their determinations, and G1's vote checks what those do not settle.
On any other vote, § The hold asks accept or fix. G1 votes once per effort, so a later builder
dispatch in the same effort owes none. A builder that skipped the stop meets
`pretooluse/builder-claim-g1.py`, which refuses its work-ticket claim in an effort G1 has not voted
on and tells it to record `"2"` and end its dispatch.

**G7 and G8 join no hold and keep no specialist back.** Whether a server is down is not a modelling
call, so their votes go back to triage:

| Vote | G7, on the diagnosis, before its restart question is asked | G8, on the repair, before the result is relayed |
|---|---|---|
| SOUND | ask the question | relay the result |
| UNSOUND | do not ask it: dispatch triage to diagnose again from the evidence the critics cite | dispatch triage to its § Reflection Gate, with the evidence the critics cite |
| ABSTAIN | dispatch triage to diagnose again with broader log capture, at most 2 ABSTAIN cycles in a row; then ask the question, labelled unverified | dispatch triage to run its recovery check three times: the majority stands with no second vote, and without one relay the result with a caveat that names the unverified indicator |

**A reply that ends `Phase 3 FAIL` gets no G8 review:** triage says itself that the repair did not take.
Close the G8 row its phase write left with the labelled skip, and fan nothing out:

```
ivy_workflow_state(action="append_journal", protocol="<the dispatch row's home>", event_type="gate_verdict",
  state='{"gate":"g8","verdict":"abstain","tier":"inline","vote":"inline-1-of-1","abstain_reason":"the repair failed","dispatch_event_id":"<the dispatch event_id>","workflow":"triage","phase":"3"}')
```

**Only when the read prints no `owed: g7`** for a reply that ends `Phase 2 PASS (G7 owed).`, start the
three critics from the report, each described `G7 critic <n>` with no dispatch id. The tool server
could not take triage's phase write, and no hook saw the attempt. That vote is not journalled; route
it by the table above.

## Phase 1.5 — Resume hand-off

Phase 1 read the journal `last_n=20` and the active-workflow YAML. Phase 1.5 decides what to do with what was read.

**Phase 1.4 runs before any dispatch these branches make of the refiner, builder, reviewer or
experimenter** (owed and held gates), and it is the one step that can block progression.

**Five branches**, at most one fires per turn: plan-mode skip → G0 plan-gate → PROJECT.md warm-resume → G6 knowledge-capture detection → cold start.

**F8 ordering rationale:** workflow-resume turns prioritize the resumed workflow over knowledge capture. A SOUND G0 plan-gate and the PROJECT.md warm-resume both resume a workflow, so G6 sits *after* both — only cold-start-eligible turns pay the ~90s G6 cost.

**Plan-mode skip.** If plan-mode is detected, Phase 1.5 is SKIPPED and the orchestrator drops to plan authoring.

*Detection and the authoring steps are inlined here rather than cited. They were in `.claude/rules/plan-mode.md`, whose `paths:` globs fire on a Read of a `SKILL.md` or an in-plugin `.ivy` fixture — never at the start of a turn, which is when plan mode has to be detected. That rule is now the maintainer reference; this is the copy that runs.*

**Detection signals** — any one is sufficient. Inspect system-reminders and `additionalContext` accumulated since session start:

1. The literal phrase `Plan mode is active` in a system-reminder.
2. The edit-restriction phrase `You MUST NOT make any edits`.
3. A plan file path of the form `/Users/*/plans/*.md` named in a plan-mode system-reminder.

Three signals because activation surfaces differently depending on whether it came from a CLI flag, a keybinding, or `EnterPlanMode` mid-session.

**Plan authoring, 5 steps:**

1. **Read-only context gathering.** Check the journal for recent `error`, `gate_verdict` and `decision` entries; inspect `build-state.yaml` if present. Skip anything that changes protocol or model state — an `.ivy` edit, a compile, a verification run, an IUT experiment. The prohibition covers *protocol and model* state, not every byte on disk: step 4's journal append is a deliberate, named exception, since it is the hand-off signal the whole re-entry chain depends on. No other write is exempt.
2. **Situation briefing via `AskUserQuestion`**, with plan-mode framings; each calling skill's Phase 0 supplies its own concrete options.
3. **Help the user draft the plan** at the path named in the system-reminder. For a non-trivial implementation, invoke `Skill(skill="superpowers:writing-plans")`. Put option-level decisions through `AskUserQuestion`, and give 2–3 options per implementation task.
4. **Append `plan_approved` before `ExitPlanMode`:**
   ```
   ivy_workflow_state(action="append_journal", protocol="<protocol>",
     event_type="plan_approved",
     state='{"workflow":"<caller workflow>","phase_before_plan":"<phase>","plan_file":"<absolute path>","supersedes":[]}')
   ```
   **The keyword is `state`, not `payload`** — `ivy_workflow_state` has no `payload` parameter. The rule named one until 2026-09-07; this is the one call the entire re-entry chain depends on, so the error only ever surfaced at the moment it mattered. Populate `supersedes` from a `## Supersedes` block in the plan file if present.
5. **Call `ExitPlanMode`.**

**G0 plan-gate (fresh `plan_approved`).** If the journal contains a `plan_approved` entry with no paired G0 `gate_verdict`, dispatch `g-plan-critic` ×3 in parallel via `references/parallel-dispatch.md`. A verdict that carries `supersedes` pairs with the plan its first row answered. **Route on the `[ivy-gate]` line** that `record/return-shape.py` puts in your context on the third return (`PostToolUse:Agent`); it has already appended the `gate_verdict`, so do not append a second. If no `[ivy-gate]` line came with the third return, aggregate the three returns yourself per `references/parallel-dispatch.md` § Aggregation, counting a reply that gives no verdict of its own as ABSTAIN. A critic in the background is counted when it stops, and no line reaches you then: once all three have been reported as finished, read this round's `gate_verdict`, the one newer than the launches, in the journal (same section). A launch is no return and never an ABSTAIN. (Until 2026-09-23 this sentence said to always aggregate yourself: the count ran on `SubagentStop`, whose `[ivy-gate]` line never reached the model — hook-review ticket 27's R6, landed by ticket 42.) SOUND → in this same turn, `ivy_workflow_state(action="set", workflow="<plan_approved.workflow>", phase="<plan_approved.phase_before_plan>", protocol="<protocol>")`, then dispatch the matching specialist via the Dispatch table below. Write no other row: the `gate_verdict` and the dispatch hook's `agent_dispatch_start` record the step, and a turn that ends after the `set` and before the dispatch leaves the active-workflow flag, which the PROJECT.md warm-resume below offers on the next turn. UNSOUND → halt and surface to user. ABSTAIN → ABSTAIN is insufficient evidence, never a soft pass and never a WARN: gather evidence and re-dispatch, **capped at 2 consecutive ABSTAIN cycles**, then halt and surface.

**PROJECT.md warm-resume (no fresh `plan_approved`).** If the active workspace has a `protocol-testing/<workspace>/PROJECT.md` and `mode != "idle"`, the orchestrator surfaces a single `AskUserQuestion`. The journal records how a workflow ended (`workflow_ended`, since 2026-09-21), but a workflow that is still outstanding has no such row by definition, so the flag's presence is what puts the question and the prompt below is the arbiter, not a phase test. Read `last_activity` from `.panther-ivy/active-workflow` first: a flag older than 2 h is still present only because it is this session's own (`cleanup/stale-workflow.py` expires every foreign one at SessionStart — ticket 18), so say so and never make Resume the default:

> Resume `<mode>` at phase `<phase>`? — or, past the window: `<mode>` EXPIRED at `<last_activity>` (last phase `<phase>`) — resume anyway?
> - **Resume** (`/ivy resume`) → dispatch the matching specialist with phase context.
> - **Switch** (`/ivy <intent> <protocol>`) → the user states a different intent, typed or in prose, and you route it as § Entry says. The `set` of the new workflow ends this one, and the journal records it as superseded: nothing is cleared first.
> - **Idle** (`/ivy stop`) → `ivy_workflow_state(action="clear", protocol="<workspace>", outcome="abandoned", detail="user chose Idle at warm-resume")` and stop. The clear records `workflow_ended {abandoned}` and the PostToolUse hook regenerates an idle PROJECT.md. (Until 2026-09-21 this arm did `set(phase="0")`, which left the flag in place and ended nothing — `mode` derives from the flag's presence, so PROJECT.md could never have read idle.)

The PROJECT.md schema is documented in `.claude/rules/journaling-contract.md` §10. Read via `"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/render-project-md.py" --protocol "<workspace>"` first if PROJECT.md is missing or stale (the file is regenerated by the PostToolUse hook on `ivy_workflow_state` set/clear, so it should always exist after at least one workflow has been set on this protocol).

**G6 knowledge-capture detection (cold-start-eligible turns only).** If no branch above fired (no fresh `plan_approved`, no PROJECT.md non-idle mode), check whether a G6 batch is owed. The Stop hook `record/turn-end.py` records it. At every turn end whose batch of fresh candidates is non-empty, it appends `gate_dispatched{gate=g6, candidate_count, since_ts, turn_end_ts}`. On an empty batch it writes nothing, and its `[ivy-session]` line says `G6: no fresh candidates`. While the user has knowledge capture off (the `enable_knowledge_capture` plugin option), it writes no record at all, so nothing is owed and this branch falls through at step 2. **Never append a g6 record yourself.** The hook is the gate's only writer; the instructed append that stood here never executed in 306 turn ends (hook-review ticket 33).

1. Read journal `last_n=200`, the same window the hook counted over and wider than the standard 20-entry one.
2. Find the newest `gate_dispatched{gate=g6}` whose envelope `session_id` is this session's id, read as § "Where this session's id comes from" says. The journal is shared, so the newest g6 record overall may be a peer's batch, and draining it fans three critics out over another session's candidates. If that read refuses its source, emit `[ivy-loop] G6 skipped: this session's id did not come from its own environment (source: <source>), so it cannot tell its own g6 record from a peer's` and fall through. If this session has no g6 record, fall through to cold start.
3. If a `gate_verdict{gate=g6}` carries a later `ts`, the record is paired — fall through. A g6 record has no expiry: it stays owed until a newer g6 verdict exists, and that one verdict pairs every older g6 record as well. What is recorded after the batch it judged goes to the next batch, which starts at that batch's `turn_end_ts`.
4. Rebuild the batch the record counted, from Bash, with the record's `since_ts` and `turn_end_ts` verbatim: they are compared as instants, not strings, and an empty `since_ts` means the window start. `"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" -P -c "import sys, json; a = sys.argv; sys.path.insert(0, a[1]); from lib.workflow_state import context, knowledge_capture as k, schema; j = schema.load_entries(context.journal_path(context.journal_destination(a[2])))[-200:]; c = k.apply_dedup(k.extract_candidates(j, a[3], a[4]), j); print(json.dumps([dict(x, candidate_id=k.compute_candidate_id(x)) for x in c]))" "${CLAUDE_PLUGIN_ROOT}/hooks/scripts" "<protocol>" "<since_ts>" "<turn_end_ts>"`
5. It prints the batch after `apply_dedup`, which drops each candidate already captured.
6. If the batch is now empty (its candidates were captured after the record was written), emit `[ivy-loop] G6: no fresh candidates` and fall through.
7. Write `[ivy-loop] capturing session knowledge: 3 critics, about 90 s.`, then dispatch `g-knowledge-critic` ×3 in parallel per `skills/ivy/references/parallel-dispatch.md`. Each `description` names the record's `event_id`, on a re-dispatch too: `G6 critic 1 (dispatch <event_id>)`. The verdict then names its record, which is what tells the hook where the next batch starts.
8. **Route on the `[ivy-gate]` line** that `record/return-shape.py` puts in your context on the third return (`PostToolUse:Agent`). It has already appended `gate_verdict{gate=g6, ...}` — do not append a second. If no `[ivy-gate]` line came with the third return, aggregate the three returns yourself per `references/parallel-dispatch.md` § Aggregation, counting a reply that gives no verdict of its own as ABSTAIN. A critic in the background is counted when it stops, and no line reaches you then: once all three have been reported as finished, read this round's `gate_verdict`, the one newer than the launches, in the journal (same section). A launch is no return and never an ABSTAIN. A `gate_verdict` you append yourself carries `dispatch_event_id`, the record's `event_id`. On a batch **ABSTAIN**: ABSTAIN is insufficient evidence, not a soft pass, and does not mean "nothing worth capturing" — that is UNSOUND. Re-dispatch the three critics; cap at 2 consecutive ABSTAIN cycles, then stop and record `gate_verdict{gate=g6, verdict=ABSTAIN, abstain_reason="dispatch_failure", dispatch_event_id=<the record's event_id>}`. That batch is not offered again: the next turn end's fresh candidates form the next batch.
9. Count the per-candidate votes from Bash, with one last argument per candidate: `"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" -P -c "import sys, json; sys.path.insert(0, sys.argv[1]); from lib.workflow_state.knowledge_capture import aggregate_per_candidate_votes as count; print(json.dumps(count(dict((c, v.upper().replace(' ', '').split(',')) for c, v in (a.split('=') for a in sys.argv[2:])))))" "${CLAUDE_PLUGIN_ROOT}/hooks/scripts" "<candidate_id>=<vote>,<vote>,<vote>"`. It takes each candidate's `candidate_id`, as step 4 printed it, and three votes, one from each critic in the order they returned; a critic whose list gives a candidate no vote counts DEFER for it, as an unreadable reply counts ABSTAIN in the batch vote. It prints `{candidate_id: KEEP|DROP|DEFER}`. A `ValueError` means a candidate's list does not hold three votes: the input was built wrong, so rebuild it from the three returns and call again. Never route a candidate by eye. Then:
    - ≥2 KEEP → append `knowledge_captured(candidate_id, summary, evidence_paths, confidence="high")`.
    - ≥2 DROP → no journal write.
    - DEFER (≥2 DEFER, or 1-1-1 split) → AskUserQuestion(KEEP / DROP / SKIP). KEEP writes `confidence="user-confirmed"`; DROP and SKIP do not write; SKIP additionally does NOT add candidate_id to the dedup set (eligible for re-vote next session).
10. Branch consumes the turn (do not also run cold start).

**G6 is gated indirectly by `is_session_active()`** (see `record/turn-end.py`): sessions without Ivy activity skip `turn_end` entirely, and the g6 record with it, so G6 never fires for them. By design (F6).

**Cold start.** No fresh `plan_approved`, no PROJECT.md warm-resume → ask nothing. Classify the request as § Entry and § Dispatch decision say. When it asks for nothing a specialist does, the cold form of the block (§ The block) tells the user how to begin.

## Phase 1.6 — Off-mode detection (Skill-name-based)

When the user invokes a Skill that does not match the current PROJECT.md.mode, the orchestrator surfaces a single AskUserQuestion before dispatching:

| Invoked Skill | Required mode | If mismatched |
|---|---|---|
| `panther-ivy-plugin:scaffold-ops` | build | "That's a build-mode action; switch from `<current>` to build?" |
| `panther-ivy-plugin:refine-ops` | refine | "That's a refine-mode action; switch from `<current>` to refine?" |
| `panther-ivy-plugin:experiment-ops` | experiment | "That's an experiment-mode action; switch from `<current>` to experiment?" |

Options: `[Switch, Stay, Cancel]`.

- **Switch** → write the new mode to PROJECT.md via `ivy_workflow_state(action="set", workflow="<new-mode>", phase="<phase>", protocol="<workspace>")` (the PostToolUse hook regenerates PROJECT.md), then dispatch.
- **Stay** → dispatch under current mode anyway (the user is overriding for a one-shot action).
- **Cancel** → abort; do not dispatch.

This detection is deterministic on the Skill name, not prompt content, to avoid the wrong-mode-dispatch bug class flagged in audit Section 1c Axis 7. Free-form prompts that imply a different mode are not auto-classified — they reach the cold-start branch above.

> **Do not complete this table to six rows.** The three missing ops-skills are not the defect: all
> six are `user-invocable: false`, so "when the user invokes a Skill" is a trigger the harness offers
> for no row here. Adding rows makes an unreachable branch more thoroughly unreachable. Whether to
> delete Phase 1.6 or re-trigger it on this orchestrator's own dispatch classification is an open
> design question. Measured 2026-09-10.

## Dispatch decision

Once Phase 2 has classified the request against the Dispatch table below, **dispatch in the same
turn**: write the active-workflow YAML, then issue the `Agent` call. Naming the right specialist
in prose and then stopping leaves the work undone — the user asked for the work, not for the
routing decision.

**Announce before you block.** Before a dispatch or a tool sequence you expect to run for more than
about 10 seconds with no output, write one line that names the work and its rough cost, then do it:
`[ivy-loop] verifying minip with the refiner, a few minutes.` A user who sees nothing for a minute
reads it as a hang.

`[ivy-loop]` is this loop's own prefix, as `[ivy]` and `[ivy-scope]` are. Every other
`[ivy-…]` line comes from a hook, and a missing hook line is the one sign that a hook timed out or
never ran. A line of yours under a hook's prefix would pass for that hook having run, so what you
have to say goes on `[ivy-loop]`.

**Clear the protocol's gates first.** Before an `Agent` call to the refiner, builder, reviewer or
experimenter, run Phase 1.4 for the protocol it will work on. A fan-out there that votes SOUND clears
the way in the same turn; a gate left owed or held means no specialist on that protocol this turn.

**Routing is the rule; the exceptions are named.** A workflow specialist doing protocol work is
routed through this orchestrator — **gate critics and `/nct-health`
excepted**: gate critics fan out from this loop, and `commands/nct-health.md` dispatches triage itself.

**Never dispatch a plugin specialist with `Agent(name=…)`.** A *named* dispatch becomes a teammate,
and a teammate inherits `tools` but **not** `mcpServers` — so the agent comes up with every `ivy_*`
MCP tool missing and fails in a way that looks like a broken server rather than a wrong call shape.
Dispatch specialists unnamed, by `subagent_type` alone. Full note in
`.claude/rules/agent-dispatch.md`.

**The entry promise.** A session that touches Ivy — an `ivy_*` MCP tool call or a `.ivy` file edit —
loads this body **once, at entry, whichever door it came through**, and loads it again when the
SessionStart primer re-fires after a context loss. That re-fire is the re-entry trigger, so ignoring
it is a broken promise, not a cosmetic miss. A scope command the user typed is not an entry: a typed
`/set-workspace` or `/clear-workspace` runs without this body. Two hooks keep the promise: a line at
each prompt until this body is loaded (`prompt/orchestrator-entry.py`), and a backstop that denies a
main-thread ivy-tools call or `.ivy` write until it is (`pretooluse/orchestrator-entry.py`).
Maintainer detail and the rulings behind it: `.claude/rules/orchestrator-entry.md`.

**Evidence-gathering belongs to the specialist, not to this orchestrator.** The specialist has the
tools, the preloaded ops-skill, and its own context window. Reading files here to "understand the
problem first" duplicates that work in the wrong window, and is the most common way a correctly
routed request still produces nothing. Phase 1's context scan is the only pre-dispatch reading this
orchestrator does.

Ask the user before dispatching only when one of these holds:

- **Methodology is genuinely ambiguous** and the choice changes the workflow (NCT / NACT / NSCT) —
  use the `AskUserQuestion` under Methodology routing.
- **A Phase 1.5 branch requires it** — the PROJECT.md Resume / Switch / Idle prompt, or a G6 DEFER.
- **Phase 1.6 detected an off-mode Skill invocation** — the Switch / Stay / Cancel prompt.
- **A build is about to be dispatched and its protocol has no open build effort** — the question that
  opens one, under Dispatch below. Reading the build state and the answer's question record for it is
  the other pre-dispatch reading this orchestrator does.

Everything else — which specialist, which files, which phase — is this orchestrator's call. A
dispatch is not a decision needing approval; it is the answer to the request.

## Dispatch — workflow specialist agents

For "do something" tasks, dispatch the matching workflow agent. Before every dispatch, write the active-workflow YAML via the `ivy_workflow_state` MCP tool so warm-resume works:

```
ivy_workflow_state(action="set", workflow="<target>", phase="0", protocol="<protocol>")
```

For a meta dispatch, pass `protocol="plugin"`, whatever the workspace is.

**A build is dispatched into its build effort.** A build's plan and progress are work tickets in a
**build effort**, and opening an effort is the user's act, which no specialist can ask for. So before
every dispatch of the builder (a cold start, a SOUND G0, a warm-resume Resume), read
`ivy_workflow_state(action="get_build", protocol="<protocol>")`. A refusal that says `<protocol>`
names no directory under `protocol-testing/` means the protocol is new: make its folder first. When
the reply's state has an `effort` that names a file
`protocol-testing/<protocol>/.panther-ivy/efforts/<effort>.yaml` whose `closed_at` is absent or null,
dispatch as below. Otherwise open one first:

1. Ask with `AskUserQuestion` whether to open a build effort for `<protocol>`, proposing its goal
   from the request (for example "Build an NCT model of BGP's UPDATE handling, RFC 4271 § 6.3"),
   with "Do not open it" as an option.
2. Read the answer's question record with the `Read` tool, not a shell command (a command that
   expands a variable asks the user's permission first): the last row of `questions.jsonl` in this
   session's Session folder, spelled out in full, `<workspace root>/.observability/sessions/<session id>/` (under
   `$IVY_OBSERVABILITY_DIR/sessions/<session id>/` when that is set), with the session id read as
   § "Where this session's id comes from" says. The row's `id` is the `record_id`.
3. Open the effort, citing that answer, with the goal as the user confirmed or edited it:
   ```
   ivy_workflow_state(action="record", act="open_effort", protocol="<protocol>", state='{"by": "user", "record_id": "<the row id>", "goal": "<the goal>"}')
   ```
4. Name it in the build state. `set_build` writes the file from the state you pass, except four
   hand-kept blocks: leave `layers`, `decisions`, `tracks` and `open_items` out, and the engine keeps
   any written before exactly as written (it refuses a change to one). So start from the `state`
   `get_build` returned, drop those four, keep every other key unchanged, and add the one key:
   ```
   ivy_workflow_state(action="set_build", protocol="<protocol>", state='{"effort": "<the new effort id>"}')
   ```
   shown here with the new key alone; the state you pass also carries every other key `get_build`
   returned.

If the user declines, or leaves the question open, dispatch no build: clear the active-workflow flag
written above, `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned", detail="no build effort opened")`,
say that a build is kept as an effort's tickets and waits for one, and end the turn.

**A build that names an RFC section gets its model information.** When the request, or the build
effort's goal, names an RFC section (`RFC 4271 § 6.3`, `[rfc4271:6.3]`), read that section before
dispatching the builder: `ivy_rfc(mode="section", number="<rfc number>", section="<X.Y>", protocol="<protocol>")`.
Pass the builder, in the optional dispatch field `rfc_section`, the section's requirements that are
not covered (id, level, layer) and its normative statements whose `links` is empty; when the reply's
closing line says the whole result is the preserved output, read them from the file its
`**Preserved**:` line names, never from the cut text. With no workspace set, or the block withheld
as INCOMPLETE, the field carries one line saying why it was not read (`not read: no workspace set`),
so the builder reads one field either way.

Then:

| User intent | Dispatch target |
|---|---|
| Fix failing proof / verifier or compile error / counterexample / refine spec logic; when no implementation under test is named: compile or verify a model (`ivy_compile` / `ivy_verify`), or a request to run verification or the refine workflow by name (a "verify" workflow or skill means refine; the verifier-pattern catalog alone is knowledge); whether a statement in a workspace file makes verification vacuous (an unsound `assume`, a `require` the verifier never checks) | `Agent(subagent_type="panther-ivy-plugin:ivy-refiner-agent", ...)` |
| Run or configure an IUT experiment (`panther run`, its experiment config YAML including its `network_environment` section) / collect its logs and traces / analyse pcap; errors read from a run's output directory, whatever phase or log they come from (the experimenter reads them first) | `Agent(subagent_type="panther-ivy-plugin:ivy-experimenter-agent", ...)` |
| Build / scaffold / extend / add a layer to a protocol model | `Agent(subagent_type="panther-ivy-plugin:ivy-builder-agent", ...)` |
| Coverage / traceability / quality review; extract or list requirements from RFC or spec; building a protocol's requirement manifest (how, or doing it), auditing one against the model, or producing one as YAML (saving it is a build hand-off); report what a model requires or covers | `Agent(subagent_type="panther-ivy-plugin:ivy-reviewer-agent", ...)` |
| Health of the plugin's own tooling (MCP server, LSP, Serena, index, parser); is that tooling or the Ivy source at fault | `Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent", ...)` |
| Plugin source modification (skills, agents, hooks, server code) | `Agent(subagent_type="panther-ivy-plugin:ivy-meta-agent", ...)` |

### Routing rules (non-dispatch cases)

- The knowledge-questions table is plugin-generic theory only. A question answerable only by reading a concrete workspace model, RFC or requirement set is review, not knowledge.
- Listing, extracting or tracing requirements is review even when phrased as "make"/"build". Writing RFC rules into a model as Ivy code (turning a placeholder into a real `require`, adding the precondition an RFC rule demands) is builder, unless a failing verification prompted it (refiner first).
- Index, parser, editor, LSP or MCP-server errors are triage, and so is whether the plugin's own LSP or MCP server is working and why not (its logs, state, failures), even when the prompt says only "LSP" or "MCP"; how that server works is knowledge, and changing it is meta. Refiner handles failures reported by `ivy_verify` or `ivy_compile` on spec logic (an `ivy_check` failure surfaces through `ivy_verify`), including a failure the user suspects is systemic rather than local to one file, and a pasted `ivy_compile` / `ivy_verify` error on a workspace file, even when it asks for syntax knowledge.
- Non-Ivy work (no specs, verification, protocol models, IUT experiments or plugin health) is out of scope: do not dispatch (route: none). Environment problems outside the plugin's own tooling (Docker, Z3 or package availability, file permissions, third-party LSP or Serena documentation) are non-Ivy unless the prompt names an Ivy artifact, a plugin tool, or an Ivy experiment run under PANTHER (how `panther run` starts one, its config YAML, its output directory). Changing PANTHER's own code is non-Ivy.
- Workspace control (`ivy_workspace` set/get/clear; Workspace control) and status or "what next" prompts (The block) are handled inline by this orchestrator; no specialist dispatch (route: inline). A resume prompt re-dispatches the active workflow's specialist (Phase 1.5) instead of being classified again.

Dispatch context (per `agent-dispatch.md`): every dispatch fills `target_files`, `workspace`, `phase_context` plus agent-specific optional fields.

`target_files` takes the scope the user gave you. When the request names no path — "the warnings
of the CoAP option layer", "check this model" — pass that scope through as written and
let the specialist find the files; that search is its first task, and it has the tools and its own
context window for it. Do not read files, run searches, or pull prior session records to resolve a
path first. A fuller `target_files` is never worth the dispatch it costs, and this field is the most
common reason a correctly routed request ends the turn with no `Agent` call at all.

## Dispatch — gate critics

For adversarial-vote gates, dispatch the matching critic agent **3 times in parallel** (single-message multi-Agent pattern; see `references/parallel-dispatch.md`):

| Gate | Critic | When to dispatch |
|---|---|---|
| G0 plan-gate | `g-plan-critic` | After plan approval (post-ExitPlanMode) before executing |
| G0b plan-fidelity | `g-fidelity-critic` | First action after a plan-approved dispatch |
| G1 to G5, G7, G8 | `g-fidelity-critic` | When Phase 1.4's read prints them owed |
| G6 knowledge-capture | `g-knowledge-critic` | On the next cold-start-eligible turn after `record/turn-end.py` (Stop) recorded a batch of fresh candidates |

Critics emit `VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN`. Aggregate via the asymmetric 2-of-3 vote. SOUND → proceed. UNSOUND → halt and surface to user. ABSTAIN → insufficient evidence, never a soft pass and never a WARN. For G0 and G6: re-dispatch with refined input, **capped at 2 consecutive ABSTAIN cycles**, then halt. For G0b and G1 to G5, every vote that is not SOUND holds the gate instead (Phase 1.4, § The hold). G7 and G8 go back to triage (Phase 1.4).

## Post-dispatch sample-verify gate

After a workflow specialist returns a digest, the orchestrator MUST sample-verify the highest-leverage assertable claims before integrating findings into memory or proceeding to the next phase. Procedure: see `references/sample-verify.md`.

Sampling rule: `N = min(3, ceil(claim_count / 5))` highest-leverage claims, prioritized by whose falsity would change the orchestrator's next action.

Schema (mirrors the critic `CITATION_*` contract):

- `SAMPLE_PASS(<claim>, <evidence>)` → integrate as-is
- `SAMPLE_FAIL(<claim>, <expected>, <observed>)` → reject; re-dispatch with falsifying evidence in `prior_findings`
- `SAMPLE_ABSTAIN(<claim>, <reason>)` → integrate with caveat in frontmatter `description:`

Gate fires for review / refine / experiment / build dispatches. Skipped for triage (G7 and G8 cover it) and meta (editorial output, not assertion-dense).

## When a specialist returns

A specialist ends on its terminal-state line, `[ivy-<workflow>] {phase} {verdict}.`, and names what should follow in the `next_dispatch_hint` of its reply: `<intent>: <what to do>`, or `null`. It dispatches no critic, so first run Phase 1.4 for its protocol: `gate_status: OWED` says the run made a gate owed, which `claim` names, and a run can owe one its reply forgot. What happens next is your call, made in this same turn, once those gates have voted and the sample-verify gate above has run:

1. **The request is not done without the next specialist: dispatch it now.** A refiner dispatched with the fix the user chose cannot edit, so when it names `build: apply the fix …`, the builder applies it and the refiner verifies again, all in this turn. `set` the next workflow at `"0"`, announce the wait (§ Dispatch decision), and dispatch, carrying into the prompt what the hint and the reply say: the phase to resume at, or the rewrite to apply. The block's `Was` row reports the change.
2. **Otherwise propose and hold.** After the block, relay the terminal-state line and, when the hint names an intent, write one line under it: `→ /ivy <intent> <protocol>   (proposed next; say anything else and it is reclassified)`. Then end the turn. The user's next message is classified on its own merits: the proposal decides only a message that names no intent ("yes", "go on"), and a typed form always wins over it. With a `null` hint there is no proposal line. A refiner that ends `FAIL`, `UNSOUND` or `ABSTAIN` with a `null` hint could not ask, and its reply holds the diagnosis and the fix strategy: relay that briefing and dispatch no builder, because nobody has chosen the fix yet. When the user picks one, dispatch the refiner with their choice to resume at Phase 7; a structural fix goes to the builder.

The active overlay's hand-off table says which outcome usually needs which specialist. It informs the choice between 1 and 2; you make it.

A reply whose `next_dispatch_hint` reads `ask the user: <question>` handed back a choice only the user may settle, because a specialist cannot ask: ask it in this turn as a determination question (§ Asking the user a determination question), its question, alternatives (the recommended one first) and subject taken from the reply's `claim`, then dispatch that specialist again with the answer, naming the step it resumes at: the step after the question it returned (for the builder, its phase's own `set` when that question was the phase's last step). When the question is routing, such as what follows a run that did not test the implementation, ask it without a framing and act on the answer yourself: dispatch the specialist the choice needs, or stop.

The question `explore <question> with three agents?` is an offer: ask it without a framing, and on a yes run it as `references/parallel-dispatch.md` § "An exploration the user picked" says.

## Asking the user a determination question

A question that settles how a protocol, or the plugin itself, is specified or verified is a **determination question**: a modelling choice, which reading of an RFC to follow, whether a counterexample is a defect, the confirmation of a ruling the user gave in prose, a re-ask of an earlier ruling. Ask it with `AskUserQuestion` and attach a **framing**; without one the answer is recorded as an ordinary question and never as the user's determination. A routing or navigation question (which workflow, which specialist, what to work on next) carries no framing, and neither does a question whose answer the record action cites for a user act, such as opening a build effort or deferring a ticket.

The framing is a JSON object passed as a **string** in the call's `metadata.source`, with one entry per question of the call that is a determination; `index` is that question's 0-based position in the call:

```json
{"framing_version": 1, "questions": [{"index": 0, "subject": {"kind": "requirement_tag", "value": "rfc4271:6.8", "file": "protocol-testing/bgp/bgp_stack/bgp_fsm.ivy"}, "home": "bgp"}]}
```

`subject` is `{kind, value[, file]}`: `kind` is `requirement_tag`, `file_symbol` or `plugin_topic`, and `file` is relative to the workspace root (`protocol-testing/<protocol>/…`; a file outside it, absolute). A `file` in another form is placed (as given, from its last `protocol-testing/` segment, or under `protocol-testing/`) and the line and your context say what it was placed from; one that names nothing is written as given, unstamped, and your context says so. Name `file` beside a requirement tag or a symbol: the recorder stamps that file's commit, and without it the source version is not stamped. When you have not read the file that carries the tag, Grep the tag under `protocol-testing/<protocol>/` first. Always name `home`: without it the answer goes to the home whose workflow flag this session owns, and when no workflow is active there is none, so nothing is written. Mark the recommended option on the card with the `(Recommended)` suffix. The `[ivy-question]` line after the answer names each determination and ticket written, and every part of the framing it could not read. Read `references/framing.md` when the question supersedes, withdraws or corrects an earlier determination, re-asks an earlier ruling, offers a "Leave open" option, states an open discrepancy, or carries citations or gaps.

## Knowledge questions (no agent dispatch)

Generic "explain X" / "what is Y" prompts about plugin-wide concepts only: do not dispatch, read the matching skill on-demand.

The last row is the exception and is deliberate: `reference-drift` is a *procedure*, not a reference, but it is `user-invocable`, writes nothing, and needs no forked context — so this orchestrator runs it inline exactly like a knowledge read, rather than dispatching `ivy-meta-agent` for it. Run it when the prompt asks whether the plugin's own names still resolve, and after any refactor that renamed a skill, agent, workflow or rule: that is when the plugin still imports cleanly and breaks only on the dispatch path nobody exercised.

| Topic | Source |
|---|---|
| NCT / NACT / NSCT methodology | `Skill(skill="panther-ivy-plugin:methodology")` |
| Ivy 1.7 syntax | `Skill(skill="panther-ivy-plugin:ivy-syntax")` |
| MCP tool catalog (parameter matrix) | `Skill(skill="panther-ivy-plugin:ivy-toolkit")` |
| Numbered verifier-pattern catalog (#100-#599) | `Skill(skill="panther-ivy-plugin:verification-failures")` |
| 14-layer specification template | `Skill(skill="panther-ivy-plugin:specification-patterns")` |
| APT 6-stage attack lifecycle | `Skill(skill="panther-ivy-plugin:apt-attack-patterns")` |
| Type-change propagation patterns | `Skill(skill="panther-ivy-plugin:propagation-patterns")` |
| Whether the plugin's own cross-references still resolve — a `Skill()` / `Agent()` call, a name cited in `.claude/rules/`, a `_KNOWN_*` set, a test, an eval or a hook import naming something renamed or deleted | `Skill(skill="panther-ivy-plugin:reference-drift")` |

## Process Flow

```dot
digraph orchestrator {
  start [shape=doublecircle];
  plan_mode [shape=diamond, label="Plan mode active?"];
  entry [shape=box, label="Entry: typed form or prose?\n(prose: classification row first;\na hook shows the twin)"];
  phase_1_scan [shape=box, label="Phase 1: silent context scan\n(read journal last_n=20,\nactive-workflow YAML)"];
  phase_15_handoff [shape=diamond, label="Phase 1.5: resume hand-off\nbranch?"];
  phase_15_g0 [shape=box, label="G0 plan-gate\ng-plan-critic x3\n2-of-3 vote"];
  phase_2_branch [shape=diamond, label="Phase 2: branch by context"];
  dispatch_decision [shape=box, label="Dispatch decision\n(classify -> set active-workflow\n-> dispatch this turn)"];
  dispatch [shape=box, label="Write active-workflow YAML\nDispatch agent OR read knowledge"];
  gate_check [shape=diamond, label="Phase 1.4: a gated specialist?\nowed or held gate on its protocol?"];
  on_return [shape=box, label="Specialist returned:\ndrain its owed gates (Phase 1.4);\nthen next one now, or propose and hold"];
  turn_block [shape=box, label="The block:\nstate row, Was on a change, Next"];
  done [shape=doublecircle];

  plan_authoring [shape=box, label="plan authoring\n(5 steps, inlined above)"];

  start -> plan_mode;
  plan_mode -> plan_authoring [label="yes"];
  plan_authoring -> done [label="ExitPlanMode"];
  plan_mode -> entry [label="no"];
  entry -> phase_1_scan;
  phase_1_scan -> phase_15_handoff;
  phase_15_handoff -> phase_15_g0 [label="fresh plan_approved"];
  phase_15_handoff -> phase_2_branch [label="cold start"];
  phase_15_g0 -> gate_check [label="SOUND: set the plan's workflow\nand phase_before_plan;\ndispatch this turn"];
  phase_15_g0 -> done [label="UNSOUND, or ABSTAIN twice:\nhalt and surface"];
  phase_2_branch -> dispatch_decision;
  dispatch_decision -> gate_check;
  gate_check -> dispatch [label="none, or the fan-out\nvoted SOUND"];
  gate_check -> turn_block [label="held: ask accept or fix;\nor still owed"];
  dispatch -> on_return;
  on_return -> dispatch [label="the request needs\nthe next specialist"];
  on_return -> turn_block;
  turn_block -> done;
}
```

## Red Flags

| Thought | Reality |
|---|---|
| "User asked a question, I'll answer from memory" | Read the matching cross-cutting skill on-demand. Memory is stale. |
| "Refine request — dispatch ivy-refiner-agent immediately" | First write active-workflow YAML; then dispatch. State must be persisted. |
| "I should gather the evidence before dispatching" | The specialist gathers evidence — that is what it is for. Classify, set state, dispatch this turn. |
| "I named the right route, so the turn did its job" | Naming a route is not dispatching one. A route named without an `Agent` call leaves the work undone. |
| "The specialist is back, so the turn is over" | Read its `next_dispatch_hint`: dispatch the next specialist now when the request is not done without it, otherwise write the proposal line. Then close with the block. |
| "The gate only abstained, re-dispatch the critics" | For G0b and G1 to G5 a vote that is not SOUND holds the gate: read the dissent, ask accept or fix, dispatch nothing on that protocol until the answer. |
| "A gate is owed, so fan it out before answering this question" | Only a specialist's dispatch or return on the gate's protocol drains it. Answer the question; the gate stays owed. |
| "G0 plan-gate already passed last turn, skip" | Re-check the journal; G0 verdict is per-plan, not per-session. |
| "I can run `ivyc` directly via Bash" | Iron law: never run ivyc directly; use `ivy_compile` MCP tool. |
| "The refiner returned `Phase 4 PASS (G4 owed)`, so I relay a pass" | Run Phase 1.4 first: the pass is relayed with G4's vote. The refiner owns the 5-step completion gate in `references/completion-gate.md`; never declare a verification passed yourself. |
| "Just need to set workspace, the user said `/set-workspace bgp`" | `/set-workspace` and `/clear-workspace` are the user's scope commands, and both exist. From this loop, call `ivy_workspace(action="set", group="bgp")` (kwarg is `group=`, not `protocol=` or `target=`). |

## References

- `references/completion-gate.md` — 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim gate. Read at claim time.
- `references/parallel-dispatch.md` — single-message multi-Agent dispatch pattern. Read when dispatching multiple critics, or an exploration.
- `references/sample-verify.md` — post-dispatch sample-verify gate (`SAMPLE_PASS / SAMPLE_FAIL / SAMPLE_ABSTAIN`). Read after each review/refine/experiment/build specialist return, before integrating findings.
- `references/framing.md` — the framing's keys, its citation pointers and an example of each kind of determination question. Read when a determination question supersedes, withdraws or corrects, re-asks, leaves a question open, states a discrepancy or carries citations.
- `.claude/rules/iron-laws.md` — full iron-law detail (maintainer reference; the live delivery is `workspace/scope.py`'s card on every `.ivy` write).
- `.claude/rules/agent-dispatch.md` — `<dispatch-context>` schema + failure recovery contract.

## Knowledge Gate

**Knowledge Gate.** When a turn taught something worth keeping (a new pattern, a fix strategy, a surprising verdict), record it as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol, or plugin when none>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Skip the append when the turn taught nothing new. The turn-end hook counts the row, and the knowledge-capture vote of Phase 1.5 decides at a later turn what is kept.

## Your next move on a prose turn

If you loaded this skill yourself, your first ivy-tools call is this turn's classification row (§ Entry, step 2), after the one ToolSearch the schemas need: a hook shows the user the typed twin it carries, so write none yourself. A typed turn, a typed plugin command's turn and a turn in plan mode write none.
