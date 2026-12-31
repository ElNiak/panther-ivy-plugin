---
paths:
  - "hooks/**"
  - "scripts/**"
---

<purpose>
Maintainer-facing internals split out of `journaling-contract.md` on 2026-09-09. Nothing here is
model-facing at runtime: §11 is cited only by four files under `hooks/scripts/`, §12 by nothing at
all, and §10's schema is consumed by `scripts/render-project-md.py`. The contract proper keeps the
runtime discipline (§1, §2, §5, §6, §8) and the orchestrator's own event types.

Two of the plugin's own hooks already agreed these are not the contract: `contract-check.py` validates
§1-§9 only, and `contract-inject.py` tells specialists "The contract has nine sections". The split
makes that claim true.
</purpose>

### 4.2 Write locking

`append_journal_event` and `rotate_journal` (`hooks/scripts/lib/workflow_state/journal.py`) now hold a per-file `flock` (`lib/workflow_state/locking.py::journal_lock`) for their whole read-modify-write sequence. This section used to assume a single sequential writer and no file locking at all; that assumption did not hold in practice — four concurrent writers appending 50 events each left only 52 of 200 entries on disk before the lock was added (see the `journal.py` module docstring). `flock` is advisory, so the cross-process half of the race is closed only because the ivy-lsp MCP server process — which writes the same file independently from a separate process — takes the same lock: `ivy_lsp/mcp/tools/journal_locking.py` is a deliberate duplicate of `locking.py` (separate packages, no import path between them) and derives the identical `<journal>.lock` sidecar. Changing the lock path in one repo without the other silently reopens the race instead of failing.

**The record lock, and the order of the two.** Each home has a second sidecar, `records.lock` in its `.panther-ivy/`, held for every write of a determination, ticket or effort: `locking.py::record_lock` here, `journal_locking.py::record_lock` in the engine, the name pinned equal by `tests/test_record_schema_parity.py` and the engine's `tests/test_journal_cross_process_locking.py`. A record writer takes it first and appends its journal row inside the hold through `append_journal_event`, which takes and releases the journal lock itself. Neither lock is re-entrant, and both modules enforce the order before any `flock`: each thread notes the sidecar paths it holds, a second take of a path it holds raises `LockOrderError`, and so does `record_lock` while the thread holds a `workflow-journal.yaml.lock`. The note is keyed by path because `journal_lock` is also the side-state store's sidecar lock, and holding a slot's lock around a record write stays legal. The record shapes the lock guards are `lib/workflow_state/record_schema.py`, mirrored by the engine's `ivy_lsp/mcp/tools/record_schema.py` and held equal by the same parity test.

**An idempotent writer checks and appends in one critical section** (hook-review ticket 44). `journal_lock` is a plain `flock` on a freshly opened sidecar and is **not reentrant**, and `append_journal_event` takes it itself — so a writer cannot wrap "is it already recorded?" and the append in `journal_lock` (that deadlocks), and a check made before the call races a parallel run of the same writer. `append_journal_event` therefore takes a keyword-only `skip_if`: a callable handed the journal's entries as the read door returns them while the lock is held; when it returns True nothing is written and the call returns `None` (distinct from `False`, a rejected event type or a journal that cannot be written). Keep it pure and quick — it runs under the lock. `record/phase-gates.py` uses it so two parallel `set(workflow="build", phase="2")` calls in one message write one `gate_dispatched{g1}`, not two.

What no longer needs to be assumed, now that writes are locked:

- ~~PostToolUse hooks fire in `hooks.json` order~~ — per `postuse-hook-ordering.md`, PostToolUse hooks fire in parallel and firing order was never a real guarantee. The lock, not ordering, is what prevents two concurrent PostToolUse writers from clobbering each other.
- Ops-skills still run one after another: the loop dispatches a specialist and reads its reply before it dispatches the next — this remains true and is unrelated to the journal lock.
- Critics dispatched in parallel (G0 / G0b / G6 each fire 3 critics) do NOT write the journal — they return verdicts, and `record/return-shape.py` writes one `gate_verdict` on the third, and another that supersedes it for each late reply it counts from a critic resumed with `SendMessage` (`journaling-contract.md` §6.2; the closed fan-outs are the side-state slot `CLOSED_ROUNDS`). The tally is accumulated in the side-state slot `GATE_TALLY`, one locked value per gate, `{dispatch, unbound, entries, dispatched, dispatched_at, launched, ended, resumed, after_notice}`: `record/agent-dispatch.py` opens it at PreToolUse:`Agent`, and `record/return-shape.py` appends each return at PostToolUse:`Agent` (or PostToolUseFailure), or at the SubagentStop of a critic that runs in the background, once for each dispatch in `dispatched` (the readable answer of a resumed critic replaces its own `UNREADABLE` entry), under the gate read from **that return's own** dispatch `description`, then closes and deletes the value under the same lock on the third. For G0b, G1–G5 and G6 the opener binds `dispatch` to the `gate_dispatched` row the fan-out answers (`lib/workflow_state/owed_gates.py::bind_dispatch`, computed before the update and written by the critic that opens the round), keeping its home, `event_id`, `workflow`, `phase`, `artifact` and `preserved_output`, or puts why none was bound in `unbound`; every row and record of the vote goes to that home. `dispatched` holds the `tool_use_id` of each critic's dispatch with its number or null, and a return counts only when it carries one of them; `dispatched_at` is the time of the last dispatch; `launched` holds the round's critics that run in the background, by agent id, written by `record/return-shape.py` when their launch returns; `ended` lists the critics that have stopped, and `resumed` holds, by agent id, when a `SendMessage` started one again, until its next stop, both written by the same hook, whose closing line names the critics still in `resumed` as ones to wait for (to the orchestrator only when the third vote is an `Agent` result; the line of a stop reaches the user). The closed fan-out keeps its own `resumed`, which a message to one of its critics adds to and a critic's stop or readable answer takes from, so that the line of a gate closed again still names the others; `after_notice` is set by `prompt/style.py` when a notice that Claude Code delivers as a prompt came while the round was open, and when a prompt of the user kept the round (`journaling-contract.md` §6.2 has the rule for a new round). A list left in the old shape reads as bound to nothing, and the next dispatch drops it. Each entry is one return: `verdict` (the token or `UNREADABLE`), `call` (the `tool_use_id` of the dispatch it answers, which votes once), `line` (the reply's verdict line, the one that names a finding when several give the verdict), `disagreement` (the different verdicts of one report, strictest first, else null; the `gate_verdict` row's `disagreements` is written from it), `reason` (the first paragraph under the rubric's label after that line, else after the first that gives the same verdict, `REASON:` for an ABSTAIN and `JUSTIFICATION:` for the others, or under the other of the two when only that one is there; else null), `number` (the critic's number in its dispatch description, `G4 critic 2`, else null), `at` (when the vote was cast, which a late reply has to be newer than), `model` (`resolvedModel`, verbatim), `agent_id` (from the call's result, or, when that names none, from the meta file whose `toolUseId` is the call), `reply` (for G1–G5 the reply's preserved-output pointer, kept at that return, or why not), `prompt` (the dispatch prompt's pointer) and, in the answer of a resumed critic, `counted_at_stop` (true when its stop counted it, until a message's result has told the orchestrator so or the critic stops with another verdict). The vote reads only `verdict`; the records name a critic `critic <number> (agent <agent_id>)`, by its return order when `number` is null and with no agent when `agent_id` is, so its transcript `subagents/agent-<agent_id>.jsonl` can be found; the gate tally writer reads the rest after the `gate_verdict` append has released the journal lock, and takes the home's record lock for its records then. Two fan-outs of different gates therefore never mix. Until 2026-09-23 the count ran on SubagentStop, which carries no description, so a return was attributed to "the one open gate" and nothing was written while two were open (hook-review ticket 27's R2, landed by ticket 42). **A fan-out abandoned short of three is dropped by the gate's next fan-out, or discarded by `prompt/style.py`** at a prompt of the user that finds none of its background or resumed critics running, or no dispatch, resumption or vote of it in the last ten minutes. That hook deletes the short list under the slot's lock and writes no `gate_verdict`; the gate stays owed (R5). The discard runs only under the payload's session: a prompt whose payload names no session discards nothing and says so (hook-review ticket 47, 2026-09-29; until then the hook resolved an ambient id and could delete a peer's in-flight tally).

