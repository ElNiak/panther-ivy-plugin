# panther-ivy-plugin user guide

The plugin lets you write and verify formal Ivy models of network protocols by talking to Claude
Code. You say what you want in your own words; the plugin works out which kind of work that is,
sends it to the agent that does it, and tells you after every turn where the work stands and what
comes next.

This guide has four parts:

- [Tutorial: your first run](#tutorial-your-first-run) walks you through one small change, end to end.
- [How-to guides](#how-to-guides) solve one problem each, starting with
  [Troubleshooting](#troubleshooting).
- [Reference](#reference) lists the forms you can type, the commands, the lines the plugin prints,
  the gates and the plugin options.
- [Explanation](#explanation) says how the plugin decides what happens next, and what it records.

To install the plugin, follow the README at the root of the plugin's repository. The plugin's hooks
need Python 3.11 and never download it: `uv python install 3.11` installs it.

## Tutorial: your first run

You add one requirement to minip, a small demonstration protocol that ships with PANTHER's Ivy
models. The plugin's builder writes the Ivy; you read what it writes and answer its questions. The
run takes about ten minutes of reading. Running a model against a real implementation needs Docker
and an implementation to test, and is not part of this tutorial.

### Before you start

Start Claude Code in your PANTHER checkout. In the first lines of the session the plugin reports on
its MCP server, the server behind its tools. A healthy start prints one of these two lines:

```text
[ivy-indexing] MCP server ready. Model: ready. …
[ivy-indexing] MCP server up (tools registered) but not ready within <N>s. Model: building …
```

The second line is a healthy start too. The server's model of the protocols takes minutes to build,
and the tools that need it wait for it. Any other `[ivy-indexing]` line means the server is not
usable yet: see [Troubleshooting](#troubleshooting).

minip must have no work in progress. If an earlier session left some, the plugin asks whether to
resume it (see [Troubleshooting](#troubleshooting)); for this tutorial, type `/ivy stop` and start
again.

The status bar is optional. Everything this tutorial asks you to read is in the conversation.

### Step 1 — Say what you want

You do not need to learn any command to start. Type:

```text
I want to add a keepalive timeout rule to the minip ping protocol
```

What you should see first:

```text
[ivy-twin] → /ivy build minip   (say "no" to change it)
```

This line is the typed form of what you just said: the same request, written as the command you
could have typed. The plugin shows it from how it classified your request, before any work starts.
You never have to type it, but now you know what it would have been. If the plugin read you wrong,
saying "no" is the whole correction.

If minip was not your workspace, the next line says that the plugin moved it there:

```text
[ivy-scope] workspace → minip (widen with /clear-workspace)
```

Before the builder starts, the plugin asks whether to open a build effort for minip, and proposes a
goal taken from what you said. Accept it, or edit the goal, in the question panel. The builder may
then ask you questions about the rule before it writes anything: what shape the rule takes, how long
the keepalive interval is, which frame counts as the reply. The plugin puts each one to you in the
same panel. None of these answers is a line you type. Once you have answered, the builder carries on
in the same turn, so this one turn can take the build to its end: the builder writes the layer
before the turn closes.

The turn ends with a block that says where the work stands, then the builder's own line:

```text
[ivy] minip* · build/builder · phase 3
Next: verify the layer you just wrote.
[ivy-build] Phase 3 PASS.
```

The first line is the state row: the protocol, the workflow and the specialist doing the work, and
the number of the last phase that specialist finished, here phase 3, the layer written. The `*`
marks the protocol as the workspace's, which this session has chosen. The block closes
every turn while work is active, so you never have to guess where you are. The last line says how
the builder's phase ended, and the state row names the same phase. Your phase numbers may differ
from the ones shown here, and the `Next:` sentence is worded for your turn.

### Step 2 — Read the clause

minip has no standard document, so this tutorial supplies its one requirement. The builder encodes
exactly this:

> **MINIP-1 §2.1 — Keepalive timeout.** A peer that has sent a `ping` frame and received no `ping`
> frame in reply within the keepalive interval MUST treat the connection as failed and stop sending.

Nothing is typed at this step. The plugin ships a requirement manifest for minip, whose one
requirement has the key `minip1:2.1`. The builder marks the Ivy it writes for this clause with the
tag `[minip1:2.1]`. A tag names a document and a section, `[<doc>:<section>]`; for an RFC the
document is `rfcNNNN`, as in `[rfcNNNN:X.Y]`. Coverage counts a tag only when it equals a key of the
protocol's manifest exactly.

### Step 3 — Let the builder write it

Type:

```text
encode MINIP-1 §2.1 in the ping stack
```

What you should see:

```text
[ivy-twin] → /ivy build minip   (say "no" to change it)
[ivy] minip* · build/builder · phase 3
Next: verify the layer you just wrote.
[ivy-build] Phase 3 PASS.
```

Read the layer the builder wrote before you go on: the builder writes it, and you are the one who
approves it.

The block has no `Was` row this time. A `Was` row appears only on a turn where the workflow, the
specialist or the phase changed, and names where the work stood before. This turn ends where step 1
left it, with the builder at phase 3, so there is no change to report, and a row you have already
read does not repeat itself.

When the builder writes a model file, a gate line may also appear:

```text
[G2 modeling gate] dispatched on <file> -> model <size>
```

Each such edit makes the modeling gate, G2, owed: three critic agents will read the layer and vote
on whether it says what the clause says.
You do not dispatch them, and you cannot skip them. They run when the builder has ended. A gate that is
still owed then runs before the plugin sends more work to a specialist on minip. The plugin runs the
gates that minip owes one at a time, and says so for each:

```text
[ivy-loop] fanning out <gate>: 3 critics, about 90 s; owed since <ts> (artifact: <path>)
[ivy-gate] <gate> <outcome> by <n>-of-3 asymmetric vote (<tally>); <next step>
```

A vote that is not SOUND holds the gate. The plugin explains what the critics found and asks you, in
the question panel and within the same turn, to accept the layer as it stands or to have it fixed.
No more work runs on minip until you answer. If you choose fix, the builder repairs the layer in
that turn, and the work you asked for, such as the verify, waits for your next turn. If you accept,
the work you asked for runs at once. So a turn can end on a gate's verdict, on a question, or on a
repair instead of on the next step of your request: answer it, or send any message to continue.

### Step 4 — Verify it

Type:

```text
verify it
```

What you should see:

```text
[ivy-twin] → /ivy refine minip   (say "no" to change it)
[ivy] minip* · refine/refiner · phase <n>
Was   build · builder · phase 3
Next: read the refiner's diagnosis.
[ivy-refine] … FAIL
```

The specialist changed without you routing anything: the plugin read "verify it" as the refine
workflow and sent it to the refiner. Any gate still owed from step 3 runs first. If that gate holds
and you choose fix, as step 3 describes, this turn ends on the builder's repair instead: its state
row reads `build/builder`, the refiner does not run, and the `Was` row at your next step names the
builder. Otherwise the refiner runs, as below.

On minip this turn ends on a FAIL, and that is expected. Checking a whole test file asks Ivy to
prove what the running test only ensures as it runs, and two things stand in the way: the check does
not see how stream positions add up, and it must prove that the frames the tester itself generates
obey the frame rules. Neither is about the rule you just added. The refiner reports its diagnosis and
stops. It does not change the model, and nothing is sent to the builder. Type the next line as usual.

### Step 5 — Ask what is missing

Type:

```text
what am I missing?
```

What you should see:

```text
[ivy-twin] → /ivy review minip   (say "no" to change it)
[ivy] minip* · review/reviewer · phase 3
Was   refine · refiner · phase <n>
Next: read the findings and pick what to act on.
[ivy-review] …
```

The review runs to its end on this turn, so the turn ends on the reviewer's last line, which says
how the review ended. The reviewer reports minip's one requirement, `minip1:2.1`, as covered: 1 of 1. It cites the
plugin's coverage tool, `ivy_coverage`, as the source of that count, and reports beside the count how
fresh the index it read was. Before the builder's tag the clause was uncovered; the tag is what
made it count. If the reviewer reports zero, an empty scope or the clause as uncovered, see
[Troubleshooting](#troubleshooting).

If the plugin asks whether you meant a review or a status report, pick the review.

### Step 6 — Ask where things stand

Type:

```text
/ivy status
```

A typed form gets no typed twin. The status view lists, in this order:

1. the state row and `Next:`; with no workflow active the row reads `[ivy] minip* · idle`, and one
   line names the workflow that ended last, its last phase and how it ended;
2. open work: the open counterexamples, then each gate owed or held on minip, or `none`;
3. the last gate verdict;
4. the last verification result;
5. the last three transitions between phases, oldest first.

A status turn changes nothing, so it shows no `Was` row. Open work may read `none` here: the review
finished and closed its workflow.

### Step 7 — Stop

Type:

```text
/ivy stop
```

The plugin says what it stopped, or that no workflow was active, and shows no block. Nothing is left
waiting for your next message.

> **A note on knowledge capture.** At some point in the session you may see one of these lines:
>
> ```text
> [ivy-loop] capturing session knowledge: 3 critics, about 90 s.
> [ivy-loop] G6: no fresh candidates
> [ivy-loop] G6 skipped: this session's id did not come from its own environment (source: <source>), so it cannot tell its own g6 record from a peer's
> ```
>
> The plugin is judging which lessons of this session are worth keeping (knowledge capture). To
> switch it off, see [Turn off knowledge capture](#turn-off-knowledge-capture).

## How-to guides

### Troubleshooting

| What you see | What to do |
|---|---|
| No `[ivy-indexing]` line of the two in [Before you start](#before-you-start), or a tool call fails | Say "the tools are broken", or type `/ivy triage`. The plugin sends it to the triage specialist, which runs a health runbook. Do not restart anything by hand first. |
| Answers look stale, or the model holds no files | Say "the index looks stale". No reconnect is needed after the new index is built, unless the server's first load of the stored indexes failed. `ivy_status(mode="health")` shows that failure; type `/mcp` then and reconnect the server. |
| The state row names a protocol you did not mean | Name the one you want in a sentence ("work on minip"). Naming a protocol that is a workspace group sets the workspace, and the plugin prints its `[ivy-scope]` line. The session's first card lists the workspace's groups when none is set, and `ivy_workspace(action="list")` returns them. |
| The plugin finds no workspace, though the folder holds `.ivyworkspace` or `protocol-testing/` | Every user of the machine may write to that folder, so the launchers and hooks run nothing from it: another user could have added a program there. The server's log has a line that begins with `Not used, because other users may write there`. Close the folder with `chmod o-w <folder>`, or work in a folder of your own. If the line says that a folder is not yours, another user owns the checkout or a folder above it, and naming the workspace does not help: use a checkout that is not below that folder. A real folder that root made counts like your own. If the drive shows every folder as open and nobody else can really write there, as with a Windows drive under WSL, set `IVY_WORKSPACE_ROOT` to the folder that holds `protocol-testing/` or `.ivyworkspace` before you start Claude Code. The launchers look at the checkout, the engine, Serena and their program folders, and not at what lies deeper. On a drive that shows another owner than you for everything, this does not help. |
| At the start of a session you are asked to resume, switch or go idle | Earlier work in this workspace was not finished: your own interrupted session, or another session's work here in the last two hours. Answer in the panel, or type its typed form: `/ivy resume` to continue, `/ivy <intent> <protocol>` for something else, `/ivy stop` to end it. You are asked because the record shows a phase ended but cannot show whether the work did. |
| A turn ends on a gate's verdict or on a question, not on the next step | Answer it, or send any message to continue. A held gate waits for accept or fix. |
| At step 5, coverage reads zero, an empty scope, or the clause as uncovered | The layer carries no `[minip1:2.1]` tag. Ask the builder to tag the assertion that encodes the clause. Elsewhere, zero coverage with tags present in the model means a wedged server: say "the tools are broken". |
| A `[GAP: #NN …]` marker in a model file | It is deliberate: it marks a defect a gate found and nobody has fixed yet. Do not delete it. Say "what's missing?" and it becomes a review finding. |
| `[ivy-hook] ERROR start-python.sh: the plugin's hooks do not run` at the start of a session | Run the command that the line names, then start a new session, from the same shell where the line says so. Where the command only shows `uv`'s error, it repairs nothing: start the new session when that error is gone, and from a shell without the variable if one of your shell's variables is the cause. Until then no gate, no journal record and no check of the plugin works. |
| `[ivy-hook] ERROR start-python.sh: the plugin's hooks could not start at this prompt` | Run the command that the line names. The hooks then start again by themselves, except where the line asks for a new session or where the command only shows `uv`'s error: they start again when that error is gone. A variable of your shell reaches the hooks only in a new session, and so does everything that the start of this session should have done, if it gave a line like this too. The line comes at every prompt until then, and no gate, no journal record and no check of the plugin works meanwhile. On a busy machine it can come once, when `uv` answers too slowly. |
| A line you expected from the plugin never appears | The hook that writes it timed out or never ran. `/hook-outcomes` shows how every hook run of the session ended. If it lists no recent run at all, or prints a line that begins with `start-python.sh:`, the hooks no longer start: the plugin's line at your next prompt names the cause. |
| On macOS, a compile ends on a missing Linux header such as `linux/if_packet.h` | Ivy's check and its C++ generation have passed by then; only the native build of the generated tester failed, and the refiner reports it that way. |

### Turn on the status bar

The status bar is optional and shows nothing the conversation does not. To set it up, follow
[the status bar's README](../scripts/statusline/README.md).

### Turn off knowledge capture

Set the plugin option `enable_knowledge_capture` to off in Claude Code's plugin configuration
(`/plugin`). The change applies from the next session start. While it is off, no new knowledge
capture is recorded as owed. A batch this session already owes still runs once, and the candidate
lessons seen while it was off are offered again once it is back on.

### Write a derivation dossier for an evaluator

A derivation dossier shows a reader who has never used the plugin how each question in a protocol's
record was settled. Ask for it in your own words, naming the protocol:

```text
make a derivation dossier for minip
```

The request has no typed form, and the plugin never writes a dossier unasked. It runs its dossier
action, which returns where the dossier is (`location`), the digest of its text (`digest`), and how
many subjects, determinations, open tickets, gaps and reproduced blocks it holds (`counts`). The
reply tells you where the dossier is and what it holds.

The dossier is kept in a dated directory under `.panther-ivy/dossiers/` in the protocol's directory,
with a copy of every preserved output it reproduces, each named by its digest. Code renders all of
it from what the record stores; no model writes any of it.

What an evaluator reads first:

- the header's count of reproduced blocks that matched their source byte for byte;
- the limitations block, which counts every gap and lists the protocol's open tickets;
- the gap marks, each where it occurs: `none cited`, `unresolved: …`, `not verified: …` and
  `unresolvable now: …`.

What the dossier reproduces, and the other words it uses, are explained in
[How work is tracked across sessions](#how-work-is-tracked-across-sessions).

## Reference

### Asking for work

Type one of these forms, or say what you want in prose:

- `/ivy <intent> [protocol]` starts or switches work. The five intents are `build`, `refine`,
  `review`, `experiment` and `triage`. With no protocol, the workspace's protocol is meant.
- `/ivy status` shows where the work stands, `/ivy stop` ends the active workflow, and `/ivy resume`
  continues it.

A request in prose shows its typed form first, and saying "no" corrects it. A request with no typed
form shows none: a question about Ivy or the plugin, a change of workspace, work that is not about
Ivy. When the request names a protocol that is a workspace group other than yours, the plugin moves
the workspace and says so:

```text
[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)
[ivy-scope] workspace → <protocol> (widen with /clear-workspace)
```

### Commands

| Command | Arguments | What it does |
|---|---|---|
| `/set-workspace` | `[group \| path/to/test.ivy] [roles]` | Set the protocol this session's Ivy tools work on; with no argument, report the current scope |
| `/clear-workspace` | — | Clear that scope, so that it is every layer again |
| `/nct-health` | — | Run the nine-step health runbook for the plugin's language server and MCP server |
| `/nct-iut-test` | `<protocol> <test_name> <iut_name> [version] [timeout]` | Run an Ivy test against an implementation under test, through PANTHER |
| `/injections` | `[session-id] [--agent <id \| type \| "main thread">]` | Show what the plugin's hooks put in front of the model this session, with sizes and anything dropped |
| `/hook-outcomes` | `[session-id] [--agent <id \| type \| "main thread">]` | Show how every hook run of the session ended, and how long each hook takes |

### The alias table

Concrete things you might say, and where each one goes:

| You say | Intent | Typed form | Who handles it |
|---|---|---|---|
| "add clause 6.5", "encode this requirement", "model the Hold Timer" | `build` | `/ivy build <protocol>` | `builder` |
| "is it correct?", "this counterexample", "fix the predicate" | `refine` | `/ivy refine <protocol>` | `refiner` |
| "what am I missing?", "coverage", "traceability" | `review` | `/ivy review <protocol>` | `reviewer` |
| "run it against a real implementation", "test against FRR" | `experiment` | `/ivy experiment <protocol>` | `experimenter` |
| "the tools are broken", "nothing responds", "0% coverage" | `triage` | `/ivy triage` | `triage` |
| "what does an isolate do?", "work on minip" | — | — | `inline`: the plugin answers without sending it to a specialist |
| a request that is not about Ivy | — | — | `none`: the plugin does not route it |

### The block at the end of a turn

```text
[ivy] <protocol>* · <workflow>/<specialist> · phase <n>
Was   <workflow> · <specialist> · phase <n>
Next: <one sentence, with its reason when it has one>
```

- The state row says where this turn left the work. A phase is the number of the last phase the
  specialist finished, from 0 to 7, or 3 for a builder an owed gate stopped in Phase 3.
- The `Was` row appears only when the workflow, the specialist or the phase changed on this turn.
- `Next:` is the step that follows, with its reason when it has one.

A turn carries the block when it ends with a workflow active or ended one, and so does `/ivy status`.
The first turn of a conversation with nothing active carries the idle form, `[ivy] <protocol>* · idle`,
or `[ivy] no workspace · idle` when no workspace is set, with a `Next:` that says how to begin.
`/ivy stop` shows no block.

When a specialist finishes, the plugin shows its last line, `[ivy-<workflow>] <phase> <verdict>.`,
and, when the specialist named a next step, proposes it:

```text
→ /ivy <intent> <protocol>   (proposed next; say anything else and it is reclassified)
```

A proposal decides only a reply that names no intent, such as "yes" or "go on". A typed form always
wins over it.

### Lines the plugin prints

The plugin's hooks write lines into the conversation for you to read. A line can end with
` -> model <size>`: the size of what the same hook put in front of the model, or `DROPPED (<event>)`
when it could not. A line that carries a warning starts with its cause:

```text
WARN: <cause> | [ivy-…] <message> -> model <size>
```

| Line starts with | When | What it tells you |
|---|---|---|
| `[ivy-workspace]` | session start | The plugin found your PANTHER checkout; the card names the workspace and the state of the MCP server |
| `[ivy-indexing]` | session start, and before a tool call | Whether the MCP server and its index are ready |
| `[ivy-startup]` | before a tool call | The MCP server is still starting, so the call waits |
| `[ivy-health]` | before a tool call | Whether the MCP server answers |
| `[ivy-cleanup]` | session start and end | Leftovers of interrupted sessions were cleared |
| `[ivy-resume]` | session start | An unfinished workflow was found in this workspace |
| `[ivy-scope]` | any turn | The plugin moved your workspace to the protocol you named |
| `[ivy]` | end of a turn | The state row of the block |
| `[ivy-loop]` | any turn | The plugin announces work that takes a while, or a gate it runs |
| `[ivy-<workflow>]` | end of a specialist's work | How the specialist's work ended, for example `[ivy-refine]` |
| `[G2 modeling gate]`, `[G3 test-spec gate]` | after a model edit | The edit made a gate owed (`dispatched on`), or the file is outside the protocol being worked on and no gate reads it (`not owed on`) |
| `[G4 verification gate]`, `[G5 trace-analysis gate]` | after a verification or a run | The result made a gate owed |
| `[ivy-gate]` | when a gate's third critic returns, or stops when it ran in the background; also when a critic starts in the background, when a critic is sent another message, when its later answer closes the gate again, and when you type while a gate still waits for votes | How the gate's vote came out, and what happens next, or for which critic it waits; that a critic has started and has not voted yet; what becomes of a later answer; the new outcome, which replaces the first one; or that the round goes on while its critics run, or was abandoned: its votes are then dropped, a reply that comes later is not counted, and the gate runs again |
| `[ivy-laws]` | before a model edit | The four rules every model edit is held to were given to the model |
| `[ivy-workspace-scope]` | before a model edit | The file is outside your workspace |
| `[ivy-drift]` | around a model edit or a verification | A model edit made the protocol's last recorded result stale |
| `[ivy-block]` | before a shell command | Ivy was run directly; the plugin's own tool does the same with structured output |
| `[ivy-question]` | after you answer a question | Your answer was recorded |
| `[ivy-prompt]` | at your prompt, and before a specialist or a critic starts | The whole prompt was saved on disk; see [What the plugin records and shows](#what-the-plugin-records-and-shows) |
| `[ivy-session]` | end of a turn | The turn was recorded, and where the session summary is |
| `[ivy-summary]` | end of the session | The session summary was written |
| `[ivy-noop]` | any | A hook ran and had nothing to do; you can ignore these |
| `[ivy-hook]` | any | A hook failed or did not finish; the line names it |

### Gates

A gate is a check the plugin runs on your work: three critic agents read the result and vote, and
two of three decide. A vote is SOUND (the work holds), UNSOUND (the critics found a defect, cited as
a pattern at a place in a file) or ABSTAIN (they could not tell, which is not a pass).

| Gate | What it judges | Who runs it | Under which workflows |
|---|---|---|---|
| G0 plan | A plan you approve, before any work on it | The plugin, on the turn after you approve | — |
| G0b plan fidelity | The first action after a plan is approved, against the plan | Recorded by a hook, run by the plugin | any |
| G1 exploration | The builder's plan of the layers, before it writes them | Recorded by a hook, run by the plugin | — |
| G2 modeling | A model file Claude wrote in the protocol being worked on | Recorded by a hook, run by the plugin | build, refine, review |
| G3 test spec | A test specification Claude wrote in the protocol being worked on | Recorded by a hook, run by the plugin | build, refine, review |
| G4 verification | A verification result | Recorded by a hook, run by the plugin | — |
| G5 trace analysis | A run against an implementation | Recorded by a hook, run by the plugin | any |
| G6 knowledge capture | Which lessons of a session are worth keeping | Recorded at a turn end, run by the plugin | — |
| G7 diagnosis | The triage specialist's diagnosis, before you are asked about a restart | Recorded by a hook, run by the plugin | — |
| G8 repair | The triage specialist's repair, before it is reported | Recorded by a hook, run by the plugin | — |

You do not dispatch the critics and you cannot skip a gate. Gates watch the edits Claude makes; a
file you change in your own editor raises none. A vote that is not SOUND on G0b or G1 to G5
holds that gate: work on the protocol waits until you answer accept or fix. On G7 or G8 it sends the
triage specialist back to work. An UNSOUND vote also opens a ticket for each defect it cites, and a `[GAP: #NN …]` marker in a
model file shows where one sits. The gate does not run again on the file it judged while one of those
tickets is open and not deferred; one that G5 opened holds back the review of every later run. A
ticket closes when the repair has fixed its defect, and only you can defer one.

G2 and G3 watch only the protocol the active workflow is for: the files under
`protocol-testing/<protocol>/`. When Claude writes a model file or a test specification anywhere else
under one of their workflows, such as in another protocol or in Ivy's standard library, which every
protocol shares, no critic reads it, and a line says so:

```text
[G2 modeling gate] not owed on <file>: it lies outside this checkout's protocol-testing/<protocol>/, so no gate audits it -> model <size>
[G3 test-spec gate] not owed on <file>: it lies outside this checkout's protocol-testing/<protocol>/, so no gate audits it -> model <size>
```

Most votes are recorded by a hook when the third critic returns, or stops when it ran in the
background, and the plugin records a vote itself only when the hook recorded none. Either way the
record names the workflow that was active, never the specialist.

### Plugin options

Set them in Claude Code's plugin configuration (`/plugin`). Each change applies from the next
session start, or from the next start of the server it configures.

| Option | Default | What it does |
|---|---|---|
| `log_level` | DEBUG | How much the language server and the MCP server log |
| `enable_serena` | off | Start the Serena MCP server as well |
| `force_reinstall` | off | Reinstall the language server on every server start, for a local development copy |
| `observability_enabled` | on | Write the session's structured event log |
| `observability_log_level` | WARNING | The level at which server log records also go to that event log |
| `injection_mirror` | off | Print the full text of everything a hook puts in front of the model, not only its size |
| `enable_knowledge_capture` | on | Run knowledge capture; see [Turn off knowledge capture](#turn-off-knowledge-capture) |
| `enable_ticket_claim` | off | Record which tickets of a hand-run tracker this session holds |
| `session_folders_cap_gb` | 10 | How large, in gigabytes, the session folders of one checkout may grow before the oldest are removed |
| `starting_workspace` | (empty) | The workspace a new session starts with when it has chosen none |
| `startup_wait_seconds` | 10 | How long a session start waits for the MCP server, from 0 to 10 seconds |
| `performance_profile` | balanced | How much parallel work each server may do: `low`, `balanced` or `high` |
| `tool_timeout_scale` | 1 | How many times longer every tool call may run, from 1 to 10 |
| `enable_rfc_offline` | off | Never fetch an RFC from the network; use the cache or a local file |
| `enable_prewarm_model` | off | Build the model of the protocols in the background at server start (off: built at the first tool call that needs it) |
| `enable_prewarm_graph` | off | Build the requirement graph in the background at server start (off: built at the first tool call that needs it) |

### Glossary

**Intent**: Something you ask the plugin to do, in your own words. The plugin classifies it and
routes it; you never name a destination.

**Workflow**: The arc a piece of work follows from your request to its end. There are five: `build`,
`refine`, `review`, `experiment` and `triage`. You never pick one; the plugin does.

**Specialist**: The agent doing the work at the moment: the builder, the refiner, the reviewer, the
experimenter or triage. You see its name as state, never as a choice.

**The loop**: What the plugin does on every turn: read the turn, classify the request, send it to a
specialist, gate the result, and report where the work stands.

**Phase**: A specialist's own internal step, numbered 0 to 7. The state row shows the number of the
last one it finished.

**Stage**: A numbered stage of a testing methodology, such as NCT's ten. Stages are taught, never
recorded as state.

**Step**: An ordinary numbered step in a procedure, such as the nine steps of the health runbook.

**Workspace**: The protocol, or test file, a session's tools look at. Each session chooses its own.

**Starting workspace**: The workspace a session starts with when it has chosen none: the one named
in a plugin option, or none.

**Layer**: A named part of a protocol model, such as its types or its frames.

**Verdict line**: The one line that states how a verification or a compile ended.

**Gate fan-out**: The three critics dispatched for one gate on one turn. Their votes decide the
gate.

**Held gate**: A gate whose vote was not SOUND and whose question you have not answered. Work on its
protocol waits until you answer accept or fix.

**Knowledge capture**: The gate that judges which lessons of a session are worth keeping.

**Plugin option**: A value you set for the plugin in Claude Code's plugin configuration.

**NCT**: Compliance testing: does the implementation do what the standard requires?

**NACT**: Security testing: what does the implementation do under adversarial input?

**NSCT**: Simulation: how does the implementation behave in a modelled network?

**Effort**: A piece of work too large for one session: a goal, its tickets and its fog. A build
runs in a build effort.

**Ticket**: One unit of work sized to one session: a question, research or work.

**Blocker**: A ticket another ticket waits on.

**Claim**: A session's record that it is working a ticket. While it lasts, only that session or
you may release, close, note or amend the ticket.

**Release**: The end of a claim without closing its ticket, with a note on what landed and what is
left.

**Close**: The act that ends a ticket: done, out of scope or abandoned.

**Fog**: Work an effort can tell is coming but cannot yet phrase as a ticket.

**Standing report**: What a protocol's record answers when asked what is still undecided, what is
still to do and who decided the rest.

**Derivation dossier**: Each determination in a protocol's record, reproduced word for word by
code, for an evaluator.

## Explanation

### How the loop works

You ask for work by intent, not by place. Each of the five workflows is a shape of work with its own
steps, its own gate question and its own end:

| Workflow | What it does | Its gate question | It ends when |
|---|---|---|---|
| `build` | Writes or extends a protocol model, layer by layer | Does each layer and test say what its requirement says? | The layers are written and their gates have voted |
| `refine` | Compiles a test, verifies it, and diagnoses a failure | Does the verification result hold? | The verification passes, or its failure is diagnosed |
| `review` | Audits which requirements the model covers, and how well | Do its findings rest on a fresh coverage result? | The findings are reported |
| `experiment` | Runs a test against an implementation and analyses the trace | Does the trace match the model? | The run's trace is analysed |
| `triage` | Repairs the language server and the MCP server | Is the diagnosis right, and did the repair work? | The tools answer again |

You never pick a workflow, and a specialist appears only as state, in the block.

### Transitions

You never hand work from one specialist to another. When a specialist's work needs another's, the
plugin sends it in the same turn, and the `Was` row reports the change. When it only suspects what
comes next, it proposes the next step and waits. A proposal decides only a reply that names no
intent, and a typed form always wins over it.

The resume question at the start of a session exists because the record shows that a phase ended,
not whether the work did. It is the one place the plugin asks before doing anything.

### What the plugin records and shows

The lines the hooks print are written for you. They also show that each hook ran: a line that should
appear and does not means its hook timed out or never ran. What reached the model, if anything, is
the size a line ends with.

Before work that takes more than about ten seconds, the plugin says what it is doing and roughly how
long it will take, on a line of its own:

```text
[ivy-loop] verifying minip with the refiner, a few minutes.
```

Knowledge capture can run in your first session. It becomes owed at the end of a turn on which a
workflow was active and the session has produced lessons it has not judged yet, and it runs on a
later turn that has no workflow to resume. You see it announced; you do not control it, except
through its option.

When the plugin classifies a request you made in prose, it records the typed form it chose and the
opening of your message, at most 512 bytes, in the protocol's journal on disk. These records are
what the plugin's routing is measured against.

While a workflow is active, the plugin also saves every prompt you type, whole, and the line reads:

```text
[ivy-prompt] recorded 1 prompt (212 B) to <protocol>/.panther-ivy/preserved/prompt/<digest>
```

The other records of the work lie beside it, in the same `.panther-ivy/` folder of the protocol:
what the agents were asked and replied, what the tools returned, your answers and the reasons for
them, tickets and efforts. No option switches this off, and git does not ignore these files. **Look
through `.panther-ivy/` before you commit or publish a protocol's folder**, above all after a prompt
that held something private.

If `.panther-ivy`, or a folder in it, is a link that leads out of it, or if the repository brought the
protocol's folder along as a link that leads out of the workspace, a citation is not resolved through
that link, and the text of a prompt or an output is not stored behind it: the line then says
`not preserved` and why. The plugin's hooks still read and write the journal, the active workflow,
tickets and records behind the link. The ivy-tools server refuses them and names the link, so put the
folder itself in the link's place.

With or without a workflow, the session's log folder, `.observability/sessions/<session id>/` in the
workspace, keeps the first 100 characters of each prompt, the first 200 of each Bash command, and
the path of each file read or written. It also keeps the first 500 characters of a failed tool's
error, the first 200 of each web address, and for each `ivy-tools` call the first 200 characters of
each parameter and the first 4,096 of the reply. The plugin option `observability_enabled`, set to
off, switches this log off.

If the repository brought `.observability` along as a link that leads out of the workspace, the log
folder is below the temporary folder instead. A link that you made yourself is followed, but when git
gives no answer, the link is not followed. A hook waits 1.5 seconds for each of git's answers and a
server 10. So with a link of your own that leads out and a very slow git, some hook records can be in
the temporary folder while the server's log is where the link leads. To avoid that, name the folder in
`IVY_OBSERVABILITY_DIR` instead of making a link.

A few small files stand in the temporary folder `/tmp`, such as the one that holds the session's id.
On a computer that you share with other users, set `IVY_LSP_RUNTIME_DIR` to a folder that only you
can open.

At each turn end of a session that touches Ivy, the plugin keeps a session summary on disk, and the
turn-end line names its file. The model never sees it.

### How work is tracked across sessions

Some work takes more than one session. The plugin keeps a record of it on disk, in the protocol's
own `.panther-ivy/` directory, so a later session, or another session running beside yours, can see
what is settled and what is left. These are the words its questions, its refusals and its reports
use:

- An effort is a piece of work too large for one session: a goal, the tickets filed in it, its fog,
  and notes. A build runs in a build effort: before the builder starts, the plugin asks whether to
  open one and proposes a goal ([step 1](#step-1--say-what-you-want)). An effort that still holds an
  open ticket does not close.
- A ticket is one unit of work sized to one session. It is a question, settled by a determination
  (the answer, who gave it and why, kept in the record); research, answered by findings; or work,
  done with its evidence cited. The plugin opens some tickets itself: an UNSOUND gate vote opens a
  work ticket for each defect it cites ([Gates](#gates)).
- A blocker is a ticket another ticket waits on, and a ticket is blocked while any of its blockers
  is open. The builder files one work ticket for each model file it plans, and each file's ticket
  waits on the tickets of the files it includes, so the build order is its blockers.
- A claim is a session's record that it is working a ticket, made before its first write for it. A
  blocked or closed ticket cannot be claimed. While a ticket is claimed, only the session that holds
  it, or you, may release it, close it, add a note to it or amend it: once the claim names the
  session that holds it, the plugin refuses the same act from any other session. When a session
  clears its workflow, it is told each claim it still holds.
- A release ends a claim without closing the ticket, with a note saying what landed and what is
  left. The next session to take the ticket claims it afresh.
- A close ends a ticket as done, out of scope or abandoned, and records who closed it and when. A
  question closed as done cites the determination that settled it.
- Fog is work an effort can tell is coming but cannot yet phrase as a ticket. It becomes tickets as
  other tickets close.
- The Standing report is what a protocol's record answers when asked what is still undecided there,
  what is still to do and who decided the rest. It is worked out afresh each time and never kept.
- The Derivation dossier is the evaluator's view of the same record: each determination in a
  protocol's record, reproduced word for word with what it cites
  ([Write a derivation dossier for an evaluator](#write-a-derivation-dossier-for-an-evaluator)).

A session can take a ticket that is open, not blocked and not claimed.

Your own acts on the record have no typed form: opening or closing an effort, changing its goal,
and closing, releasing or deferring a ticket. Each is put to you as a question in the conversation,
and only your answer to that question records it, so none of them can be made in a headless
(`claude -p`) session.

### Where the developer reference lives

For the plugin's internals, read the plugin's own `README.md`, beside the `docs/` folder that holds
this guide. The glossary `CONTEXT.md` and the decision records under `docs/adr/` are at the root of
the plugin's repository.