What the lock does not resolve on its own: `hooks/scripts/record/agent-dispatch.py` (the PreToolUse:`Agent` / `SubagentStop` hook) calls `append_journal_event` on every dispatch of one of the six specialist agents, and — unlike critics — specialists are explicitly dispatched in parallel by two ops-skills: `skills/scaffold-ops/SKILL.md` Phase 5 ("Dispatch `ivy-reviewer-agent` and `ivy-reviewer-agent` in parallel via two `Agent` calls in one message") and `skills/meta-self-mod-ops/SKILL.md`'s review loop. Each `Agent` call fires its own PreToolUse / `SubagentStop` hook process; the lock serializes their writes so neither is lost, but does not change the fact that two processes are racing to append at all. `hooks/scripts/mcp/retry.py`'s `PostToolUseFailure` hook writes `progress{kind: mcp_retry}` outside the ops-skill/orchestrator sequencing above (a transient MCP-tool failure can land mid-turn, while an ops-skill or the orchestrator is itself mid-write) — the same lock covers this writer too.


### 4.3 Session ownership of the active-workflow file

`.panther-ivy/active-workflow` is shared across concurrent sessions **by design**: that sharing is
precisely what lets a later session warm-resume an earlier one's workflow (§2, Phase 1.5). It is
therefore the right answer to *"is there outstanding work in this protocol?"* and the wrong answer to
*"what is THIS session doing?"*, and a consumer that conflates the two shows one session another
session's state. That was live: the UserPromptSubmit style hook composed its overlay from whatever
the file named, so a **build** overlay demanding a layer-progress table arrived in a
plugin-maintenance session, and a **triage** overlay in another, neither matching what those sessions
were doing.

The file therefore carries a fifth field, `session_id`, naming the session that last set the
workflow. Consumers needing session scope compare it against their own id; **warm-resume ignores it
by design**, because outstanding work is resumable by whichever session comes next.

**The stale-clear path is now such a consumer (ticket 18, 2026-09-12).** `cleanup/stale-workflow.py`
deletes a >2 h flag only when the recorded id is **not** the calling session's own
(`flag_is_ours`), because a `--resume` **reuses** the session id — so the hook was deleting its own
caller's flag and forcing a cold start where a warm resume was exactly what the user asked for.
Measured: 20 of 23 multi-SessionStart sessions span more than the window, one by 69.8 h. Note this
does **not** contradict the sentence above: warm-resume still ignores `session_id` and will still
offer a *foreign* outstanding workflow. What changed is only which flags survive long enough to be
offered. See §10.5 for the expiry consequence.

Two properties of the stamp are load-bearing and easy to get wrong:

- **It is applied by a hook, after the write, not by the writer.** On the set path the real writer is
  the `ivy_workflow_state` MCP tool, which runs in a separate server process and is handed no session
  identity — `_handle_set` receives only `(ctx, protocol, workflow, phase)`. `record/workflow-session.py`
  (PostToolUse on `mcp__.*ivy_workflow_state`, `action="set"` only) does receive `session_id` and
  stamps the file the tool just wrote. Adding a caller-populated `session_id` parameter was rejected
  for the reason given in `.claude/rules/agent-dispatch.md`: a caller-side instruction competes with
  everything else in a model's context, while a hook fires every time.
- **The MCP tool rewrites the whole mapping on each `set` and so drops the field**, which the same
  hook re-adds on that same tool call. The field is consequently *absent* — never stale — between
  those two points, and absent on any file written before it existed. Consumers must treat absence as
  "not mine" rather than as a match; an absent overlay is recoverable on the next `set`, whereas a
  wrongly composed one silently mis-styles a session.

**The journal row carries the same stamp, by the same mechanism** (journal map tickets 02 and 14,
2026-09-21). Every row's envelope has a `session_id` beside `event_id`. A hook writer fills it from
its own payload (`payload_session_id`, never an ambient fallback). The engine cannot — `_handle_set`
still receives no session identity — so it writes `null` and **returns the `event_id`(s) it wrote**;
`record/journal-stamp.py` (PostToolUse on `ivy_workflow_state` and `ivy_verify`) then rewrites
exactly those rows' `session_id` under `journal_lock`, through `load_entries` / `dump_entries`, and
never overwrites a row already stamped. Two rows are left `null` on purpose: a `superseded`
`workflow_ended` (the flag it ended may have been a peer's, so the tool does not name it) and the
stale sweep's `expired` end (the sweeper is not the owner). The 1,171 rows written before the key
existed stay as written and read as `null` = "not mine"; `owed_gates` reads this envelope key.

**The record carries the same stamp, by the same mechanism.** A record act
(`ivy_workflow_state(action="record", act=…)`) writes a determination, ticket or effort file with
every session field `null` — a claim's `session_id`, the `by` of a session's note or history entry,
a citation's `attached_by`, a determination's `session_id` and `ai_stamp` — and returns the act's one
timestamp, `at`, which each of those fields carries beside it. `record/journal-stamp.py` fills exactly
the `null` fields whose timestamp is that `at` (`lib/record_stamp.py`), under the home's record lock
and before it takes the journal's lock for the act's rows. A field of another act never matches, so
a peer's unstamped entry is never given this session's id, and a field already written is never
rewritten. The other records a determination act wrote are stamped in the same hold, by the same
rule, from the ids its result names: each determination a supersession named (`superseded_ids`),
whose `supersession` entry carries the act's `at`, and the question ticket a withdrawal reopened
(`question_ticket_id`), whose `reopen` entry does; a ticket the withdrawal opened instead has no
session field. A withdrawal that reopens several tickets names only the first, so the others keep
`by: null`. One of these records the hook cannot read is a `WARN` on its line and never holds the
act's own record back. An act cites a question row by its row id alone when it cannot name the
session whose Question record holds it, as a user's act citing the user's answer does, since the
engine cannot; the hook writes this session's id as the `log` of each such pointer of the act, one
naming neither `log` nor `home`, and resolves it then, marking it `unresolved` with the reason when
the row is not there. A closed word (`opened_by`, `close.by`) is the journal's vocabulary and is not a stamp.
For a determination the hook also computes the **AI stamp** (`lib/ai_stamp.py`): the model of the
transcript row that issued the call, found by the payload's `tool_use_id` (in the subagent's own
file when the payload names an `agent_id`), every advisor that answered in the same turn (a
`message.usage.iterations` entry of type `advisor_message`), that row's Claude Code `version` (or,
when the row is not in the file yet, the `version` of the newest earlier row that holds one), and
`plugin.json`'s version with the plugin repository's commit and dirty flag, or
`plugin_not_a_checkout`. A session snapshot (`lib/plugin_snapshot.py`) is no checkout, and `git`
run in it would name the repository around it, so the stamp takes the commit the snapshot's
`.session-snapshot.json` records, clean, and runs no `git`; a snapshot whose commit cannot be read
names none, and the hook's line says why. A plugin-topic source stamp, in the hook and in the engine,
and the dossier's `Plugin:` line follow the same rule. Any other source stamp is the writer's own, never
this hook's: the record action and the hook writers compute it from the subject's file, which every
subject write stores relative to the Workspace root (absolute outside it), placing one given in another
form (`lib/workflow_state/workspace_file.py`, mirrored by the engine's `ivy_lsp/mcp/tools/workspace_file.py`);
a correction computes it again and keeps the one it displaced as its `correction` entry's
`displaced_source_stamp`. A row not yet on disk is waited for about a second; past that the stamp is
written with `models: []` and the version `null`, and the hook's line names the gap. The engine and
the hook dump a record with the same `yaml.safe_dump(…, default_flow_style=False)`, so a stamp's diff
is the stamped lines alone.

**A gate determination's `models` are its critics'**, in return order, each followed by every advisor
that answered anywhere in that critic's own transcript; an advisor that was only offered is not named.
A critic's transcript that cannot be read, or that is longer than the 16 MiB the hook reads from its
end, is a gap on the hook's line.

**One session, one flag, across every home** (journal map ticket 06, landed by 16 on 2026-09-22).
The stamp is also what a hook writer files by: `journal_destination(protocol, session_id)` takes
the tool call's `protocol` when it names one, else the one home whose flag carries this session's
id — never the workspace's `active_group`, never the edited file's path. For that lookup to be
unambiguous a session may own at most one flag, so `record/workflow-session.py`, before stamping
the flag a `set` just wrote, ends this session's flag in every *other* home through
`clear_active_workflow(outcome="superseded", detail="superseded by set of <protocol> by the same
session …")` — a `workflow_ended` row in each of those homes, stamped with the session — and
says so on its `[ivy-session]` line, also when a flag could not be removed or its own stamp could not be written. A `set` that names no `protocol` is refused by the engine, so
the hook stamps nothing and reports that. **A `set` whose payload names no session stamps nothing
and supersedes nothing, and the hook says so** (hook-review ticket 47, 2026-09-29): the flag the
engine just rewrote stays unstamped, which reads "not mine", no flag in another home is ended, and
the line is `[ivy-noop] the hook input names no session — <workflow> in <home> left unstamped;
nothing superseded`. Until then the hook took its id from the ambient chain, so such a `set` ended
the flags of whichever peer `IVY_SESSION_ID` or the workspace session file named, writing
`workflow_ended {superseded}` in each, and stamped the new flag with that peer's id. Homes are every `protocol-testing/<protocol>/` and the
plugin home, `protocol-testing/.panther-ivy/` (`protocol="plugin"`), which `find_active_flags()`
lists last; readers (`cleanup/stale-workflow.py`, `statusline/sync.py`, the render hooks) sweep
that list, while `prompt/style.py` stays strict to the session's own flag for the reason this
section opens with.

**`statusline/sync.py` prefers the home a `set` names** (hook-review ticket 44). It runs on the
same PostToolUse `ivy_workflow_state` event as the stamping hook above, in parallel, and the
stamp is absent between the engine's write and the hook's — the second property above. So
"this session's own flag" can find nothing, and its fallbacks then mirrored the active group's
flag, a peer's. On a `set` it therefore mirrors the home `tool_input.protocol` names whenever
that flag is unstamped or stamped with this session, which holds whichever hook runs first; a
peer's stamp there means the `set` did not land in that home, and the ordinary order —
this session's own flag, the active group's, the only one — takes over.


### 4.4 Journal rotation

`rotate_journal` (`hooks/scripts/lib/workflow_state/journal.py`) archives the oldest half of journal entries when the file exceeds 200 entries; archived entries land in `.panther-ivy/journal-archive/YYYY-MM-DD.yaml`. A rotation that wrote the archive and could not write the journal leaves those rows in both files; the next one, on that day or a later one, leaves out the rows that its own archive or the newest earlier one already holds.

The orchestrator's Phase 1 read of `last_n=20` is unaffected by rotation.

A journal edited by hand can hold a row that is no mapping, or one whose payload is none. The hooks and scripts that read the journal pass over it, in one place (`schema.py::readable_rows`), with no warning, and read a null payload as an empty one. A reader that wants what the newest row of a type says passes over an empty payload, so it hides no good row before it. An append, a session stamp and a rotation keep such a row as it stands.

A reference from one row to another names the other's `event_id`, minted at write time (`hooks/scripts/lib/workflow_state/schema.py::new_event_id`), because an id is the only reference that survives rotation: `rotate_journal` truncates and renumbers `keep_entries` from 0 without rewriting any stored reference to the old numbering. Never introduce a position-based reference.

**Residue you may find beside a journal, and what each is (journal map ticket 08, 2026-09-21).**
A `<name>.<random>.tmp` next to `workflow-journal.yaml` or `active-workflow` is the `mkstemp` temp
of `schema.py::dump_yaml_atomic` from a dump whose **process was killed mid-write** — an exception
unlinks the temp, so only a kill leaves one, and it is cut wherever the last buffer flush landed
(the one measured instance ended mid-string at exactly 8,145 bytes). It holds nothing the rename
target lacks: the dump that was interrupted is re-run by the next writer, so once a temp is older
than a minute it is safe to delete by hand. `<journal>.lock` (zero bytes) is the advisory `flock`
sidecar of §4.2; it is created on first use and **never removed** — deleting it while a writer holds
it lets the next writer lock a fresh inode and silently reopens the hook-versus-server race, so a
lock file that outlives the journal it guards is a working lock, not a leak (the same holds for
`.ivy-index/.build.lock`). There is **no startup garbage collection** of this residue by ruling: one
orphaned temp in five months across three state directories, inert to every reader (none globs
`.panther-ivy/`), does not justify a second sweeper beside `cleanup/stale-pids.py`.


## 10. PROJECT.md as a derived view

`protocol-testing/<protocol>/PROJECT.md` is a per-protocol rolled-up status view, derived from two sources rather than one: `mode` and `phase` come from `.panther-ivy/active-workflow`; `last_verify`, `open_counterexamples`, and `last_iut_run` come from the journal at `.panther-ivy/workflow-journal.yaml`. It is a *derived* artifact either way: never hand-edited. PROJECT.md is the convenient snapshot the orchestrator reads at session entry to drive warm-resume.

Why the split: the journal cannot express "a workflow is outstanding" on its own. `phase_transition` is written only when a phase changes from a known previous one, so a workflow cleared mid-session leaves its last transition standing forever, and a workflow interrupted in its first phase never wrote one at all -- both would produce a permanently wrong warm-resume view if `mode`/`phase` were still derived from the journal. The active-workflow file is written on every `set` and deleted on every `clear` (§5's terminal HARD-GATE), so its presence is the correct outstanding-work signal for those two fields specifically; the remaining fields have no such gap and stay journal-derived.

Why PROJECT.md exists at all: the journal is append-only and grows linearly; the orchestrator needs a constant-time read of "current mode, current phase, last verify status, open counterexamples." Walking the full journal on every session entry would scale poorly. PROJECT.md is the rolled-up view, regenerated only when the workflow state changes.

### 10.1 Schema

The schema is owned by `hooks/scripts/lib/project_md_state.py:PROJECT_MD_KEYS` (9 keys: `protocol`, `version`, `mode`, `phase`, `journal_pointer`, `last_verify`, `rfc_sections_covered`, `open_counterexamples`, `last_iut_run`). Frontmatter shape:

```yaml
---
protocol: <name>           # bgp, quic, apt, minip, coap
version: <RFC version>     # e.g., rfc4271; 'unknown' if not yet inferred
mode: build | refine | experiment | review | triage | meta | idle
phase: <str>                # "0" to "7": the number of the last phase the specialist finished, or "3" for a builder an owed gate stopped in Phase 3; "0" when none is yet, and always when mode is idle
journal_pointer: .panther-ivy/workflow-journal.yaml#<event_id-or-null>
last_verify:
  status: PASS | FAIL | VACUOUS | INCOMPLETE | NOT_RUN  # NOT_RUN = no verification recorded
  timestamp: <iso-or-null>
  isolate: <name-or-null>   # '*' when the latest run was un-narrowed and reached no per-isolate verdict
  action: <name>            # only when the latest row was a per-action check: "on action X of isolate I" (Engine Landing 67 R10)
rfc_sections_covered: [<payload>...]  # always [] today -- no producer writes progress{kind: rfc_section_covered}
open_counterexamples: [{phase, isolate, last_observed, action?}, ...]  # action on one a per-action FAIL opened; closed by a PASS on that action or a whole-isolate PASS (R10)
last_iut_run: null | {iut, verdict, timestamp}   # verdict ∈ NO_VIOLATION_FOUND / NON_COMPLIANT / TESTER_CRASH / IUT_CRASH / INCONCLUSIVE
---
```

Warm-resume's "is this workflow finished" test is `mode != "idle"` alone (`hooks/scripts/lib/project_md_state.py`; see `skills/ivy/SKILL.md` § "Phase 1.5 — Resume hand-off" — the "PROJECT.md warm-resume" branch), and `mode` now derives from whether `.panther-ivy/active-workflow` is present (§10, §10.2): every ops-skill clears that file at its terminal HARD-GATE (§5), so the file's presence is what actually distinguishes an interrupted workflow from a finished one. **This is not a reintroduction of the machine terminality test that `TERMINAL_PHASES` used to provide** -- that phase set is still gone (deleted per the Task 6 decision of the previous plan, which found it matched only 1 of 108 observed phases), a phase is a numeral string naming the last phase finished (or 3 for a builder an owed gate stopped in Phase 3), and the journal still records only that a phase ended, never that a workflow completed. The `AskUserQuestion` prompt (Resume / Switch / Idle) remains the arbiter; what changed is only that it now fires when a workflow is genuinely outstanding (an active-workflow file exists) rather than for every non-idle session regardless of whether one was ever written. The journal-level terminal event this paragraph once named as "the principled alternative" now exists — `workflow_ended` (`journaling-writers.md` §3), written inside the clear since 2026-09-21 — but it records *how* a workflow ended, and a workflow still outstanding has no such row by definition, so the flag's presence stays the outstanding-work signal and the prompt stays the arbiter; the Idle arm now clears with `outcome="abandoned"` instead of setting `phase="0"`, which left the flag in place.

`VALID_MODES` (`hooks/scripts/lib/project_md_state.py`) is every workflow in `_KNOWN_WORKFLOWS` (`hooks/scripts/lib/workflow_state/context.py`: `build`, `refine`, `experiment`, `review`, `triage`, `meta`) plus the `idle` sentinel: `{"build", "refine", "experiment", "review", "triage", "meta", "idle"}`. `scripts/render-project-md.py`'s `derive_state()` reads `.panther-ivy/active-workflow` and therefore rolls to `mode: idle, phase: "0"` whenever that file is absent, or its `workflow` field falls outside `VALID_MODES - {"idle"}` -- that is, a value outside `_KNOWN_WORKFLOWS`. `review-ops`, `triage-ops`, and `meta-self-mod-ops` SKILL.md each set their own workflow name via `ivy_workflow_state(action="set", workflow=<their name>, ...)` during normal operation, and warm-resume (`skills/ivy/SKILL.md` Phase 1.5, gated on `mode != "idle"`) fires correctly for an interrupted session of any of them. Parity between `VALID_MODES` and `_KNOWN_WORKFLOWS` is pinned by `tests/test_warm_resume.py`.

### 10.2 Regeneration trigger

A PostToolUse hook on `mcp__.*ivy_workflow_state` (registered as `render/project-md.py`) fires for `action="set"|"clear"` and invokes `scripts/render-project-md.py` against `protocol-testing/<protocol>/` for the `protocol` the call names. `get`/`list`/other actions skip silently, as does a call naming no protocol (the engine refuses such a write, so there is nothing to render) and a call naming `plugin` (the plugin home keeps no PROJECT.md). Until journal map ticket 16 (2026-09-22) the hook fell back to the workspace's `active_group`, which rendered the wrong protocol's view whenever the two disagreed.

The render script reads:
- `.panther-ivy/active-workflow` — for `mode` and `phase`.
- `.panther-ivy/workflow-journal.yaml` — for `last_verify`, `open_counterexamples`, `last_iut_run`, and `journal_pointer`.

The render script writes:
- `<protocol-dir>/PROJECT.md` — frontmatter only (no body).

Regeneration is idempotent: re-running on identical state produces an identical file. The hook's user-facing systemMessage uses the `[ivy-project-md]` marker.

### 10.3 Cross-reference with the journal

`journal_pointer` in PROJECT.md frontmatter points at the `event_id` of the journal event that produced the current view (or `null` if the journal is empty). If PROJECT.md disagrees with its sources (orchestrator edits PROJECT.md directly, or a source changes without a regen), authority splits along the same line as §10 and §10.2: the journal is authoritative for `last_verify`, `open_counterexamples`, `last_iut_run`, and `journal_pointer`; `.panther-ivy/active-workflow` is authoritative for `mode` and `phase`. Either way, re-run `scripts/render-project-md.py` to bring PROJECT.md back in sync.

### 10.5 Failure modes

- **PROJECT.md absent or unreadable** — orchestrator's warm-resume path treats this as `mode=idle` and falls through to cold-start. Recoverable by running `scripts/render-project-md.py --protocol-dir <dir>`, which writes a PROJECT.md from derived state whenever run.
- **Schema validation failure** — `load_project_md` raises `ProjectMdSchemaError`; the orchestrator falls back to cold-start. Recoverable by re-running `render-project-md.py` (which writes a fresh validated frontmatter).
- **Concurrent regen** — unlocked, unlike the journal writes of §4.2: `scripts/render-project-md.py` takes no lock. Convergence, not serialisation, is what makes that safe — two racing workflow_state writes race the regeneration hook too, but both `.panther-ivy/active-workflow` and the journal are re-read fresh on every regen, so the eventual roll-up matches whichever state both files hold by the time the last regen call completes.
- **Stale active-workflow clear (2 h)** — `cleanup/stale-workflow.py` (SessionStart) calls `is_workflow_stale()` (`hooks/scripts/lib/workflow_state/active.py`, default `max_age_hours=2`) and, when true **and the flag is not this session's own** (ticket 18; see §4.3), clears `.panther-ivy/active-workflow` and immediately regenerates PROJECT.md. **Since journal map ticket 16 (2026-09-22) the sweep visits every home** — every protocol directory with a flag, and the plugin home, found by `find_active_flags()` — decides each flag on its own, and reports the whole sweep in one `[ivy-cleanup]` envelope whose one T2 clause names every journal an `expired` end row reached (a flag that could not be removed is reported as not expired); the plugin home gets no PROJECT.md regeneration. Until then the hook resolved one directory through the writers' resolver (the workspace's `active_group`, or a single scanned flag), so a stale flag in any other home was never even looked at.

  **The owner exception narrows this policy deliberately, for one case.** The paragraph below rules the expiry deliberate on the grounds that "the alternative is an active-workflow file that never expires and eventually looks resumable no matter how old" — and that fear is about a flag looking resumable to *someone who should not resume it*. The owner is precisely who should: typing `--resume <id>` is the clearest available signal that the work was not abandoned. So a flag never expires **to its own session**, and expires at 2 h exactly as before **to every other**, which leaves the anti-zombie property intact for the case it was aimed at. A session that genuinely wants its own old workflow gone clears it explicitly; it is not left with an unbreakable flag, because `clear_active_workflow` is still unconditional at the tool level. A workflow interrupted and left longer than 2 hours therefore renders as `mode: idle` on the next session start, and warm-resume will not offer to resume it. **The expiry is recorded as an end** (journal map tickets 01 and 12, 2026-09-21): the clear goes through `clear_active_workflow(outcome="expired", detail=…)`, which appends `workflow_ended {outcome: expired, idle_for_s}` before unlinking the flag, and writes no `session_start` — a cleared workflow was not resumed. Until then the branch appended `session_start {resumed_from: <phase>, stale_cleared: true}`, a start event carrying an end, which is how the bgp journal read "resumed holdtimer-6.5-enforce" on the very row that had just cleared it. This is a deliberate timeout policy (`is_workflow_stale`'s default), not a bug: the alternative is an active-workflow file that never expires and eventually looks resumable no matter how old. A contributor who wants a longer-lived workflow re-invokes it after the stale-clear; the clear only removes the resume signal, not any protocol-directory work (Ivy files, partial models) the workflow had already produced.


## 11. Session-activity flag

The session-activity flag is a side-channel state file that answers the question "did the user actually touch Ivy in this session?" without reading the journal or inspecting git history. It is separate from the journal and from the active-workflow YAML.

### 11.1 Location and format

The flag is the side-state slot `SESSION_ACTIVITY` (`hooks/scripts/lib/side_state/slots.py`), so it is named by slot rather than by path and no hook composes the path below for itself:

```
<Session folder>/session-activity
```

- **The Session folder** is the one the session's records are written to: `$IVY_OBSERVABILITY_DIR/sessions/<session id>/` when that is set, else `<workspace root>/.observability/sessions/<session id>/` (passed over when a link that the repository holds, or of which git gave no answer, leads it out of the workspace, `lib/brought_links.py`), else `<tempdir>/ivy-observability-<user id>/sessions/<session id>/`, or `<Claude Code config dir>/panther-ivy-plugin/observability/sessions/<session id>/` when another user holds that name in the temp folder (`lib/hook_utils/workspace.py::resolve_log_dir_with_source`, which also names the level that gave the folder). Every transient slot is a file or a directory at its top level, beside the records, so the one override redirects both. One corner is refused, for a transient alone: when the folder comes from the temp level and the temp directory resolves to the current directory, nothing is written and the store says `[ivy-side-state] <slot>: the temp directory is the working directory; a transient is not kept there` — `tempfile.gettempdir()`'s last resort is the cwd, and under a sandbox that once put session scratch inside the plugin's own working tree. A record is still written there, because the records of one session stay together. A server launcher puts its files there too, and says in one line on standard error where they are.
- **The session id is the hook payload's, alone** — read back from what `read_stdin()` stashed (`side_state_from_stdin()`), and used only when `payload_session_id` says the payload names one. The store enforces this for every slot, not only this flag: a handle built from a payload that names no session reads every slot as absent and writes nothing, transient or record. The resolution order is still the one written (journal map ticket 11, landed by 19 on 2026-09-22): the payload's id, `IVY_SESSION_ID`, `CLAUDE_SESSION_ID`, `CLAUDE_CODE_SESSION_ID`, Claude Code's own record of the parent process `<config dir>/sessions/<pid>.json` (Statusline Repair 61; what joins the `.lsp.json` LSP to its session), then the bootstrap hint `/tmp/ivy-session-<hash of the resolved workspace root>.id` as the last fallback, else unresolved — never the string `unknown` as an id — but the flag consumes only its first step. Until hook-review ticket 46 (2026-09-29) the flag fell through the whole order, so a payload naming no session marked, and was answered from, the session the environment named: a sessionless run made a peer look active, and a peer's activity made a sessionless Stop look like this session's (ticket 44's payload-session rule, applied to the flag). That order is written once, in `lib/hook_utils/session.py::resolve_session_id_with_source`'s docstring; the engine's `get_session_id` mirrors it (a process pins its id at startup and never re-resolves) and the two launchers delegate to it, all pinned by `tests/test_session_id_order_parity.py`. **The id is bare everywhere**: `workspace/detect.py` publishes it unprefixed to `CLAUDE_ENV_FILE` and to the one session file (keyed on `resolve_workspace_root()`'s string, the key every reader hashes; the second file keyed on the detected root is unlinked), and chronological listing is the symlink `sessions/by-start/<%Y-%m-%dT%H%M>-<id>` → `../<id>` the hook creates beside the session directory. Until 19 the hook published a `%Y-%m-%dT%H%M-<id>` form no payload, flag stamp or journal envelope ever equalled.
- **A payload that names no session writes and reads nothing** — no `session_id`, or one of `payload_session_id`'s absent values (`""`, `"None"`, `"null"`, `"unknown"`). `mark_session_activity` returns **False** before the store is reached, so no file is created (and no side-state warning is raised: the two writers that report the write say `activity not recorded (the hook input names no session)` on their own line), and `is_session_active()` returns **False** without reading. A hook with no check of its own reaches the store, which refuses and says `[ivy-side-state] <slot>: the hook input names no session; not touched`, once per slot per process. Until hook-review ticket 46 (2026-09-29) this bullet read "An unknown id writes nothing": the rule covered only an id nothing resolved, which reached the store and warned `[ivy-side-state] session-activity: session unknown; not touched`. Until 2026-09-16 the writers touched a literal `session-activity-unknown.flag` that no reader would ever honour — a write nobody could read, and, once `reap_own` existed, a directory two unrelated sessions would have deleted from each other.
- The file is empty. Existence is the signal; content is not read.
- **Lifetime:** created on first signal, and never removed for its own sake: no hook deletes it at the session's end, and no other session's start removes it for its age. It lasts as long as the session's Session folder, so a resumed launch finds the flag its earlier launch set. That folder has one rule, and no clock. A **Session folder** — `.observability/sessions/<id>/` (or `$IVY_OBSERVABILITY_DIR/sessions/<id>/`) — is removed by `workspace/detect.py` at SessionStart only while the folders of the root it reads exceed the **folder cap** together (the plugin option `session_folders_cap_gb`, 10 GB by default; `IVY_SESSION_FOLDERS_CAP_GB`, when set, decides before it): whole, the least recently written first, until the total is at or under the cap. A folder's size is the sum of its files over its whole tree, and its last write is the newest entry anywhere in it. Never removed, and still counted: the calling session's own (its bare id, or any `<stamp>-<id>` of it), one written in the last 24 hours, and one the `by-start/` index does not list — the hook writes that link for every session, whatever the observability switch says. Each removal appends a row to `sessions/removals.jsonl` (`ts`, `session_id`, `bytes`, `question_rows`, `removed_by`, `newest_entry`, `cap_bytes`, `total_before`), rotated at 5 MiB with five generations and written whatever that switch says; a row that cannot be written does not hold the removal back. When the root the sweep reads is not the root this session's records land under, no folder is sized or removed. The statusline's two per-session files of §12 are in the Session folder itself, so they go with it and nothing else removes them. The cache directories a session on an older plugin snapshot still writes (each group's `sessions/<id>/`, and the workspace's own `sessions/<id>/`) last as long as their session's Session folder, judged against the folders of the root stamped in their own file: one goes in the pass that removes its folder, or once its newest entry (`lib.side_state.newest_mtime`) is a day old when that root holds no folder for its session; one with no stamp goes by the day alone. The clause the sweep reports on the `[ivy-workspace]` line is specified in `output-style.md`.

### 11.2 Writers (4 sites)

| Hook | Signal | When |
|---|---|---|
| `record/skill-invocation.py` | `skill:<full-prefixed-name>` | Any `panther-ivy-plugin:*` skill invoked (knowledge skills included) |
| `posttooluse/lint/ivy.py` | `file:<path>` | Any `.ivy` file written or edited |
| `mcp/activity.py` | `mcp:<tool_name>` | Any `mcp__plugin_panther-ivy-plugin_*` tool call (broad matcher covers workspace, workflow_state, status, and all testing tools) |
| `render/workflow-aware-annotation.py` | `agent:<subagent_type>` | Specialist-agent dispatch (`ivy-{refiner,experimenter,builder,reviewer,triage,meta}-agent`); critic agents (`g-*-critic`) do **not** flip the flag |

All four call `mark_session_activity`, which is `touch(SESSION_ACTIVITY)` on the side-state handle for the payload's session, and which returns whether the flag is set after the call (a repeat mark is `True`). `record/skill-invocation.py` and `mcp/activity.py` report that return on their line — `recorded 1 activity signal (…)`, or `activity not recorded (the hook input names no session)` / `(side-state write failed)`; the other two do not claim the write. Until hook-review ticket 46 (2026-09-29) those two lines tested the store's key instead, which came through the ambient fallback, so they said `recorded` for a payload naming no session.

### 11.3 Readers

| Hook | Behavior when flag absent | Behavior when flag present |
|---|---|---|
| `record/turn-end.py` (named `session-end.py` until 2026-09-21) | Emits `[ivy-noop] no ivy activity this session — skipping summary` and returns; no journal write. A payload naming no session never reaches the flag: it emits `[ivy-noop] the hook input names no session — skipping summary` first (hook-review ticket 46, 2026-09-29; until then the sessionless answer read as "no ivy activity", and a literal `"unknown"` was matched against the flags' stamps as an id). | Three-way dispatch on `WorkflowContext.current(session_id=<the payload's>)`: (a) non-None → appends `turn_end`, then `gate_dispatched{g6}` when this turn's fresh knowledge-capture batch is non-empty and knowledge capture is on (hook-review ticket 33), rotates the journal, rewrites the Session summary (`render/summary/build.py`), and emits the T2 message with its `G6:` clause and, last, the summary's clause; (b) None → rewrites the Session summary and emits `[ivy-session] activity recorded; no orchestrator workflow — skipping journal append; <the summary's clause>`, or the same words under `[ivy-noop]` when there was nothing to report and nothing was written. |
| `render/summary/main.py` (**SessionEnd** since 2026-09-23; Stop until then) | Does **not** rely on the flag alone: nothing removes the flag at this event, but a flag kept where this run does not look, or never written, must not hide a session's work. The session also counts as active when it wrote journal rows in any home, or its durable `HOOK_EVENTS` record shows an ivy-tools call. None of the three → `[ivy-noop] no ivy activity this session`. A payload naming no session writes no summary and reads nothing: it emits `[ivy-noop] the hook input names no session — no summary written` first (hook-review ticket 47, 2026-09-29; until then the id came through the ambient chain, so a peer's journal rows counted as this session's activity and the summary was written into the peer's record slot). | Writes the Session summary a last time, through the builder the turn-end hook calls (`render/summary/build.py`): one section per workflow the session ran (its own journal rows, every home) plus the general section, in `session-summary.md` in the session's observability directory, and emits the T1 `[ivy-summary]` line; nothing to report → `[ivy-noop]`. Style-composition map, tickets 06 and 10. |

### 11.4 Relationship to the journal

The activity flag is **not** a journal event. It lives in the session's Session folder, not in `.panther-ivy/`. It is not read by the orchestrator, not included in `journal_pointer` computations, and not archived by `rotate_journal`. It is purely a Stop-hook gate to prevent false-positive output in non-Ivy sessions.

Debuggers looking for "why did no summary appear at Stop?" should check: (a) the session's Session folder for the expected `session-activity` file, and (b) that the payload named a session at all — a Stop that did not says `[ivy-noop] the hook input names no session — skipping summary`, and a skill or MCP call that did not says `activity not recorded (the hook input names no session)`, rather than leaving a flag nobody reads. (Until hook-review ticket 46 the tell was the store's `[ivy-side-state] session-activity: session unknown; not touched` warning, and only for an id nothing resolved.)

### 11.5 Optional diagnostic log

When `IVY_SESSION_ACTIVITY_LOG=1` is set, `mark_session_activity()` appends each signal as a JSON row to the append-log `ACTIVITY_SIGNALS`, recording `{"ts": "<iso>", "signal": "<signal>"}`. The slot is a record: `signals.log` in the session's Session folder, beside the other record logs, rotated at 5 MiB with five generations. This file is not read by any gate logic; it exists only for debugging signal provenance, so `tests/test_hook_utils.py::TestSessionActivityHelpers::test_signals_log_only_when_env_set` is the only thing holding its shape.

The flag is one of twenty-four side-state slots; the family, its roots, kinds and launch reset are specified by `hooks/scripts/lib/side_state/_store.py`'s docstrings, `CONTEXT.md` defines the words, and `docs/adr/0002-hooks-never-import-the-engine.md` records the decision that shaped it — the last two at the **repository** root, two levels above this plugin bundle (`plugins/panther-ivy-plugin/`).


## 12. Per-session statusline state: the current-test file and the session file

The session's **current-test file** is the second side-channel state file the plugin maintains. It holds the session's **Current test file** for each group it has worked in — the ``test_file`` segment alone (§12.1; the badge is derived from the session id at render time and stored nowhere) — so two Claude Code windows in the same workspace+protocol see their own test file rather than overwriting each other's segment, and a group switch shows the new group's test.

**The session file** (Statusline Repair ticket 19, from ticket 10 Q1, Q5 and Q9) is the third. It holds this session's **Session sections**, `mcp`, `lsp` and `model` — its own MCP server, its LSP, and that MCP server's semantic model (Statusline Repair ticket 52, from 51's R1) — in `statusline-session.json` at the top level of the session's Session folder, not under a group partition, so a group switch does not move it. Until 19 those two were workspace-wide sections in the `default` partition, on the premise of one server per workspace; ticket 10 measured seven per-session servers live, so every bar showed whichever session had called a tool last. Which file a section is in is its entry's to say in the catalogue (`lib/statusline_cache/catalogue.py`, `SECTIONS`), with whether a write stamps it, whether it may be provisional, and what a new launch does to it: a hook builds a `Statusline(session_id, group)`, names a section to `write`, `clear` or `read`, and cannot file one elsewhere. SessionStart writes `mcp` twice: `workspace/detect.py` a value marked `provisional: true` (`starting`, when this session's server is on its way), and `mcp/indexing-wait.py` the final verdict, unmarked; the locked write never lets a provisional value replace one without the marker, whichever hook writes first. Its writers are `mcp/health.py` (`mcp`, every ivy-tools call: `up` with `latency_ms` when this workspace's port answers, `down`, or `unknown` when neither tier decides, except that a recorded `down` is kept there, by a `skip_if` under the lock, because no evidence either way is no evidence of life; the renderer shows a cached `down` with no PID file of this session's as `down ⚠`), since Statusline Repair ticket 62 `mcp/activity.py` (`mcp`, on the PostToolUse of an ivy-tools call: the heal, through `lib/mcp_heal.py` — `up` over a cached `down` or `unknown` without the provisional marker, only when a live PID file of this session's was modified after that record's `last_checked_at`, with a `skip_if` under the lock so a concurrent `mcp/health.py` write wins; nothing otherwise), `mcp/indexing-ready.py` (`lsp`, read from this session's LSP log: `ready`, `indexing` with `indexing: {phase, done, total}` from its last `[INDEX-PROGRESS] <phase> k/N` (`scan`, then `merge`), `starting`, `down`, `not started` with no log of this session's (Statusline Repair 61) or `unknown` — Statusline Repair ticket 21; every path records it since 61, the two advisories included; and since ticket 52 `model` beside it in the same write, read from this session's MCP log by token through `server_evidence.model_section`: `ready`, `building` (with `late: true` past an `[INDEX-MODEL-DEADLINE]` no outcome followed), `failed`, `off` (`[INDEX-MODEL-SKIPPED]`: the model stage was not requested, read from the pre-warm thread's start; or a pre-warm that finished with no model token), `starting`, and nothing when the log was not read — the hook reads the MCP log before Signal 1 for it, 52's plan-time ruling P5), `mcp/indexing-wait.py` (all three, `model` whenever it read the MCP log; its `lsp` carries the same counts when the deadline comes mid-scan, and `not started` with no LSP log of this session's), `workspace/detect.py` (the provisional `mcp`), and since Statusline Repair ticket 53 `statusline/sync.py` (`model` and `lsp` at every prompt and every turn end, on UserPromptSubmit and Stop, written only when the value changed -- `skip_if` under the lock, `last_checked_at` aside -- and nothing when its log was not read (for `lsp`, a reading of `unknown`) or the payload names no session; its sections are listed in `_TURN_BOUNDARY_READERS`; and `mcp` on the same two events: the heal through `lib/mcp_heal.py`, under the rule `mcp/activity.py` applies, in a step after those readers because the rule writes for itself under its own check, so a session that makes no ivy-tools call does not keep a `down` or `unknown` beside a live server). **A new launch starts with none** (Statusline Repair ticket 48, 36's R4): a `--resume` begins a new **Launch** of the same session, and `mcp/indexing-wait.py` applies each section's launch rule at its first look (`Statusline.start_launch`), which removes every server section without the provisional marker, so the previous launch's values never reach the bar; and a previous launch's LSP log — one born before this Claude Code process started, by the `procStart` of its record — is no log of this one, so `lsp` reads `not started`, not that log's `down` (48's plan-time rulings P2 and P3). **Which LSP log is this session's.** The Language Server is joined to its session by the Claude Code process: a `/clear` starts a new session in the same process, and the Language Server it started keeps logging into the earlier session's folder. Its `.lsp.json` launcher leaves `<runtime dir>/ivy-lsp-<workspace hash>-<Claude Code pid>.pointer` (`IVY_LSP_RUNTIME_DIR`, `/tmp` by default), holding the `procStart` of Claude Code's record of its parent and the log's path, only when that record named the session; every reader of `lsp` looks up its own parent's pointer and trusts it while that parent's record carries the same start (`server_evidence.lsp_log_path`). The next launch in the process overwrites it, `cleanup/stale-pids.py` removes it at SessionStart once the process is gone, and no SessionEnd hook removes it. With no trusted pointer, only a log in this session's folder that the launcher wrote under an id it did not borrow counts. A Language Server Serena started has no launcher line in its head and is no `lsp` evidence, so with Serena on and no Language Server of Claude Code's own `lsp` reads `not started`. No marker sets apart a server that started before the `/clear`. The renderer reads it by the stdin `session_id`; no session id, no file, and all three segments render `?`. A corrupt or other-version session file puts `[ivy: cache error]` where `lsp · mcp · model` would be (10 Q11). The group name `sessions` is reserved: both the library and the renderer file such a selection as `default`.

**`claim` is the fourth Session section**: the tickets this session holds in a `.scratch/` tracker, `{"tickets": [{"source", "where", "id"}]}`, absent when it holds none. It is not a reading of a server, so three things the paragraph above says of the session file do not hold for it. Its catalogue entry files it beside the three server sections and gives it none of their rules. It carries no `last_checked_at` and no provisional marker. And a new launch leaves it: its launch rule is `KEEP`, because a resumed session still holds its tickets, and the session-start read of the claim runs in parallel with that clear, so only a rule that leaves `claim` alone gives the same file in both orders. Its writers all go through `lib/ticket_claim.py`: `statusline/claim.py` at SessionStart and on the PostToolUse of a `Write` or `Edit` of a ticket of this session's tracker, and `statusline/sync.py` at every prompt and turn end, in a step between its readers and the heal (both source `wayfinder`); and `record/journal-stamp.py` after a record act's claim, release or close (source `record`, `where` the home and `id` the ticket, so the segment reads `tk:<home>/<id>`), from the ticket id the action returned, never from a scan. When that act ended another session's claim, the user's release or close of a ticket a session holds, the hook also removes the ticket from that session's file, named by the ended claim's `session_id`. Each writes only when the value changed, replaces the entries of its own source alone, and removes the section (`Statusline.clear`) when no entry is left. The reader runs behind the plugin option `enable_ticket_claim`, off by default: off, nothing is scanned, and entries left from when it was on are removed at the next refresh. The option never gates the `record` entries: a record claim carries a refusal rule, so it is always shown. A scan that cannot finish (no tracker root, a header that cannot be opened, a scan past 2 s) records nothing and leaves the value. The renderer's `tk` segment (`scripts/statusline/segments/claim.sh`) shows the first entry, and counts the others, in the `jq` pass `statusline_cache_load` already makes over the session file. On a typed `/ivy status` the same scan also counts the hand-run maps for the orchestrator's status view, handed to the model by `statusline/sync.py` and written to no file (`output-style.md`, the `[ivy-maps]` row).

**`selection` is the fifth Session section**: the workspace this session has selected, `{"group": "<group, or empty for none>", "set_by": "explicit" | "auto" | "cleared" | "starting_workspace"}`, as `lib.hook_utils.session_selection` reads it — the session's own `workspace.json` at the top of its Session folder, which its MCP server writes, else the starting workspace. `workspace/detect.py` seeds it at SessionStart and `workspace/change-notify.py` rewrites it after every `ivy_workspace` call, only when it changed (`skip_if` under the lock). Like `claim` it is no reading of a server: it carries no `last_checked_at`, and a new launch leaves it. The renderer takes its partition key from `selection.group` (`scripts/statusline/workspace.sh::resolve_active_group`, the pass the root file's read used to cost); with no session file, or one that is unreadable or of another version, there is no selection and the `default` partition is read.

**`specialist` is the sixth Session section**: the specialist the status bar names and the agents running, `{"agent": "<short name>", "running": [{"id": "<agent id>", "agent": "<short name>"}]}`, written by `record/agent-dispatch.py` alone through the transforms of `lib/statusline_cache/specialist.py`, each applied under the file's lock. A specialist's dispatch sets `agent`, inside a workflow or not and after any refusal, so a dispatch the hook denies names nothing; its SubagentStart adds `{id, agent}` to `running` once; the SubagentStop carrying that id removes it, whatever type the stop carries, and a stop whose id is not running writes nothing. `agent` changes only at the next dispatch. Like `claim` it is no reading of a server and carries no `last_checked_at`; a new launch keeps `agent` and empties `running` (its launch rule is a trim, which names the part `running specialists`), since no agent of the launch that ended runs in this one. The renderer's `sp` segment (`scripts/statusline/segments/specialist.sh`) shows `agent` without its `ivy-` and `-agent`, `▸` while an entry of `running` names it, and ` +N` for the other entries, in the `jq` pass `statusline_cache_load` already makes over the session file; a `specialist` of any other shape hides the token and leaves the file readable.

Like the session-activity flag (§11) neither file is a journal event. Both live in the session's Session folder rather than in `.panther-ivy/`. The orchestrator does not read them, `rotate_journal` does not touch them, and `journal_pointer` computations ignore them. They exist only so the bash renderer can compose per-session segments alongside the workspace-shared ones.

### 12.1 Location and format

```
<Session folder>/statusline-session.json        # the Session sections
<Session folder>/statusline-current-test.json   # the Current test file per group
```

- The **Session folder** is the one the session's records are in (§11.1): `$IVY_OBSERVABILITY_DIR/sessions/<session_id>/` when that is set, else `<root>/.observability/sessions/<session_id>/`, the folder `lib/hook_utils/workspace.py::resolve_log_dir_with_source` gives. The handle files both under the launcher's root (`launcher_workspace_root()`), which is the protocol directory from a start four or more levels below one, or inside a `panther_ivy` checkout outside PANTHER, and the directory holding `protocol-testing/` everywhere else. The temp folder is used only when a link that the repository holds leads that folder out of the workspace. A root with no **Workspace root** (no `protocol-testing/` within ten levels) writes neither file and says so, `reason="no workspace root"`.
- The bash renderer cannot afford a Python call per render, so `scripts/statusline/workspace.sh::statusline_session_folder` carries the same order, the launcher's root rule included; `tests/test_statusline_session_folder_parity.py` pins it against the resolver. The group cache stays keyed on the Workspace root (`detect_statusline_workspace`).
- `session_id` is the stable Claude Code session UUID from the hook's stdin payload (always present per the harness; see https://code.claude.com/docs/en/hooks "Common input fields"), held to the `[A-Za-z0-9_-]+` safety regex.
- The current-test file's schema: `{"version": 1, "groups": {"<group>": {"test_file": {...}}}}`. The groups sit under one `groups` key so no group name can meet a top-level key. `<group>` is the group the session has selected, which the hook reads with `session_selection` and hands to the handle, or the literal `default` when none is selected or the value fails the safety regex (or is `sessions`). A write replaces its group's section whole and leaves the other groups. The one section written is `test_file`: `{basename, path, source}`, the **Current test file**, whose `path` the renderer tests to mark a file that no longer exists. `version` is the file's own (`current_test.CURRENT_TEST_VERSION`), checked by the readers of both sides; a mismatch reads as no file.
- Neither file carries the `root` stamp the cache files carry: the folder already lies under one root.

### 12.2 Writers

| Hook | Section | When |
|---|---|---|
| `render/workflow-aware-annotation.py` | `test_file` | Any `Write`/`Edit` of a `.ivy` file when the payload names a session (`payload_session_id`). When it names none — `session_id` absent (offline / smoke-test invocations) or one of the absent values such as `"unknown"` — nothing is written, and the hook's line says `not recorded (the hook input names no session)`: the section has no other home. |

A new piece of statusline state is a new entry in the catalogue, never a new writer: its `home` says whether it is the session's own (`SESSION_FILE`, or `CURRENT_TEST_FILE` for one value per group) or shared by the sessions of a group (`PARTITION`). The renderer keeps its own copy of the filing, so the entry needs its reading in `scripts/statusline/cache.sh` too; `tests/test_statusline_session_folder_parity.py` holds the two together.

### 12.3 Readers

The bash renderer (`scripts/statusline/main.sh` plus `scripts/statusline/cache.sh::statusline_current_test_load`) reads the session's entry for its group once per render and populates `STC_SESSION_*` variables for the segment scripts. The test-file segment shows that value alone, so a session with no entry for its group (no session_id, a fresh session, a group it has not edited in, no Session folder found) shows no such segment; a `test_file` that an earlier version left in a group's partition is not read. The session file has no fallback either: `statusline_cache_load` reads `mcp`, `lsp` and `model` from it alone, never from the `default` partition, so a missing session file renders all three segments `?`.

### 12.4 Migration from pre-partitioning installs

Retired 2026-09-22 (hook-review ticket 39, R4 of ticket 19): `migrate_legacy_cache` and its call in `statusline/sync.py` are gone — ticket 19 found no legacy `<wsHash>/statusline.json` in any of 24 cache directories, while the migration ran on every SessionStart. A legacy file still on disk is left where it is.

### 12.5 Failure modes

- **Current-test file unreadable** — the renderer's `statusline_current_test_load` leaves its values empty and the segment is hidden, with no `[ivy: cache error]` token. Same graceful-degradation pattern as the shared `statusline_cache_load`.
- **Unsafe `session_id`** — the handle's verbs validate against `[A-Za-z0-9_-]+`; a malformed payload writes nothing rather than escaping the Session folder's directory. A read gives `None`; the `WriteOutcome` of a write or a clear says `reason="unsafe session id"`, and the calling hook's line says the section was not recorded (Statusline Repair ticket 12, 2026-09-30; until then the writer no-oped silently).
- **A file unreadable at write time** — the writer rebuilds it from a fresh skeleton, like the shared cache, and its outcome reports `rebuilt` with what was lost (sections for the session file, groups for the current-test file), which the calling hook's line carries (`; replaced unreadable cache at <path>, N section(s) lost`; statusline map ticket 06 Q7, landed by 12).
- **Concurrent writers in the same session** — fcntl-locked on a sibling `<file>.lock`, one per file, so the current-test file's writer never waits on the session file's.
- **Lifetime** — no hook removes either file: both last as long as the session's Session folder, which the folder cap removes whole (§11.1), so a resumed launch finds what its earlier launch wrote. A new launch clears the session file's server sections in place (`Statusline.start_launch`, at the startup wait's first look), and leaves `claim` and the current-test file. The SessionEnd hook removes nothing here.
- **The old cache layout** — a session on an older plugin snapshot still writes `cache/<wsHash>/<group>/sessions/<id>/overlay.json` and `cache/<wsHash>/sessions/<id>/session.json`. `workspace/detect.py`'s SessionStart sweep drains them as it always did: it removes a foreign one with its session's Session folder, or once it is a day old when the root stamped in its file holds no folder for its session (§11.1), never the calling session's own, and removes a whole `cache/<wsHash>/` directory only when every stamped root of its files is gone and hashes to the directory's name. A directory with no stamped file, a stamp naming another directory, or an unreadable file is kept and counted. There is deliberately one reaper and no sweeper beside it in `cleanup/`.

