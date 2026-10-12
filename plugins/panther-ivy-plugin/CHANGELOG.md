# Changelog

All notable changes to the `panther-ivy-plugin` Claude Code plugin are recorded here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

## [Unreleased]

### Added
- **A record act is stamped with the session that made it, and its claim shows on the status bar**
  (2026-10-11). The engine writes a record act's session fields `null` and now returns the act's
  timestamp, `at`. `record/journal-stamp.py` fills exactly the `null` fields carrying it (a claim's
  session, the author of a note, a history entry or a citation, a determination's session) under
  the home's record lock, then stamps the act's journal rows as before; a peer's unstamped entry is
  never given this session's id. For a determination it also writes the AI stamp: the model that
  issued the call and every advisor model of the same turn, read from the transcript by the call's
  id, the Claude Code version and the plugin's version and commit. After a claim, a release or a
  close it writes the session's held record tickets to the status bar's `claim`, shown as
  `tk:<home>/<id>` whatever `enable_ticket_claim` says, and clears the ticket from the bar of a
  session whose claim the user ended. The hook's budget on `ivy_workflow_state` is 10 s. New:
  `lib/record_stamp.py`, `lib/ai_stamp.py`; `lib/ticket_claim.py` gains the `record` source.
  Glossary: **Claim** in `CONTEXT.md`.
- **The clear names the ticket claims the session still holds** (2026-10-11). A new PostToolUse
  hook, `record/clear-held-claims.py`, runs on every `ivy_workflow_state(action="clear")`, reads
  every home's tickets, and lists each one whose claim names this session and that has no close,
  with the record-action calls that release it (with a note) or close it, so the model can settle
  each before its turn ends. The clear is never refused for it, and the hook writes nothing. A claim
  whose holder the stamp has not filled is counted on the `[ivy-claims]` line, never named. Glossary:
  **Release** in `CONTEXT.md`.
- **A session cannot act on a ticket another session has claimed** (2026-10-11). A new PreToolUse
  hook on `ivy_workflow_state`, `record/caller-check.py`, denies a `record` call's `release`,
  `close`, `note` or `amend_ticket` when the ticket's claim names a session other than the
  caller's; the denial says that only the user releases another session's claim. The engine cannot
  make this check, because it never learns which session calls it. An act made for the user, an
  unclaimed ticket, the holder's own act and any input the hook cannot read pass. So does a claim
  whose holder is still null: the record action writes it null, and the check bites once the
  stamping hook writes the holder into the ticket. Glossary: **Claim** in `CONTEXT.md`.
- **The engine writes tickets and efforts, through `ivy_workflow_state(action="record")`**
  (2026-10-11). The tool catalog documents the action, its eleven acts, what each refuses and its
  return, including `journal_event_ids` for the four `ticket_*` rows the stamping hook reads, and
  the event-type table names the action as those rows' writer. Nothing in the plugin calls it yet:
  no agent, allow-list or hook matcher changes, because the action rides the tool every specialist
  already holds. Glossary: **Effort**, **Claim**, **Release**, **Close** and **Standing** in
  `CONTEXT.md` now state the refusals the engine enforces.
- **A plugin option turns on RFC offline mode** (2026-10-10).
  `enable_rfc_offline` is a boolean, off by default. When it or `IVY_LSP_RFC_OFFLINE` says on,
  the launchers export `IVY_LSP_RFC_OFFLINE=1` to the language server, the MCP tool server and
  Serena's engine child alike, over an inherited `0`; off, they export nothing, so an
  inherited variable, `.ivy-lsp.yaml` and then the engine's default decide. In the mode no RFC
  is fetched from the network: a cached RFC is served at any age, and an uncached one, or a
  search, is refused with `environment_missing`. A change applies at each server's next start.
  The ivy-toolkit and verification-failures references describe the mode as it now behaves, and
  the tool catalog's `ivy_rfc` entry names the metadata result's `record_fetched_at`. Glossary:
  **RFC offline mode** in `CONTEXT.md`; decision record: ADR 0005.
- **A plugin option stretches every ivy-tools call's budget** (2026-10-10).
  `tool_timeout_scale` is a number from 1 to 10, 1 by default, fractions allowed. The launchers
  hand a value above 1 to the engine as `IVY_LSP_TOOL_TIMEOUT_SCALE`, for the language server,
  the MCP tool server and Serena's engine child alike; a variable already set keeps its value,
  and at 1 nothing is handed, so `.ivy-lsp.yaml` and then the engine's default decide. A value
  that is not a number from 1 to 10 is named in the launcher's log and handed to no server. The
  option has no environment twin, and a change applies at each server's next start. The
  ivy-toolkit references now point to the option instead of a shell variable, which never
  reaches a running server, and give `ivy_verify`'s budget as 900 s and `ivy_iut_test`'s as
  360 s. Glossary: **Tool budget** in `CONTEXT.md`; decision record: ADR 0009, section "Number
  options".
- **A plugin option sets how much parallel work the servers do** (2026-10-10).
  `performance_profile` is a closed choice, `low`, `balanced` or `high`, and `balanced` is the
  default. The launchers expand `low` and `high` into the engine's per-count variables, in the
  order `IVY_LSP_FAST_INDEX_WORKERS` / `IVY_LSP_PARSE_WORKERS` / `IVY_LSP_BULK_WORKERS` /
  `IVY_LSP_COMPILE_WORKERS` / `IVY_LSP_MAX_CONCURRENT_TOOLS`: `low` is 2 / 2 / 2 / 1 / 2 and
  `high` is 8 / 8 / 6 / 2 / 6, the same for the language server, the MCP tool server and
  Serena's engine child. A count already set in its own variable keeps its value. `balanced`
  sets none of them, so `.ivy-lsp.yaml` and then the engine's defaults decide. The option has no
  environment twin, and a change applies from the next session start. Glossary: **Performance
  profile** in `CONTEXT.md`; decision record: ADR 0009.
- **A returning specialist's line names the skills its agent file preloads** (2026-10-10). A
  preloaded skill reaches the specialist inside its own transcript, with no `Skill` call and no
  hook event naming it, so nothing told the user which skills a specialist ran with. When a
  specialist returns, `render/workflow-aware-annotation.py` now puts a second line under its
  `[ivy-state]` agent line, `[ivy-state] <agent>'s agent file preloads: <skill>, …`, read from the
  `skills:` list of `agents/<agent>.md` each time; an agent file it cannot read is a `WARN:` on the
  message and names nothing. The wire case `agent-preload-line` dispatches one specialist headless
  and checks the line.
- **A test holds the parsed-tools matcher to the one list** (2026-10-09). The PostToolUse matcher
  `render/tool-result.py` and `record/workflow-error.py` run on is a string in `hooks.json` that
  names the six tools in `PARSED_TOOLS`, and nothing compared the two: a tool added to one alone
  would run those hooks for nothing, or never be parsed. `tests/test_parity_guard.py` now fails
  when either hook's matcher and the list differ, or the list names a tool the server does not
  declare, and the matcher's anchoring test reads the list instead of typing the six out.
- **A test keeps Stop off the plugin's emit allowlist** (2026-10-09). Context a hook sends on Stop
  re-opens the main model's turn, which ends in another Stop and runs every Stop hook again; a hook
  that does not honour `stop_hook_active` loops. The allowlist left Stop out only by a comment, and
  the delivery-table test still passed with Stop added. `tests/test_injection_ledger.py` now fails
  in that case and says why.
- **The plugin option `startup_wait_seconds` sets how long a session start waits for the Ivy MCP
  server** (2026-10-09). A number from 0 to 10, 10 by default; it can only shorten the wait, and 0
  switches it off: nothing sleeps, and the startup hook takes one look at the evidence already there.
  `IVY_LSP_INDEX_TIMEOUT` still decides first and may lengthen the wait up to 25 s. A value not used
  as written (above its bound, negative or not a number) is a `WARN:` on the session-start line and
  one sentence to the model, at every start while it holds.
- **A gate that did not vote SOUND holds its protocol until the user answers, and only a
  specialist turn drains a gate** (2026-10-08). The orchestrator runs its owed-gate step only on a
  turn that will dispatch the refiner, builder, reviewer or experimenter, for that protocol; any
  other request is answered the same turn and leaves the gate as it was. When a deferred gate
  (G0b, G1 to G5) votes anything but SOUND, the loop reads the dissent, says what it means for the
  model and asks accept or fix, with no second round of critics; the answer is journalled as a
  `gate_verdict` with `vote: user` and releases the hold, which has no time limit
  (`lib/workflow_state/owed_gates.py::held_gates`). The `[ivy-gate]` line and the gate
  directives say so. `record/agent-dispatch.py` refuses those four specialists while the
  workflow's home still owes or holds one of the session's gates, and writes no start row for the
  refused call. `/ivy status` lists owed and held gates. The wire probe gains an `any_of` turn
  entry for a turn with two right endings, and the case `gate-hold-refuses-dispatch`.
- **The workspace card says when the session ran under another workspace root** (2026-10-08).
  A session keeps one Session folder per workspace root, and a launch reads nothing kept under
  another. At session start the hook reads back the `IVY_WORKSPACE_ROOT` lines earlier launches
  left in the env file; when one names another root, the card lists it and says this launch reads
  none of the session's records or state kept under it, and for a root in a worktree names
  `claude --worktree <name> --resume <id>` from the main checkout. The user's line carries a short
  clause. Nothing is said for a launch with no workspace root, or for an earlier directory with no
  workspace marker of its own; an env file that cannot be read is a `WARN:` on the user's line.
- **An outcome end row counts the warnings its run pushed** (2026-10-08). The end row in
  `hook-outcomes.jsonl` gains `warnings`, the number of warnings the run pushed, after `ms` and
  only when there was at least one. It counts what was pushed, not only what a line carried: an
  `exit` or `silent` run never puts its queued warnings on a line, and a crash row is written
  before the crash guard's own line. The `outcome` values are unchanged, so a no-op whose line
  carried a `WARN:` (a refused journal append, say) now reads apart from a clean one.
- **The hook-outcomes report counts the runs that warned** (2026-10-09).
  `/panther-ivy-plugin:hook-outcomes` reads the end row's `warnings`: the header appends
  `N warned` when it is not zero, and the per-hook table gains a `warned` column before
  `outcomes`, 0 shown. A run counts once however many warnings it pushed, and `--agent` narrows
  the count like the others. The record keeps how many warnings a run pushed, never which, and
  a record written before runs counted them shows none.
- **The two record commands count each agent's rows and filter by agent** (2026-10-08).
  `/panther-ivy-plugin:hook-outcomes` and `/panther-ivy-plugin:injections` print an `agents:`
  line under their header, counting the whole record's hook runs or injections per group: `main
  thread` first (a row whose input named no agent, the session's own events included), `no agent
  named (Notification)`, each subagent type with its number of agents, `no type given` (with
  ` (stop only)` for an agent seen only at its stop), and `not recorded (written before rows named
  their agent)` last. `--agent <value>` narrows the report to the rows of one agent: its id, its
  type, or a group's label. The outcome report judges every run on the whole record before the
  filter applies, so a run reads the same with or without it. `lib/hook_utils/agent_groups.py`
  owns the groups and their words for both readers.
- **Each server runs an engine snapshot** (2026-10-08). With a local engine tree, the Language
  Server, the MCP server and Serena's Language Server child each run an export of the engine
  tree's current commit, taken when that server starts, and so does every process the server
  spawns. `scripts/session-snapshot.py --kind engine` exports the `ivy_lsp` package once per commit
  to `<PANTHER root>/.engine-snapshots/<sha>/`, and the launchers put it first on `PYTHONPATH`. An
  uncommitted engine edit no longer reaches a server, and a commit reaches only a server started
  after it. The server is handed `IVY_ENGINE_MODE` (`pinned`, `live-optin`, `live-fallback`),
  `IVY_ENGINE_COMMIT`, `IVY_ENGINE_UNCOMMITTED` and, after a failed export,
  `IVY_ENGINE_SNAPSHOT_ERROR`; its log names the commit. `IVY_ENGINE_LIVE=1` runs the working tree
  on purpose, and a failed export runs it with a line saying why. A snapshot is kept while any
  server started from it runs (`.servers/<pid>.json`, the pid and its process start), and pruned 14
  days after its last start otherwise. With no local engine tree nothing changes. ADR 0008.
- **Every row of the three hook records names its agent** (2026-10-08). The event log
  (`hook-events.jsonl`), the outcome record (`hook-outcomes.jsonl`) and the injection ledger
  (`injections.jsonl`) write `agent_id` and `agent_type` on every row, copied as the hook's input
  carries them and never resolved: inside a subagent they name it, and a row whose input names no
  agent (the main thread, or a `Notification`) holds two empty strings. On `SubagentStart` and
  `SubagentStop` they name the agent the event is about. A row with no `agent_id` key was written
  before this change, or by a session running an older plugin snapshot; rows already on disk are
  not rewritten. A ledger row on a tool event also keeps the call's `tool_use_id`, so an injection
  joins to its tool call and, through the event log, to its agent. An `overdue` row names the
  agent of the run it judges. The glossary's Event log, Outcome record and Ledger entries say so.
- **The Session summary counts every agent the session dispatched** (2026-10-07). The
  session-wide section, `## Files and tools`, gains `- Agents dispatched: <total> (<type>=<n>, …)`
  before its tool-calls line. One `Agent` call is one dispatch, counted when the call is made:
  inside a workflow or not, a plugin agent or any other, so a specialist dispatched outside a
  workflow, a critic and a non-plugin agent are now in the account. A call the runtime then
  refused is counted too. Types are listed most frequent first, a plugin agent under its short
  name; a label a call passed is never shown. A recorded call with no type says why: `type not
  recorded` when an older record kept the call's key names and no value, `no type given` when the
  call sent none. The count is read from the session's own event log, every rotated generation
  included, and never from another session's. A workflow's section still names the specialists
  dispatched in it, from the journal. Glossary: the **Session summary** entry in `CONTEXT.md` now
  says the session-wide section is in every summary and is the whole account when no workflow ran.
  The triage section names its specialists too: `styles/summaries/triage.md` gains the
  `Specialists dispatched` line the five other workflow templates have, and a test holds every
  workflow template to it. A wire-probe case, `summary-agents-line`, reads the agents line from
  a headless session's own summary file.
- **The loop closes a turn with where the work stands and what comes next** (2026-10-07).
  A turn that ends with a workflow active, or in which one ended, closes on a block: a state row,
  `[ivy] <protocol>* · <workflow>/<specialist> · phase <n>`, and a `Next:` sentence taken from a
  table keyed on workflow and phase, with a `Was` row between them only when the workflow, the
  specialist or the phase differs from the state the turn started from. The first turn of a
  conversation with nothing active shows the cold form, `[ivy] <protocol>* · idle`, and says how
  to begin. `/ivy status` reports the state row, open work, the last gate verdict, the last
  verify result and the last three phase transitions by `ts`. When a specialist returns, the loop
  reads the `next_dispatch_hint` of its reply: it dispatches the next specialist in the same turn
  where the request is not done without it, and otherwise writes one proposal line after the
  terminal-state line, `→ /ivy <intent> <protocol>`, and holds; a typed form always wins over a
  proposal. Before a dispatch expected to run more than about 10 seconds the loop announces it on
  `[ivy-loop]`, a prefix of its own beside `[ivy]`, `[ivy-scope]` and `[ivy-resume]`. The four
  lines it wrote under `[ivy-noop]` and `[ivy-gate]` moved there, so a missing hook line again
  means that a hook did not run. Switching workflow is a `set` alone, and the engine records the
  replaced workflow as superseded. The three arms of the resume question carry their typed forms
  (`/ivy resume`, `/ivy <intent> <protocol>`, `/ivy stop`). The loop's Knowledge Gate appends one
  `decision` row and asks no critic before the turn ends.
- **A plugin option names the starting workspace, and its value reaches every server and hook**
  (2026-10-07). `starting_workspace` is a string, empty by default, that names a group of the
  workspace root's `.ivyworkspace` file: the workspace a session starts with when it has chosen
  none of its own. `IVY_STARTING_WORKSPACE`, when it is set and not blank, decides before the
  stored option, for one launch. Each of the three server blocks (`ivy-tools` and `serena` in
  `.mcp.json`, `ivy` in `.lsp.json`) hands its server the stored value as
  `CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE`, empty while nothing is stored, and a hook receives
  the same name once a value is stored. The hooks' option helper and the launchers' shared script
  each gain one reader, `plugin_string`, which returns the value and the name that supplied it;
  one table of cases holds the two equal, under the C locale and under a UTF-8 one. Each launcher
  logs one line per launch: `Starting workspace: <name> (source: IVY_STARTING_WORKSPACE)`,
  `Starting workspace: <name> (source: the plugin option starting_workspace)`, or `Starting
  workspace: none set`. **No server and no hook acts on the value yet**: a session still starts
  with the workspace last selected under its workspace root, and the readers that make it start
  from the starting workspace land separately. Glossary: **Starting workspace** in `CONTEXT.md`.
  Decision record: `docs/adr/0007-each-session-keeps-its-own-active-workspace.md`.
- **A wire-probe case can assert what a session said, called and was answered** (2026-10-07).
  The probe harness scored hook delivery only. A case may now declare `expect.scored_by:
  "checks"`: its probe verdict is its checks, it reads no delivery and it needs no token.
  `expect.turns` asserts, for one sent message's turn, text the session's own reply must or must
  not hold (a regex or a literal, optionally only what came before the turn's first tool call,
  with named tools ignored) and the tool calls it made, by name and input. A turn is found by the
  user row the case sent, never by counting results, so a peer session's message that takes a
  turn of its own shifts nothing, and a message with no row fails its items. `expect.tool_results`
  counts a named tool's answers that hold every given string, in the parent's transcript or a
  subagent's. `setup.manifest_keys` reads a requirements manifest before anything is launched: a
  missing requirement is a probe FAIL with a run directory and no launch. Two causes now make any
  run VOID before another verdict is read: a `rate_limit_event` whose status is neither `allowed`
  nor `allowed_warning`, and, for a case that names them under `expect.ready`, an MCP server that
  is not connected or a start line that was not printed. `run.json` keeps the messages a run
  sent, and the score names each message the session received that the case did not send,
  without judging it. Every existing case field keeps its meaning. The fields are documented in
  `scripts/probe/README.md`.
- **The orchestrator takes typed forms, and shows a prose turn its typed twin** (2026-10-07).
  `/ivy <intent> [protocol]` starts or switches work, with the intents `build`, `refine`,
  `review`, `experiment` and `triage`; `/ivy status`, `/ivy stop` and `/ivy resume` act on the
  workflow already there, and the skill's `argument-hint` offers all eight. On a prose turn that
  routes to a specialist, the loop's first line is the form it derived, `→ /ivy <intent>
  <protocol>   (say "no" to change it)`, written before any tool call other than the load of the
  skill, so a wrong reading costs one word and not a turn. Two intents that both fit are offered
  as two typed forms; a request with no typed form (a knowledge question, workspace control,
  non-Ivy work, a request to edit the plugin) gets no twin. Naming a protocol that is a workspace
  group other than the active one sets the workspace and is announced as `[ivy-scope] workspace →
  <protocol> (widen with /clear-workspace)`, a prefix the loop writes and no hook emits. Each
  twin leaves one `decision` row in the journal with `kind: "classification"`: the opening of the
  message capped at 512 bytes, the twin, the route and, on a correction, the `event_id` of the
  row it overrides. The knowledge-capture extractor skips rows of that kind, so a record of
  routing never arms the knowledge gate. `/ivy status` reports the workflow, phase and protocol
  of one protocol's home and nothing more. The skill's workspace sentence names no group and
  points at `ivy_workspace(action="list")`.
- **The status bar shows the ticket a session holds** (2026-10-07). A window that holds a ticket
  shows `tk:<map>/<number>` right after its session badge, for example `S:3ca0 ·
  tk:route-audit/07`, and ` +N` when it holds N more. The map name is cut to 20 characters with
  `…`, as `test:` cuts a file name, and the number is printed as stored. A window that holds none
  shows no token, and there is no `tk:?`. The value is the `claim` Session section that the
  plugin option `enable_ticket_claim` records (the next entry), so with the option off no window
  shows one. A render reads it in the `jq` pass the session file already gets and spawns nothing
  new. A `claim` that is not a list of tickets, each with a map and a number, hides the token and
  leaves the other segments as they are.
- **A plugin option records the ticket a session holds** (2026-10-06). `enable_ticket_claim` is a
  boolean that is off by default, with `PANTHER_IVY_TICKET_CLAIM` as its environment twin: an on
  from either name wins. With it on, a hook reads the ticket headers of the tracker of hand-run
  maps above the session's directory (`.scratch/<map>/issues/*.md` under the nearest directory
  that holds `.scratch/<map>/map.md`) and records, in the session's own statusline file, each
  ticket whose `Status:` is `open` or `claimed` and whose `Claimed:` line carries the session's
  full id. Nothing shorter than the full id matches: a session's name can pass to another live
  session, and its id cannot. The value is read at session start and right after a Write or an
  Edit of a ticket (new hook `statusline/claim.py`), and at every prompt and turn end
  (`statusline/sync.py`, whose line gains a `claim` clause and whose two gate lines now read
  `model+claim+mcp not refreshed`). An edit that itself writes a `Claimed:` line without the id
  draws one notice, to the user and to the model. A new launch of a session clears the server
  sections of its file and keeps `claim`. The status bar shows the value as its `tk:` token (the
  entry above). Glossary: **Session section** in `CONTEXT.md`.
- **A plugin option turns knowledge capture off** (2026-10-06). `enable_knowledge_capture` is a
  boolean that is on by default, with `IVY_DISPATCH_G6` as its environment twin: an off from
  either name wins, and the variable now accepts `0`, `false`, `no` and `off`, where only `0`
  counted. The Stop hook `record/turn-end.py` reads the switch where the record would be written.
  While it is off the hook writes no `gate_dispatched{gate=g6}`, and its `[ivy-session]` line ends
  `G6: off by <name>; nothing recorded`, naming the name that says off. Off stops new records
  only: one already in the journal stays owed, and candidates seen while off are offered again
  once the gate is back on. The orchestrator no longer checks the variable itself, so a
  switched-off gate no longer leaves a record owed. Glossary: **Knowledge capture** in
  `CONTEXT.md`.
- **The statusline cache rulings** (hook-review map ticket 39, 2026-09-22, landing ticket 19's R2,
  R4, R5, R6 and R7; R3 landed with journal map 17 the same day). **Server facts are
  workspace-wide (R2)**: `mcp`, `lsp` and `workspace` describe the one server and root a
  workspace has, so `lib/statusline_cache/shared.py` files them in the `default` partition
  whatever `ivy_workspace` selects (`WORKSPACE_WIDE_SECTIONS`, `_group_for_section`; a mixed
  `update_sections` splits into one locked write per file), the callers stop passing a group
  (`mcp/health.py`, `mcp/indexing-ready.py`), and the renderer reads both partitions — the
  `default` file for the server segments, the group file for the workflow ones, one `jq` pass per
  existing file and the cold-start visual only when neither exists. Until then `health.py` filed
  the one server's status under `bgp/` while the renderer read one file, so the `mcp` segment of
  every non-default selection showed whatever a default-partition session had last written.
  **`last_checked_at` is re-stamped on every write (R5)** unless the caller's own data carries it;
  it was tested against the merged dict, which froze the stamp at the first write — `bgp`'s sat at
  2026-05-04. **The two orphan writes go (R6)**: `record/skill-invocation.py`'s `active_skill` and
  `render/workflow-aware-annotation.py`'s `active_agent` had no reader, and the skill hook's line
  now ends in the T1 clause for the flag it still touches; `health.py` and `indexing-wait.py` cite
  their writes too, which drains the write-discipline ratchet to `posttooluse/lint/ivy.py`.
  **`migrate_legacy_cache` is retired (R4)**: ticket 19 found no legacy `<hash>/statusline.json`
  in 24 cache directories while the migration ran on every SessionStart; a legacy file on disk is
  left where it is. **The residue sweep also removes a dead workspace cache (R7)** — a
  `cache/<hash>/` whose `default/statusline.json` records a `workspace.root` that no longer exists;
  no root, no file or unreadable is kept and counted, the caller's own never removed — and the
  SessionEnd hook removes the ending session's own overlay directory from every group partition
  (`clear_session_overlays`, payload key only). Glossary: **workspace-wide section** and
  **per-protocol section** in `CONTEXT.md`. Wire probes `cache-shared-sections` and
  `cache-sweep-and-legacy`, red on a `git archive` freeze of `d79d13c` and green on the landed tree.
- **One session-id rule: the id is bare, passed down, resolved in one written order, and never
  `unknown`** (journal map ticket 19, 2026-09-22, landing ticket 11's seven rulings — the map's
  last landing; ivy-lsp `08401a2`). Three resolvers carried three orders, and the
  SessionStart hook published a fourth form of the id: `workspace/detect.py` wrote
  `%Y-%m-%dT%H%M-<id>` to the env file and to two session files (one keyed on the detected root,
  one on `resolve_workspace_root()`), the engine hashed its file on `$IVY_WORKSPACE_ROOT or cwd`
  and re-resolved on every log record through a 5 s cache, a dead engine `resolve_session_id`
  ranked `CLAUDE_SESSION_ID` first, and both bash launchers fell back to a list of their own that
  ended in `echo "unknown"` — which the launcher's non-empty check accepted, so `sessions/unknown/`
  was what an unresolved launch wrote into. Now: the order is written once, in
  `lib/hook_utils/session.py::resolve_session_id_with_source`'s docstring (payload,
  `IVY_SESSION_ID`, `CLAUDE_SESSION_ID`, `CLAUDE_CODE_SESSION_ID`, the file keyed on the resolved
  workspace root, unresolved); the engine's `get_session_id` mirrors it, returns `None` when
  nothing resolves, and `__main__` **pins** the answer once at startup (`pin_session_id`; the cache
  and the dead resolver are gone); `workspace-common.sh::resolve_session_id` is a caller of the
  Python resolver only — it sets `RESOLVED_SESSION_ID` and `RESOLVED_SESSION_SOURCE` and echoes
  nothing (a `$(…)` capture would run it in a subshell and lose the source), or returns 1 — and
  `start-ivy-server.sh` / `start-serena.sh` log `Session id resolved:
  <id> (source: …)` or `Session id unresolved`, creating no directory and exporting nothing on the
  latter; the engine's unresolved process gets a disabled logger, one warning, and a rotating log
  at `<tempdir>/ivy-lsp-<pid>.log`. `workspace/detect.py` publishes the **bare** id, writes **one**
  session file keyed on `resolve_workspace_root()` (unlinking the detected-root one), and creates
  `sessions/by-start/<stamp>-<id>` → `../<id>` beside the session directory it now makes at
  SessionStart (idempotent per id). Tests: `tests/test_session_id_order_parity.py` (the two
  docstrings equal, the two resolvers agreeing on id and source for every line of the order, no
  bash copy), `tests/test_session_id_publication.py` (the bare env-file line, one session file,
  the link, idempotence), four new `tests/test_start_ivy_server.py` cases (inherited, delegated
  with its source, no source → no directory, the literal `unknown` refused), and the engine's
  rewritten `test_session_observability.py` (the `sessions/unknown/` assertion inverted on purpose).
  Docs: the README's `IVY_SESSION_ID` / `CLAUDE_SESSION_ID` rows, internals §11.1, and
  `hooks/scripts/observability/README.md` § "How a session is named". Wire probe `session-id-bare`.
- **G1 and G6 are recorded by hooks at their triggers** (hook-review map ticket 33, 2026-09-22,
  landing ticket 15's rulings). From 2026-09-11 the orchestrator was told to write both gates'
  `gate_dispatched` itself. Neither instruction ever executed: 16 blueprint-done sets and 306 turn
  ends, zero rows. Meanwhile every gate with a hook writer had records.
  - **G1.** The new PostToolUse hook `record/g1-blueprint-done.py`, on `mcp__.*ivy_workflow_state`,
    appends `gate_dispatched{g1, artifact: <home>/.panther-ivy/build-state.yaml}` when the engine
    accepts a `set` to `phase=blueprint-done`. `methodology` comes from the build state, and the
    session rides the envelope, so G1 drains through Phase 1.4's `owed_gates` like g0b/g2–g5. It is
    idempotent per session with no time window, via `owed_gates(…, window_hours=None)`, which is new.
  - **G6.** `record/turn-end.py` counts `apply_dedup(extract_candidates(journal, since, T))` after
    each `turn_end`. On a non-empty batch it appends `gate_dispatched{g6, candidate_count, since_ts,
    turn_end_ts}` at every such turn end; that is ruling 2, which overrides the cross-map note. The
    `[ivy-session]` line now always says which happened, `G6: no fresh candidates` included.
  - **Registry.** The three fields are optional `gate_dispatched` fields in the hook registry and the
    engine mirror (ivy-lsp, same ticket), which turns `test_full_payload_schema_matches_across_repos`
    green again.
  - **One writer per gate.** Phase 1.4's G1 step 0 and the G6 branch's step 8 are deleted. The G6
    branch now pairs the newest hook-written record against a later g6 verdict and rebuilds its
    batch from that record's window. `_JOURNALLED_GATES` stays `{g0, g7, g8}`, now pinned directly.
  - **Also fixed.** `knowledge_capture` no longer offers G6's own `gate_verdict` as a candidate.
    That verdict sits on the new window's inclusive lower bound, so an unsound G6 verdict would
    otherwise have re-armed G6 at every later turn end.
- **One resolver names the session directory, and observability is on by default on both
  surfaces** (journal map ticket 18, 2026-09-22, landing ticket 10's rulings 1, 2 and 4 and its
  landing assumption; plugin `1865aa0`; ivy-lsp `b6ae0cc`). `scripts/start-ivy-server.sh` computed
  its own `${IVY_WORKSPACE_ROOT}/.observability/sessions/${IVY_SESSION_ID}` for the main log and
  the debug trace while the engine it launched resolved its `events.jsonl` through
  `IVY_OBSERVABILITY_DIR` — one session, two roots, which is what the four 2026-09-18/21 probe
  sessions holding only a launcher log were. `workspace-common.sh` gains
  `resolve_session_log_dir`, shaped like `resolve_session_id`: one `python3 -c` call into the
  hooks' `lib.hook_utils.resolve_log_dir`, the old expression surviving only as a fallback the
  launcher names in its log (`session dir resolved by bash fallback`). `IVY_OBSERVABILITY_DIR`
  therefore redirects every file of a session and an isolated run leaves nothing in the live tree
  (the `journal-stamp-engine-row` probe now asserts it). The launcher's PID and heartbeat
  directories honour `IVY_LSP_PID_DIR` (which `cleanup/stale-pids.py` already did — the two
  disagreed) and `IVY_LSP_SESSIONS_DIR`, so `tests/test_start_ivy_server.py` runs the real script
  without touching `/tmp`. `tests/test_log_dir_parity.py` pins the plugin resolver equal to the
  engine's on the two levels the launcher reaches and records the tempdir level as a by-design
  difference it never reaches, and pins `IVY_OBSERVABILITY_ENABLED`'s default `1` on both surfaces:
  the engine's used to follow `IVY_LSP_DEBUG_LOG`, so Serena's `IvyLanguageServer`, spawned with no
  environment, was the one server writing no events; the same spawn's fallback log is now named
  `ivy-<mode>-<ts>-<pid>.log` as the launcher names it, not `ivy-lsp.log`. Docs: the README's env
  rows, and `hooks/scripts/observability/README.md` names the three spawn paths and the one
  precedence. 19's launcher lines are untouched.
- **The observability stream mirrors WARNING and above, and one reaper sweeps per-session
  residue** (journal map ticket 17, 2026-09-22, landing ticket 09's two rulings; plugin `41b66e3`
  code, `210f56b` config/docs/probe; ivy-lsp `6b971e4`). The engine's `SessionJsonLogHandler`
  mirrored every root log record into `events.jsonl` at DEBUG, so the stream was a JSON twin of
  `ivy-lsp.log`: 79% of a measured 17,925-row stream was DEBUG and the 113 real warnings were 0.6%
  of it. The handler's level now comes from `IVY_OBSERVABILITY_LOG_LEVEL` (default `WARNING`; a new
  `userConfig.observability_log_level` row wired through `settings.json`, `.mcp.json` and
  `.lsp.json`; `IVY_LSP_DEBUG_LOG=1` keeps the text log at full verbosity), the structured `mcp`
  and `analysis` rows never pass through it, and `describe_logging_config` reports the level.
  `workspace/detect.py`'s SessionStart sweep — which existed as `_prune_old_sessions` and keyed on
  the directory's own mtime, deleted the calling session's directory on a resume older than a
  week, looked only under the workspace root, ignored the statusline overlay directories
  `journaling-internals.md` §12.5 promised a reaper for, and said nothing — is now
  `_sweep_session_residue`: the observability root resolves as `resolve_log_dir` does
  (`IVY_OBSERVABILITY_DIR`, else the detected root), every foreign directory whose **newest entry**
  (`lib.side_state.newest_mtime`, promoted from the side-state reaper's `_newest_mtime`) is older
  than seven days goes, under that root and under every `cache/<ws>/<group>/sessions` of the
  statusline cache; the caller's own directories (its bare id, any `<stamp>-<id>` of it,
  `$IVY_SESSION_ID`) never go; the `by-start/` index ticket 19 adds is skipped and its dangling
  links are unlinked; no symlink is followed; a payload with no session id sweeps nothing and warns.
  The `[ivy-workspace]` status line gains `[ivy-cleanup] swept N observability session dir(s), M
  statusline overlay dir(s)` only when something was removed. Docs: internals §11.1 (two families,
  two clocks), §12.3 and §12.5 (the reaper has a name), the README env table, the `[ivy-workspace]`
  row here. Tests: `tests/test_session_residue_sweep.py` (eleven, in-process and through
  `run_hook`) and the engine's mirror-level tests. Wire probe `observability-sweep` PASS: a
  three-week-old foreign directory is gone after SessionStart, a three-week-old directory whose file
  was written today stays, the run's own directory stays (the case redirects the observability root
  into scratch, because the headless Bash sandbox refuses writes under the harness's run directory).
- **The render, statusline and prompt family's unowned findings** (hook-review map ticket 31,
  2026-09-22). **The session summary had never worked in the real topology**: `find_modified_ivy_files`
  ran its three `git` calls with no `cwd=`, and every hook's cwd is the PANTHER superproject, where
  a `.ivy` edit moves only the `panther_ivy` gitlink — so the Stop summary no-opped after every real
  edit ever made. The calls now run in the workspace root `workspace_root.py` resolves, return
  absolute paths (so `build_summary` can read them from any cwd), and take 2 s each rather than 5
  under a 10 s Stop registration; `main.py` shows each lint line relative to that root. Pinned by a
  superproject/submodule fixture — the flat-repo cases stay green. **The SessionStart primer stopped
  teaching workflow names that do not exist**: `NO_FIX_WITHOUT_VERIFY (verify)` → `(refine)` and
  `NO_LAYER_WITHOUT_SCAFFOLD (build)` → `(scaffold)`, delivered 20× in 14 sessions, and
  `test_iron_law_card_parity.py` now pins *both* the primer and the card to each law's `workflow=`
  attribute in `iron-laws.md`, so a workflow rename carries them along instead of leaving them
  behind. **`render/workflow-aware-annotation.py` says where it wrote**: the `.ivy` branch emits
  `[ivy-state] recorded test_file <basename> to <overlay path>` on both branches — inside a workflow
  it replaces an `[ivy-noop]` that denied a write which had just happened; outside one the
  orientation hint stays in `additionalContext` — and with no workspace root it says
  `not recorded (no workspace)` rather than naming a file nothing wrote. **A timed-out or vacuous
  verify that names no isolate renders `*`**, the journal's own sentinel, where `render/tool-result.py`
  said `unknown`. **`prompt/style.py` surfaces only this session's return-shape violations**: the
  predicate is the ENVELOPE `session_id` that journal ticket 14 stamps and ticket 29 pinned — an
  unstamped row is "not mine" (§4.3), and a row carrying the id in its payload instead is ignored
  with a warning naming the drifted writer; before this a peer's violation was injected into this
  session's model as its own. **`workspace/scope.py`'s docstring says what the hook is** — an
  orientation hint and the iron laws' only live delivery, warning permanently (ticket 18 ruling 1) —
  dropping the promotion clause and a `blocking` keyword argument that never existed;
  `tests/test_workspace_scope.py` now cites that ruling instead of a file that is gone. Two of the
  ticket's sites landed elsewhere and are recorded, not redone: `statusline/sync.py`'s destination
  resolver and this hook's `WorkflowContext.visible(payload_session_id(...))` call, both journal map
  ticket 16 at plugin `ac98a6b`. **The write-discipline lint resolves import aliases**: a writer
  bound as `update_overlay_from_hook as _overlay_update` was invisible to
  `test_observability_write_discipline.py`, which matched the called name and never what the import
  bound, so the annotation hook's overlay write went unchecked; `update_overlay_from_hook` and
  `mark_session_activity` are now write names. Resolving aliases exposed six uncited writers, not
  the two the plan predicted — the two are fixed here and the other four (`mcp/health.py`,
  `mcp/indexing-wait.py`, `posttooluse/lint/ivy.py`, `record/skill-invocation.py`) sit in the
  lint's `_KNOWN_UNCITED_WRITERS` ratchet, which fails on a stale entry so the set only shrinks;
  ticket 39 owns the first, second and fourth through R2 and R6. **`mcp/activity.py` reports its
  write**: `[ivy-activity] recorded 1 activity signal (mcp:<tool>) to side-state slot
  SESSION_ACTIVITY`, the slot standing in for a path exactly as the watermark hook's line does
  (a slot has no caller-visible path; `SideState.path()` is for append-logs), and
  `not recorded (session unknown)` when the payload names no session; until then the action path
  was an `[ivy-noop]`, a write calling itself a no-op.
- **A journal row is filed by the workflow it belongs to, never by the workspace** (journal map
  ticket 16, 2026-09-22, landing ticket 06's eight rulings; plugin `ac98a6b` code, `2056597` docs,
  `8d933dd` probes; ivy-lsp `ab75700` + `54077aa`). The hook resolver used to go artifact path →
  own flag → the workspace's `active_group` → a scan of every flag → the `protocol-testing/` root,
  which filed a minip workflow's G3 on a bgp test file in bgp, where minip's `owed_gates` never read
  it, and let a critic fan-out's workspace switch redirect a peer's bgp gate into minip. Now
  `lib/workflow_state/context.py::journal_destination(protocol, session_id)` is explicit protocol →
  the one flag this session owns → `None`, with no artifact step, no workspace file and no scan;
  `find_protocol_dir` and `resolve_protocol_from_workspace` are gone with their exports, while
  `protocol_from_path` stays for the drift hooks, which name the protocol a call is *about*.
  `find_active_flags()` sweeps every home — every `protocol-testing/<protocol>/` with a flag plus
  the **plugin home**, `protocol-testing/.panther-ivy/`, addressed as `protocol="plugin"` for work
  that concerns no protocol — and `home_label` / `protocol_dir_for` / `PLUGIN_HOME` name them.
  `WorkflowContext.current(protocol, session_id)` is the writers' resolver;
  `WorkflowContext.visible(session_id)` (own flag, else the only flag there is, else nothing) is
  the render hooks' (`tool-result`, `summary/main`, `workflow-aware-annotation`); `prompt/style.py`
  stays strict to the session's own flag. Writers: `posttooluse/gates/run-gate.py` drops its
  `artifact_hint` (the edited file is the row's `artifact`, never its address);
  `record/workflow-error.py` and `mcp/retry.py` pass the tool's `protocol` and the payload's
  session id; `record/workflow-session.py` requires `tool_input.protocol` and, before stamping,
  ends this session's flag in every *other* home with `workflow_ended {superseded}` (one session,
  one flag); `cleanup/stale-workflow.py` sweeps every home, decides each flag on its own and
  reports the sweep in one `[ivy-cleanup]` envelope whose one T2 clause names every journal an
  `expired` end row reached (no PROJECT.md for the plugin home); `statusline/sync.py` mirrors own
  flag → the active group's → the sole flag; `render/project-md.py` drops the `active_group`
  fallback and renders nothing for a call naming no protocol or `plugin`. On the engine every
  write — `set`, `clear`, `set_build`, `append_journal` — is **refused without `protocol`** (reads
  keep the workspace scope), a write under a root with no `protocol-testing/` says so, and
  `ivy_verify` takes an optional `protocol` and writes no `verify_result` without it (`warnings`
  says why); `lib/hook_utils/tool_params.py` declares it. Docs: contract §1 "Where a row goes",
  writers §3 "Destination", internals §4.3 / §10.2 / §10.5, the consumer table in
  `postuse-hook-ordering.md`, every documented `ivy_verify(` names `protocol`,
  `meta-self-mod-ops` sets `protocol="plugin"`, `CONTEXT.md` gains Home / Plugin home /
  Destination / Workspace, and `docs/adr/0003-rows-are-filed-by-workflow-never-by-workspace.md`
  records the three rejected shapes. Tests: fixture flags are stamped and payloads carry the
  session id (an unstamped flag is nobody's), `test_protocol_dir_concurrency.py` is rewritten
  around `journal_destination` and guards that no journal writer resolves its home bare. Wire
  probes `plugin-home-g0b` (a `plugin` session's G0b lands in the plugin home while the workspace
  names bgp) and `cross-protocol-verify` (a minip workflow's `ivy_verify` on a bgp file journals in
  minip) both PASS. History stays as written. Closes hook-review 29 item 3 and map #1's
  `active_group` HIGH.
- **The `record/` family's three unowned findings** (hook-review ticket 29, 2026-09-22). `turn_end`'s
  **`clean` is derived** instead of asserted: it was a literal `True` with a comment saying no
  turn-level error state was reachable from a Stop hook — true when written, untrue once ticket 37
  put the outcome record on disk, so all 306 archived rows call their turn clean, crashes included.
  New `lib/hook_utils/unfinished.py::turn_clean` answers ticket 11's ruling 7 from a bounded tail of
  that record: false when, since the previous `turn_end`, a hook's end row read `crash` or `silent`,
  or a run started and never finished within its `hooks.json` budget. It anchors on the newest end
  row of `record/turn-end.py` itself, so a crash marks *its own* turn and not the rest of the
  session; it derives unfinished-ness rather than trusting `overdue` rows (ticket 12's amendment —
  Stop runs in parallel with `observe.py`, so that row may not exist yet); it takes **no lock**,
  because `append_record` holds the record's own and `flock` would deadlock the hook against its
  own writes; and it never raises, returning `(True, ["clean unknown: …"])` — unknown is not dirty,
  and is not silent either. The reasons ride the line, not the payload (`clean` stays a bool; a new
  field would need both repos' registries): `[ivy-session] recorded clean=false (crash:
  mcp/health.py; unfinished: posttooluse/lint/python-format.py); turn_end appended to journal at …`.
  `record/askuserquestion.py` **stops claiming records it did not write**: `_append_jsonl` returned
  `None` both when no directory resolved and when the write raised, and both rendered as `recorded …
  to (no log dir)` — a T1 persistence claim for data that reached no file, naming a cause that was
  not the cause. A failed write now reads `[ivy-question] JSONL write FAILED at <path>: <err> — N
  question(s), M answer(s) NOT recorded (id=…)` and never begins with `recorded`; `(no log dir)`
  means only that no directory resolved. That log was also **unbounded** (2.90 MB across three files
  in the live tree) because it is not a side-state slot — it lives under a protocol directory — so
  the new public `lib.side_state.rotate_log(path, *, max_bytes, backups)` lends it the one rotation
  implementation under the same lock, at the slots' own 5 MiB × 5 generations, creating nothing when
  the file is absent. `record/skill-invocation.py`'s references listing **names the cap that
  actually stopped it**: `_load_references` breaks on the file-count cap and on the char budget and
  blamed the budget for both, so six tiny files were reported as exceeding 8000 characters; it now
  returns which one stopped it and the listing and the `[references-cap-hit]` stderr line say
  `exceeded the 5-file auto-load cap` or `exceeded the 8000-char auto-load budget` accordingly. Its
  dead `journal_suffix = ""`, interpolated into three messages since the journal write was removed,
  is gone with the unused `import os` in both record hooks. Three sibling sites of the same ticket
  landed elsewhere and are recorded here only: `record/workflow-error.py`'s G4 artifact (journal map
  15, `e9d6431`), `record/workflow-session.py:70`'s protocol resolution (plugin `244f772`), and
  `record/return-shape.py`'s `session_id` stamp (journal map 14, `43e0616`) — whose envelope-key
  placement this landing pins in `tests/test_return_shape.py`.
- **Unfinished-run detection** (hook-review ticket 12's rulings, landed by ticket 38, 2026-09-22).
  Ticket 37 made a killed hook's timeout *visible after the fact* — a `start` row with no `end` row
  in `hook-outcomes.jsonl` — but only to someone who ran
  `/panther-ivy-plugin:hook-outcomes` and asked. `observability/observe.py` now notices it by
  itself at the next event of the same session: the new `lib/hook_utils/unfinished.py` reads a
  bounded 512 KiB tail of the record under its own lock sidecar, writes one `overdue` row per run
  past its registration's `timeout` (`{…, "phase": "overdue", "budget_s", "by":
  "observability/observe.py"}`, no margin), and hands back what to say. The user gets an
  unfilterable `[ivy-hook] UNFINISHED <hook> <event>: did not finish within its <N> s budget` on
  every such run; the model gets `[ivy-hook] <hook> did not finish on <event> within its <N> s
  budget: its gate or effect did not happen` once per session per `(hook, argv)` — for
  `mcp/health.py` and `mcp/indexing-ready.py`, `…: the readiness check did not run; the call was
  allowed (tool <tool>, tool_use_id <id>)` — on the events whose envelope carries
  `additionalContext` and never inside a subagent. All of it rides the ONE envelope the observer
  already emits, the circuit breaker's included. The reconcile has a 0.5 s wall-clock ceiling under
  observe's tightest (2 s SessionEnd) registration and reports overrunning it as `[ivy-hook]
  reconcile skipped: …` rather than going quiet; it writes nothing under
  `IVY_OBSERVABILITY_ENABLED=0` or for a payload naming no session. `scripts/render-hook-outcomes.py`
  now distinguishes a run the observer *found* unfinished (`UNFINISHED - found <HH:MM:SS> by <by>,
  <N> s budget`) from one nobody has noticed yet, and `late` narrows to a run that carried an
  `overdue` row and ended anyway. New slot `RECONCILE_ANCHOR`; the budget table moves out of the
  reader into `unfinished.py` so the surface that judges a run and the surface that reports it read
  one table. Glossary term *Unfinished run* in `CONTEXT.md`; `output-style.md` drops its claim that
  `~/.claude/debug/<session uuid>.txt` tells a timeout from a never-invoked hook — ticket 12
  measured that it logs no hook start, timeout or kill.
- `gate_dispatched.artifact` is a filesystem path to the one thing the gate judged, never free
  text (journal map ticket 15 landing 04's rulings, 2026-09-21): G4 records `ivy_verify`'s
  `relative_path` resolved against the workspace root and `null` when absent, never the protocol
  directory (all 24 archived G4 rows carry the directory — hook-review 29 item 1); G0b records the
  plan file and puts the action it judges in the new optional `observed_action` (free text, 500-char
  cap); G5 records `output_dir` or `null`. `methodology` is closed to `{nct, nact, nsct}` and
  omitted when the writer has no value. Both registries gain `_FIELD_SHAPES`: an `artifact` holding
  a newline or more than 1,024 characters is moved into a warning and written as `null`.
  `owed_gates` rows carry `observed_action`. Rows on disk are not retro-edited. Wire-probed by
  `scripts/probe/cases/g0b-observed-action.json`. (The g0/g7/g8 sentinel strings in
  `record/agent-dispatch.py` become `null` in a follow-up, once hook-review 28's edit of that file
  lands.)
- **The outcome record** (hook-review ticket 11's rulings, landed by ticket 37, 2026-09-21).
  `run_hook_main` writes a `start` row before every hook's `main` and an `end` row after it to
  `.observability/sessions/<sid>/hook-outcomes.jsonl` (the `HOOK_OUTCOMES` slot, rotated like
  `hook-events.jsonl`): `outcome` is `context` / `message` / `noop` / `deny` / `silent` / `crash`
  / `exit`, with `exc`, `at`, `code` and a 200 B `detail` when relevant, and `tool` +
  `tool_use_id` on tool events. A start row with no end row past the registration's timeout is a
  timeout's evidence. A crash is now also told to the model once per session per (hook, exception
  type), on the events whose envelope carries `additionalContext` and never inside a subagent.
  `session/start/check-hook-paths.py` leaves the tree check's summary on its own end row.
  `/panther-ivy-plugin:hook-outcomes` renders the two tables (`scripts/render-hook-outcomes.py`).
  `mcp/indexing-wait.py`'s dormant SIGTERM handler is deleted (ticket 12 ruling 9): it ended in
  `sys.exit(0)` and would have forged an `exit` end row for a run the runtime had killed.
- Every journal row carries `session_id` as a sixth envelope key beside `event_id` (journal
  map tickets 02 → 14, 2026-09-21): the bare Claude Code session id of the writer, or `null`.
  Hook writers take it from their own payload (`payload_session_id`); the engine writes `null`
  and returns the `event_id`(s) it wrote, and the new PostToolUse hook
  `record/journal-stamp.py` (`[ivy-stamp]`) rewrites exactly those rows under `journal_lock`.
  The payload-level stamp the four gate handlers and the G4 writer used to put in
  `gate_dispatched` is gone; `owed_gates` reads the envelope. Rows on disk from before the key
  read as `null` = "not mine".
- `lib/side_state/`: one owner for the thirteen per-session files hooks share between
  processes — session key from the payload (unknown fails closed), six kinds, three of them
  (counter, document, tally) taking a `flock` across the whole read-modify-write, per-slot
  durability, TTL, rotation and reaping. Glossary terms *side-state* and
  *slot* in `CONTEXT.md`; ADR-0002 (hooks never import the engine).
- **The drift card's two remaining surfaces (ticket 11 Landing 2).** Landing 1 computed staleness
  and showed it at session entry; it is now also said at the two moments it changes or matters.
  `posttooluse/drift/ivy-edit.py` reports when a `.ivy` edit has just invalidated the protocol's
  last recorded verdict — deriving the protocol from the *edited* path, not the active workspace,
  so editing one protocol never reports freshness about another. `pretooluse/drift-advisory.py`
  states both index and result staleness immediately before a verdict-bearing call, on an anchored
  matcher naming only `ivy_verify` and `ivy_compile` — exactly the two tools that write
  fingerprints, so it can never warn about a staleness the ledger cannot describe. It is deduped
  per session per subject and re-announces on a worsening, because repeating it before every call
  trains the reader to skip it while going quiet on a worsening loses the warning when it counts.
  Both warn and never block.

### Changed
- **The wire probe reaches `claude` through one port** (2026-10-11). `scripts/probe/wire_probe/`
  now holds `Session` and `Conversation`, the wire probe's port to the `claude` process, and
  `ClaudeCLI`, the adapter that starts the real command line. `run_case` takes a `session`
  keyword and uses `ClaudeCLI` when it is left out, so a test hands it a scripted session in
  place of patching the script. A driven case still sends one line per turn and waits up to
  480 s for that turn's result; closing still waits 60 s and records `returncode: null` for a
  process it had to kill; a one-shot run killed at its timeout still records `-1`. The command,
  environment, lines sent, run record and output of every case are unchanged, but for one order:
  when `claude` has already exited as a line is sent, `sent message N` is now printed before the
  traceback rather than not at all.
- **The wire probe's judge is one call** (2026-10-11). The scoring half of
  `scripts/probe/wire-probe.py` now lives in the package beside it, `scripts/probe/wire_probe/`,
  behind `judge(out, *, projects=None)`: it reads a Probe record and the session's transcripts,
  writes `verdict.json`, and returns the verdict, the exit code and the lines that report it,
  printing nothing. `projects` is where transcripts are read, `~/.claude/projects` by default,
  resolved when the call is made. `score --run` and the end of `run` print those lines once
  judging ends rather than as it goes, so an error raised mid-judgement leaves no partial
  report; for every saved Probe record the output, the exit code and `verdict.json` are
  unchanged.
- **The plan gate dispatches in its own turn, and the hand-off pair retires** (2026-10-11).
  After the plan gate returns SOUND, the orchestrator sets the plan's workflow at the
  `phase_before_plan` its `plan_approved` row records and dispatches that workflow's specialist in
  the same turn. It writes no `pending_dispatch`, and the next turn no longer consumes one. With
  that, nothing is instructed to write `pending_dispatch` or `workflow_resumed`, so both leave the
  journal registry: a write of either is refused as an unknown event type, as `context_switch` has
  been. Archived rows of both stay readable, and a `pending_dispatch` written under its old `reason`
  field now reads back as written. The hook library's `append_pending_dispatch`, which had no
  caller, is gone. The plan-fidelity gate's SOUND routing reads "proceed", and a knowledge-capture
  batch that abstains twice is recorded ABSTAIN and is not offered again. `[ivy-resume]` stays, as
  the SessionStart hook's line when it leaves an active workflow to the PROJECT.md warm-resume.
  Glossary: **Release** and **Detail** in `CONTEXT.md`.
- **The server blocks no longer set the engine's worker counts** (2026-10-10). `.lsp.json` set
  8 / 8 / 6 / 2 for the language server, and `.mcp.json` set 4 / 4 / 4 / 2 with 4 concurrent
  tools for the MCP tool server. At the default `performance_profile` both run the engine's own
  counts: 4, half the machine's cores, 4, 2 and 4. The `high` profile gives the language server
  its former row, and an `.ivy-lsp.yaml` can set the counts, which the blocks used to override.
- **The `.ivy` lint hook reports to a subagent only, and reads native blocks and the header as the
  engine does** (2026-10-10). The main session receives the Language Server's push diagnostics for its
  own edits, so `posttooluse/lint/ivy.py` now answers a main-session write with one `[ivy-noop]`
  line, `<file>: main session; …`, and still marks the session active; a subagent, which receives no
  push diagnostics for its edits, gets the findings as before. A file the hook cannot read, an
  undecodable one included, is reported in both. Braces inside a `<<< … >>>` native block are no
  longer counted (over the committed models the hook reported an imbalance in 32 files the engine
  finds balanced), a quoted symbol ends at its line as the Ivy lexer reads it, and the `#lang`
  header is accepted after leading whitespace and in any version. `tests/fixtures/ivy_structure_cases.json`
  holds the hook's reading and the engine's together, case by case, and names where they still
  differ. A main session whose Language Server is not running gets no structural line at all. The
  wire cases `lint-speaks-in-subagents` and `drift-surfaces` read the hook from a subagent's write.
- **Each session's hooks and status bar read that session's own workspace selection**
  (2026-10-09). A session's selection is `workspace.json` in its Session folder, written by its
  own MCP server; the hooks now read it there, and a session that never chose takes the starting
  workspace (`IVY_STARTING_WORKSPACE`, else the plugin option `starting_workspace`), resolved
  against the workspace root's groups. A peer session's `ivy_workspace` call no longer changes
  this session's edit-scope warning, drift advisory, indexing-ready gate, start-up line or status
  bar. The hooks' one reader is `lib.hook_utils.session_selection`; `resolve_workspace_state_path`,
  `read_active_workspace`, `resolve_active_group_for_hook` and `statusline_cache._resolve_active_group`
  are gone, and nothing reads `<workspace root>/.ivy-workspace-state.json` any more. The
  session-start card says which selection the session has: its own choice, the starting
  workspace, its own clearing, or none, naming the option when nothing is stored and saying so
  when the stored name is no group of this workspace. The status bar takes its group from a new
  `selection` Session section (`group`, `set_by`) that the session-start and `ivy_workspace` hooks
  write; `workspace` in the `default` partition keeps `root` and `detected_at` only. The start-up
  line's `Active workspace:` suffix no longer reads `IVY_ACTIVE_WORKSPACE`, and
  `render/project-md.py` finds the workspace root by the launcher's rule instead of through the
  old file, so it no longer does nothing in a workspace that never had one. The test suite clears
  an inherited `IVY_STARTING_WORKSPACE` for every test. A session launched on an older plugin
  snapshot keeps the old readers until it ends.
- **`cleanup/stale-pids.py`'s docstring says who ends a Language Server that lost its parent**
  (2026-10-09). The orphan sweep takes only a server told to serve this workspace root by its
  `--workspace` flag, so one Serena started, which carries none, is never its candidate. The
  docstring now says that the engine's parent watchdog ends such a server a few seconds after
  it is reparented, and that the flag rule is kept on purpose. No behaviour changes.
- **Ivy server PID files and the session heartbeat live in the session's Session folder**
  (2026-10-09). The launcher writes `<mode>-<root hash>-<session>-<pid>.pid` into the session's
  folder as soon as the folder is known, before its log opens, and touches `heartbeat` there at each
  launch with an id of its own; the heartbeat is kept after the server exits. A launch with no
  session of its own (no id, or one borrowed from the shared hint file) writes neither.
  `IVY_LSP_PID_DIR` and `IVY_LSP_SESSIONS_DIR` are retired: `IVY_OBSERVABILITY_DIR` redirects both
  files with the rest of the session's records. The session's own readers (the MCP health check, the
  startup wait, the statusline's `mcp` segment, the launcher's restart kill) read its folder. The
  sweeps (the launcher's, `cleanup/stale-pids.py`, `cleanup/ivy-lsp.py`) walk the Session folders of
  their own workspace root and remove dead files of that root's hash only; another root's are left
  and counted. The orphan sweep's tracked set also reads the root's own `.observability/sessions`,
  and the SessionEnd teardown reads the session's own folder first. The hooks' session-hint writer
  and reader follow `IVY_LSP_RUNTIME_DIR` (default `/tmp`), as the engine's reader does. The wire
  probe's `KILL:` lines find their target in the run's Session folders and refuse an observability
  directory outside the run directory and its scratch; a case that still sets `IVY_LSP_PID_DIR` is
  refused. A session started before this change keeps its PID file in `/tmp/ivy-lsp-pids` until its
  servers relaunch.
- **Serena's launcher log is a file in its session's folder** (2026-10-09). `scripts/start-serena.sh`
  wrote `${IVY_LSP_LOG_DIR:-/tmp}/serena-<ts>-<pid>.log` for every launch and looked its session up
  only after its three early exits. It now looks the session up first and writes
  `serena-<ts>-<pid>.log` into the Session folder, beside the servers' logs. A launch with no
  workspace above its start directory files it in the temp fallback folder the hooks use. Lines
  logged before the path is final are kept and written first, as `start-ivy-server.sh` does, and a
  launcher that ends before its log is open leaves them in the no-session file. With no session the
  log is still one file in the launcher's log directory. Each early exit (`panther-serena`,
  `serena-mcp-server` or `ivy_lsp` not found) now writes its reason into the log as well as to its
  error output; two of the three used to leave only a bare connection failure. Serena's own log
  directory is unchanged, and the tests that start the launcher keep its files inside their
  temporary directory.
- **The tool catalog documents the `_context` block, and what a delegated result carries**
  (2026-10-09). `skills/ivy-toolkit/references/tool-catalog.md` gains a paragraph under its
  header notes: the fields a result carries while a workspace is active, the banner built from
  them, and the calling session's block plus `route` and `host_session_id` on a result the MCP
  server delegated to a Language Server, with the banner's `Sidecar host` part. Until now the
  catalog never named `_context`.
- **A refiner that cannot ask reports its diagnosis and stops, and the loop dispatches no
  builder** (2026-10-09). The refiner agent holds no `AskUserQuestion`, so its Phase 6 checkpoint
  and Phase 7 fix-strategy briefing never reached the user, and its normal FAIL exit requested a
  fix nobody had chosen. `skills/refine-ops/SKILL.md` Phase 6 gains "When you cannot ask": on every
  route into Phase 6 (a FAIL, an UNSOUND verdict or an ABSTAIN) the refiner writes its diagnosis and
  the Fix Strategy briefing into its reply, a structural fix among its options, requests no fix,
  clears the workflow and returns a `null` hint. A dispatch that carries the fix the user chose
  resumes at Phase 7, so the attempt cap still counts it. The loop's return rule in
  `skills/ivy/SKILL.md` relays such a briefing and dispatches no builder, and the refine overlay's
  hand-off table gains the `null` row. Pinned by
  `tests/test_refine_ops_reports_a_fail_when_it_cannot_ask.py`.
- **The refiner reads a lone missing-Linux-header compile error as generation passed, and
  verifies** (2026-10-09). On a host whose C++ build cannot include `linux/if_packet.h` (every
  test on the standard library's `udp_impl` meets it), `ivy_compile` returns exactly one error with
  `source: cpp_compiler` naming that header, although Ivy's front-end check and C++ generation
  passed. `skills/refine-ops/SKILL.md` Phase 3 now reads that one result as passed, says so in the
  reply, and moves to Phase 4, whose HARD-GATE excepts it; any other compile error keeps the
  diagnose branch. The refiner holds no `AskUserQuestion`, so at Phase 2 it takes every test of the
  protocol, names them, and writes the Situation Briefing into its reply instead of waiting. The
  toolkit's quick reference now puts `ivy_compile` before `ivy_verify`, the order the refine
  workflow runs them in. Pinned by `tests/test_refine_ops_host_header_error.py`.
- **The startup wait's default fell from 20 s to 10 s, and every wait it makes is charged inside
  its budget** (2026-10-09). The semantic model now takes minutes to build, so the wait usually
  ended on its deadline having learned only that the tools were registered. The LSP's 5 s wait after
  a ready server no longer runs past the budget, so the hook stays 5 s under its 30 s registration at
  the 25 s clamp. The budget is read inside the hook's crash guard, so a fractional value no longer
  stops the hook at import.
- **A model nobody requested reads `off` at once, and the startup wait does not wait for it**
  (2026-10-09). With `IVY_LSP_PREWARM_MODEL=0` the engine now logs `[INDEX-MODEL-SKIPPED]` at the
  pre-warm thread's start. The bar's `model` section and the startup wait's phrase read it as `off`
  (` Model: off (pre-warm not requested; it builds at the first tool call that needs it).`), where
  they read `building` for the whole graph stage. Registered tools now finish the startup wait in
  that one case, since no model is on its way; the LSP's grace still follows. The token is never
  evidence that a model exists, so the readiness check on an ivy-tools call is unchanged. A model a
  tool call builds later and lands past its deadline still reads `ready`.
- **The tool references send a reader to `full_output` for the checker's whole output**
  (2026-10-08). `ivy_verify` now keeps the whole output in a file in the session's Session folder
  whenever its result leaves `raw_output` out or cuts it, and names the file in a new
  `full_output` field. `skills/ivy-toolkit/references/tool-catalog.md` lists the field and says
  what it holds, and `error-reference.md` no longer tells a reader to call again with
  `compact=false` to see the raw output.
- **The hooks tree check runs under one 6 s budget, and a skipped check reaches the model**
  (2026-10-08). The SessionStart self-test and the PostToolUse check share one budget, held in
  `lib/hook_utils/tree_check.py`; it was 3 s, and under a session start's load about one start in
  eight ran out of it. `check-hook-paths.py`'s registration rises from 5 s to 10 s, keeping 4 s
  above the budget. A skipped check is now told to the model as well as the user, and a check cut
  short after it found broken scripts lists them and says it did not finish. The PostToolUse check
  now leaves its summary on its outcome-record end row, as the SessionStart one does.
- **The orchestrator's routing text routes 75 of 78 specialist prompts** (2026-10-08). The
  dispatch table and the routing rules in `skills/ivy/SKILL.md` were rewritten where the routing
  harness (`evals/gepa_routing/`) showed prompts going to the wrong place. The refiner now takes
  compiling or verifying a model when no implementation under test is named, and a request to run
  verification by name. The experimenter takes configuring a run and the errors in a run's output
  directory. The reviewer takes a protocol's requirement manifest. Writing RFC rules into a model
  as Ivy code is builder, while listing or tracing them stays review. Whether the plugin's own LSP
  or MCP server is working is triage, and how it works is knowledge. An Ivy experiment run under
  PANTHER is in scope, and changing PANTHER's own code is not. A resume prompt re-dispatches the
  active workflow's specialist instead of being answered inline. On the harness the text scores 75
  of 78 positives on two runs (it scored 65), with abstain 32 of 32 and no-dispatch 15 of 20
  reported apart. The knowledge table is unchanged.
- **The annotation hook's agent line says the agent returned** (2026-10-08). PostToolUse of
  `Agent` fires after the dispatched agent has finished, so the `[ivy-state]` line no longer calls
  it active: `[ivy-state] agent returned: <type>, target_file=<file or <n/a>>` inside a workflow
  (it read `active-agent=<type>, …`) and `[ivy-state] agent returned outside workflow: <type>`
  outside one (it read `agent dispatched outside workflow: <type>`). The line still fires at the
  same event for the same agents, and the hint the model gets outside a workflow is unchanged.
- **A session's statusline files live in its Session folder** (2026-10-08). The session file is
  `statusline-session.json` and the session's Current test file is `statusline-current-test.json`,
  both at the top level of the folder the session's records are in
  (`$IVY_OBSERVABILITY_DIR/sessions/<sid>/`, else `<root>/.observability/sessions/<sid>/`), where
  they were `cache/<hash>/sessions/<sid>/session.json` and one
  `cache/<hash>/<group>/sessions/<sid>/overlay.json` per group. The current-test file keeps one
  entry per group, `{"version": 1, "groups": {"<group>": {"test_file": {...}}}}`, so a group switch
  shows the new group's test. Neither file carries a `root` stamp. The writers are handed the
  launcher's root, which is the protocol directory from a start four or more levels below one, or
  inside a `panther_ivy` checkout outside PANTHER; a root with no Workspace root still writes
  nothing anywhere and says so. The renderer finds the folder in bash, by the same root rule
  (`workspace.sh::statusline_session_folder`), with no Python call and no temp step;
  `tests/test_statusline_session_folder_parity.py` pins the two. The group files stay in the
  cache. The code's "overlay" names follow the file: `current_test.py`, `current_test_path_for`,
  `update_current_test`, `read_current_test`, `clear_current_test`, the `_from_hook` wrappers, and
  the renderer's `statusline_current_test_load`. Sessions on an older plugin snapshot keep writing
  the old cache paths until they end, and the SessionStart sweep drains them as before.
- **The statusline's debug log is `statusline.log` in the Session folder** (2026-10-08), unrotated,
  once the render has found the folder and it exists; before that, and for a render with no root,
  no session id or no folder yet, it is still `~/.claude/panther-ivy-plugin/logs/statusline.log`,
  rotated at 1 MiB with two kept.
- **A server launcher's failed Python call says so, with its error output, and names its
  stand-in** (2026-10-08). `scripts/workspace-common.sh` asks the plugin's Python code for the
  workspace root, the real path of the start directory, the session id and the session folder.
  Each of those calls used to discard its error output, and when one failed the launcher took a
  stand-in silently, save the session folder's `session dir resolved by bash fallback: <dir>`.
  Now a call that exits non-zero writes one line to the launcher's own log, `<call> (<module>)
  FAILED; its stand-in is <stand-in>: <reason>`, followed by every line of the call's error
  output; `<reason>` is that output's last line, or the exit status when there is none. A call
  that exits 0 has answered and logs nothing. Both server launchers log these lines; a line from
  before the log is open is written first into it, as every early line is. The stand-ins
  themselves are unchanged. When the workspace-root call fails, the launcher now walks for a
  PANTHER tree directly instead of asking the resolver a second time. The old
  `session dir resolved by bash fallback` line is gone. The glossary gains **Server launcher**
  and **Stand-in**.
- **The hooks read a workflow journal with PyYAML's C parser, and require it** (2026-10-08).
  `lib/workflow_state/schema.py::load_entries`, which every hook read of a journal goes through,
  parses with `yaml.CSafeLoader` instead of `yaml.safe_load`: on a 185-row journal one parse fell
  from a median 456 ms to 22 ms, and a turn end with a workflow active parses that journal four
  times. There is no fallback. Where PyYAML was built without the C parser, the read raises
  `JournalParserMissingError`, whose message names the journal, the PyYAML version, the Python and
  the command that reinstalls PyYAML from a wheel; it is looked up at the read, never at import, so
  the crash guard reports it. It is not the unreadable-journal error and is never caught as one, so
  no append renames a healthy journal aside. The four journal reads that caught every exception
  (`session_rows` in `render/summary/helpers.py`, the G0 branch of `record/agent-dispatch.py`, and
  the two reads in `prompt/style.py`) let this one error through and still catch the rest. The
  writer is unchanged, so no byte on disk changes, and so are the hooks' other YAML reads. The
  README's new Requirements section says what a session loses without the C parser.
- **A session's Question record is one `questions.jsonl` in its Session folder** (2026-10-07).
  Every answered `AskUserQuestion` is now one row of that file, whatever workflow the session is
  running: `record/askuserquestion.py` no longer files by workflow, and writes nothing into a
  workflow home or at the workspace root. `workflow`, `phase` and `protocol_dir` stay in the row
  whenever a workflow context exists, and the row's keys are unchanged. The hook takes the folder
  from the side-state package (`side_state(payload).session_folder()`, new), so
  `IVY_OBSERVABILITY_DIR`, the workspace root and the temp fallback are the store's to resolve:
  with no workspace root the row is now written in the temp fallback, where it used to be
  skipped. A payload that names no session writes no row and no journal pointer, and the line
  reads `[ivy-question] N question(s), M answer(s) NOT recorded (the hook input names no
  session)`; it used to keep the row with `"session_id": null`. The journal's
  `progress{kind: question_answered}` pointer keeps its payload and is written only when the row
  was: a failed write no longer leaves a pointer to nothing. `(no log dir)` and `; session not
  stamped (…)` are gone from the hook's lines. The record is written whatever
  `IVY_OBSERVABILITY_ENABLED` says, is bounded at 5 MiB × 5 generations as before, and lasts as
  long as its Session folder. The `askuserquestion-log.jsonl` files already on disk are the
  Question history: nothing reads, moves or deletes them, and a session started from an older
  copy of the plugin keeps appending to them until it ends. A `question_answered` entry
  journalled before this change resolves there, by `record_id`. Glossary: the **Question
  record** entry in `CONTEXT.md` now says a session has one in each of its Session folders.
- **A session's transient side-state is kept in its Session folder, and nothing removes it
  sooner** (2026-10-07). What a session's hooks keep between runs for their own later reading (a
  gate's verdicts so far, the dispatch registry, the line-dedup marks, the activity flag, the
  plan-approved watermark) moves from `<tempdir>/claude-ivy/<session id>/` to the top level of
  the session's Session folder, beside its records, and lasts exactly as long as that folder.
  The session's own end no longer removes it, and another session's start no longer removes it
  after six idle hours: `reap_own`, `reap_foreign` and the slot attribute `survives_session_end`
  are gone, and so are the side-state clauses of the two `[ivy-cleanup]` lines. A resumed launch
  therefore reads back what the earlier launch left. Two slots describe a launch's servers and
  start afresh at each new launch, the indexing gate's denial count and the MCP health strikes:
  the startup wait clears them as soon as the payload names the session, and its
  `[ivy-indexing]` line then carries `; cleared the previous launch's denial count and MCP health
  strikes`, naming only what was there. `IVY_SIDE_STATE_ROOT` is no longer read;
  `IVY_OBSERVABILITY_DIR` redirects records and transients alike. `signals.log`, the opt-in log
  of activity signals, is a record now and rotates at 5 MiB with five generations. One corner
  is refused, for a transient alone: with no override and no workspace root, a temp directory
  that is the working directory keeps no transient, and the store says so. Until now that case
  was not refused, and the store wrote into `<cwd>/claude-ivy`. **Nothing already on disk is
  moved or deleted**: a session launched before this change keeps the old directory for as long
  as it lives, and one resumed after it starts without its earlier transients.
- **A specialist returns to the loop instead of queueing the next workflow** (2026-10-07).
  The five ops-skills and their references no longer tell a specialist to append a
  `pending_dispatch` and wait for the next turn. A specialist clears its flag, ends on its
  terminal-state line, `[ivy-<workflow>] {phase} {verdict}.`, and names what should run next
  in the `next_dispatch_hint` of its reply; the loop dispatches in the same turn. A refiner's
  fix request rides its reply (the file, the line, the concrete change) and the builder's
  targeted-fix entry reads it from the dispatch prompt, so the `phase_hint` vocabulary is
  gone from the skills. A Knowledge Gate no longer pauses for the knowledge-capture vote: it
  appends one `decision` row, a candidate learning, and the work goes on. `verify` no longer
  stands for a workflow (it is `refine`), the text saying G2 and G3 do not fire outside a
  build is removed with the duty to re-run them, and the reviewer reads the G5 verdict where
  it used to dispatch the gate. A passing verify writes phase `"4"`. The journaling
  contract's terminal gate (section 5) has three steps and the line's format (section 8)
  carries no next-action sentence; the six agent files, the maintainer skill, five more
  rules, the skills README and the methodology walkthrough say the same. The plan gate still
  writes `pending_dispatch` and the orchestrator still consumes it.
  `tests/test_ops_skill_terminal_state.py` holds the skills and these texts to it.
- **The session summary is kept current at each turn end** (2026-10-07). `record/turn-end.py`,
  the Stop hook, now rewrites `session-summary.md` in the session's observability directory at
  each turn end of a session that touched Ivy, with a workflow or without one, and the SessionEnd
  hook writes it a last time. Every SessionEnd hook shares one short budget, and a cancelled exit
  could cut the summary hook before it wrote, so a session could end with no summary. The write
  is reported as the last clause of the turn-end line: `recorded session summary (N workflow
  section(s)) to <file>`, `session summary NOT written to <file>`, or `session summary: nothing
  to report, not written`. With Ivy activity and no workflow that line now starts `[ivy-session]
  activity recorded; no orchestrator workflow — skipping journal append; …` when a file was
  written or a write failed, and stays `[ivy-noop]` only when nothing was written. At a turn end
  the build's three `git` calls share one 2.5 s deadline; a build that runs out leaves the
  earlier file in place, and the clause names the cause. In the file, a workflow that has not
  ended reads `outcome: still active`, where it read `still active at session end`. A turn end
  of a session that touched Ivy takes longer by the time of the build, about one second on a
  workspace with three journals. Glossary: **Session summary** in `CONTEXT.md`.
- **The session-start sweep removes Session folders by size, never by age** (2026-10-07). A
  Session folder (`.observability/sessions/<id>/`, or under `IVY_OBSERVABILITY_DIR`) is no longer
  removed seven days after its last write. `workspace/detect.py` removes whole folders of other
  sessions only while the folders of one workspace root together exceed the **folder cap**, the
  least recently written first, and stops once the total is at or under it. It never removes
  the calling session's folder, one written in the last 24 hours, or one the `by-start/` index
  does not list; all three still count toward the total. A removal is permanent: the folder's
  logs, records and answered questions go with it. With the default cap nothing is removed
  until a root holds 10 GB, so folders older than a week now stay.
  - **The cap is the plugin option `session_folders_cap_gb`**: a number from 1 to 1000, in decimal
    gigabytes (1 GB = 1,000,000,000 bytes), default 10, fractions allowed. Its variable is
    `IVY_SESSION_FOLDERS_CAP_GB`, which decides before the stored option when it is set. A
    positive number outside the range moves to the nearest bound; zero, a negative or a
    non-number is ignored and the next source decides. Each is a `WARN:` on the session-start
    line, at every start while it holds. No value turns the sweep off.
  - **Each removal leaves a row** in `removals.jsonl` beside the folders: `ts`, `session_id`,
    `bytes`, `question_rows`, `removed_by`, `newest_entry`, `cap_bytes` and `total_before`. The
    file rotates at 5 MiB with five generations and is written whatever the observability switch
    says. A row that cannot be written does not hold the removal back, and the line names the
    folder.
  - **The statusline's per-session directories follow their session's folder**, where they kept
    seven days of their own. One goes in the pass that removes its folder, or once it is a day
    old when the root stamped in its file holds no folder for its session; one with no stamp
    goes after a day. Clearing at session end is unchanged.
  - **The `by-start/` link is written whatever the observability switch says**, because the
    servers' logs go into the session's folder whatever it says, and a folder with no link is
    never removed.
  - **When the root the sweep reads is not the root the session's records land under**, no
    folder is sized or removed, and a `WARN:` names both roots if the read root holds a folder.
  - **The `[ivy-cleanup]` clause** reads `Session folders <total>, folder cap <cap>: swept N
    Session folder(s) (<size>), M statusline session dir(s); recorded N removal(s) to <path>`,
    with `still over the cap: …` while the root stays over it. A sweep that removes nothing
    under the cap still says nothing.
  - A session launched from an older copy of the plugin keeps the seven-day rule for as long as
    it runs that copy.

  Glossary: **Sweep**, **Folder cap** and **Removal record** in `CONTEXT.md`. Decision record:
  `docs/adr/0006-session-folders-go-by-size-never-by-age.md`.
- **Phases are written as "0" to "7"** (2026-10-06). A phase value is the number of the last
  phase a specialist finished, written as a string, and the word labels are retired (`init`,
  `scoped`, `blueprint-done`, `preflight-done`, `diagnose`, `framed` and the rest). Each
  documented write in the six ops-skills keeps its place and takes the number of the phase
  section it closes; the opening write is `"0"` for every specialist and for the orchestrator.
  The hook `record/g1-blueprint-done.py` records G1 as owed on an accepted `set` with
  `workflow="build"` and `phase="2"`, the builder's write at the end of its blueprint phase. It
  keyed on the label `blueprint-done` and never read the workflow; its file name and its
  `trigger` value are unchanged. A workflow that has just started sits at `"0"` and is shown as
  that workflow: the PROJECT.md renderer read a flag at `"0"` as `mode: idle` and its validator
  refused any other mode there, so such a workflow was never offered for resume. "Idle implies
  phase 0" still holds. Nothing rewrites a label already in a live flag or a journal row, and a
  session still holding the old skill text owes no G1 for a `blueprint-done` write. The engine
  is unchanged: it stores any non-empty string and refuses a phase given as a number.
  `tests/test_documented_tool_params.py` holds every documented phase write to the numerals.
  Glossary: **Phase** in `CONTEXT.md`.
- **A launch leaves one log, in its session's own directory** (2026-10-06).
  `scripts/start-ivy-server.sh` keeps the lines it logs before it knows its session and writes
  them as the first lines of that session's `ivy-<mode>-<ts>-<pid>.log`; it no longer leaves a
  file holding only those lines in `${IVY_LSP_LOG_DIR:-/tmp}`. A launch whose session does not
  resolve writes one file there and hands the engine its path as `IVY_LSP_LOG_FILE`, so the
  server writes that file and opens none of its own. An `IVY_LSP_LOG_FILE` set in the launcher's
  environment names that one file, and receives nothing when a session resolves. A launcher that
  exits before its log is open still writes what it logged, to the same file. **A session started
  outside any workspace keeps one directory**: its hooks already file their records in
  `<tempdir>/ivy-observability/sessions/<id>/`, and the launcher now puts the server's logs there
  and hands the engine that root as `IVY_OBSERVABILITY_DIR` unless one is set, so the directory
  the session started in gains no `.observability/`.
- `hook-dedup.json`, `mcp-health-state.json`, `plan-approved-watermark.json`,
  `indexing-deny-count` and `inferred-protocol.json` moved from `.observability/sessions/<sid>/`
  to the transient root `<tempdir>/claude-ivy/<sid>/`.
- `lib/hook_utils/session.py` no longer imports `ivy_lsp`; the workspace session file is read
  locally with the same hash rule.
- `lib/gate_tally.py::pending_gate` takes the tallies it is given rather than reading storage
  of its own; its caller passes the `GATE_TALLY` slot's contents.
- **A session no longer deletes its own active-workflow flag** (ticket 18).
  `cleanup/stale-workflow.py` unlinked any flag older than 2 h with no ownership check at all, and
  a `--resume` **reuses** the session id — so a session resuming its own work past the window had
  its own flag deleted by its own hook and cold-started instead of warm-resuming. The clear now
  requires the flag to be stale **and not this session's own**; an owned stale flag takes the defer
  path and says the expiry was declined. A foreign stale flag still expires at 2 h, so the
  anti-zombie property `journaling-internals.md` §10.5 protects is intact for every other session.
  Absence of the `session_id` stamp reads as *not ours*, never as a match — the field is absent,
  never stale, in the window between the MCP tool's write and the stamping hook.
- **`mcp/indexing-ready.py`'s signal 2 now grades the offline index instead of noticing it**
  (ticket 11 R4). It was `any(manifest.json exists)` — bare existence, which certified readiness
  from an empty manifest, one left by a build that never finished, or one describing a tree edited
  out from under it. It now fires only on `fresh` or `stale_minor`, and grades the active group's
  protocol rather than any protocol at all. **This is a behaviour change, not only a bug fix:**
  signal 2 sits on a deny path, so an index that has drifted past the 10 % threshold no longer
  satisfies it and falls through to the other signals and then to the deny/degrade logic. The
  previous behaviour was not more permissive — it allowed calls against an index describing a tree
  that no longer existed.
- **The `STALENESS_RULE` iron law is now computed, not just recited.** The law — *a tool result for
  `F` is stale if `F`, or any file in its include closure, changed after the result's timestamp* —
  shipped as prose only, so nothing ever evaluated it and the model was asked to police itself. Two
  verdicts now appear on the SessionStart card, both graded `fresh | stale_minor | stale_major |
  absent` at the engine's own 10% threshold so a hook and `ivy_index(status=True)` cannot disagree
  about the same tree:
  - **Index freshness**, from `.ivy-index/manifest.json` — 1.9 ms over bgp's 50 files, no `ivy_lsp`
    import (the one this hook removed cost 7.6 s of a 10 s timeout). It also counts `.ivy` files on
    disk the manifest has never seen, which the engine's own check misses because it iterates the
    manifest: **apt has 30 such files and reports `fresh` today**.
  - **Result freshness**, from a new engine-written **fingerprint ledger** at
    `.ivy-index/result_fingerprints.jsonl`. A change to the verified file itself is always
    `stale_major`, whatever the closure ratio says — its verdict was proved about bytes that no
    longer exist.

  The line is labelled `Last tool result (engine ledger)` because it answers a *different question*
  from `Last verify:` beside it: what the engine last ran, versus what the workflow recorded in
  PROJECT.md. They disagree routinely — a verify outside an active workflow is journalled nowhere,
  so bgp's PROJECT.md reads `NOT_RUN` while the ledger holds real results — and the card reports
  both with their sources named rather than composing one from the other.

  Each of the card's four lines is now guarded separately: apt's PROJECT.md carries `phase: 0` and
  raises a schema error, which under the previous single guard also suppressed the index line that
  had a genuine `stale_minor` to report.
- **`teardown` in the wire-probe harness** — paths snapshotted before a run and restored after it,
  bytes *and* `mtime`, in a `finally` so a timeout still restores. It is what lets a case exercise a
  real tool on a real tracked target without the probe becoming the reason the tree changed.
- **Injection visibility — a user can now see what the hooks put in front of the model.** The two
  hook output channels never met: `systemMessage` reaches the terminal and never the model,
  `additionalContext` reaches the model and never the user, so the model's own briefing was invisible
  to the person supervising it. Landed in `lib/hook_utils/io.py::emit_hook_output`, so all 54
  injecting call sites inherit it without changing one of them:
  - a **per-line size suffix** — `[ivy-laws] … -> model 1.6 KB`, or `-> model DROPPED (<Event>)`;
  - a **per-session ledger** at `.observability/sessions/<sid>/injections.jsonl`, one row per
    injection, carrying `emitted` and `delivers_to`;
  - a **`WARN`** when an injection will not reach its intended reader, with different text for "this
    plugin's allowlist dropped it" and "the runtime rejects this event outright";
  - a **full mirror** behind `user_config.injection_mirror` → `IVY_INJECTION_MIRROR` (default off —
    `record/skill-invocation.py` injects up to 8 KB and would flood the scrollback);
  - **`/panther-ivy-plugin:injections`**, which renders the ledger via `scripts/render-injections.py`.

  `delivers_to` is an enum (`parent` / `continuation-main` / `continuation-subagent` / `none`), not a
  boolean: `SubagentStop` delivers only to the *ended subagent*, so "the runtime could have delivered
  this" would be a false reassurance about reaching the orchestrator. The ledger and the suffix are
  unconditional (the ledger honours `IVY_OBSERVABILITY_ENABLED`); only the mirror is switched.

- **BREAKING — one scope name across the ivy-tools MCP surface.** Five tools renamed parameters, a
  hard cutover with no aliases:

  | Tool | Was | Now |
  |---|---|---|
  | `ivy_coverage` | `relative_path` + `test_file` | `relative_path` only |
  | `ivy_visualize` | `view`, `test_file`, `file_path` | `mode`, `relative_path`, `action_file` |
  | `ivy_quality` | `file_path` | `relative_path` |
  | `ivy_extract_requirements` | `output` | `mode` (now a `Literal`) |
  | `ivy_workspace` | `target` | `group` **or** `relative_path` |

  `ivy_compile`'s `target` is unrelated and unchanged. `ivy_coverage.relative_path` is a superset of
  the two parameters it replaces: a directory scopes by prefix, a known test entry point scopes to
  its transitive include closure, anything else scopes to that one file. The old pair was documented
  as "`test_file` wins when both are set", which was true for only two of the four modes — `gaps`
  dropped `relative_path` and `diff` dropped `test_file`, both silently. `ivy_workspace` splits
  rather than merges because a `.endswith(".ivy")` sniff was deciding which of two meanings `target`
  had; passing both new parameters is now an explicit error.

  **Callers using an old name get no error.** The MCP layer drops unknown parameters silently and
  falls back to the default: asking `ivy_visualize` for the state machine under the retired `view`
  keyword returns the *dependencies* view instead of failing. Update call sites; do not rely on a
  crash to find them. `tests/test_documented_tool_params.py` finds them inside this plugin.
- **Workflow state model refactored (cluster 1 of the 2026-04-23 workflow audit follow-ups).** The `active-workflow` YAML schema drops `invocation_depth` and `caller`, reducing to three fields: `workflow`, `phase`, `started`. Workflow composition now rides on a new `pending_dispatch` journal event: a workflow that needs another workflow to run next appends `pending_dispatch(target_workflow=<next>, reason=<why>)` and clears its own flag; navigate's Phase 1 Step 2c consumes the event (same-turn when the harness routes in-line, next-turn otherwise), writes a paired `workflow_resumed` idempotency marker, and dispatches the target. `track-workflow-skill.py` simplifies to a single-branch overwrite pattern (same-workflow re-entry remains a no-op to preserve `started`). `WorkflowContext` drops the same fields; legacy `invocation_depth`/`caller` keys in older YAML are surfaced once as unknown-field WARNs and then ignored.
- Every workflow's "On Completion" prose is a single action: append an optional `pending_dispatch`, then clear the active-workflow flag. No more decrement/restore branches. Rule #37 ("every workflow returns to navigate on completion") is canonical and unqualified.
- `reflection-patterns` Pattern A (Reflection Gate) fires unconditionally. The "Skip check if `invocation_depth > 0`" step is removed — every workflow is a top-level frame from the state machine's perspective, so there is no sub-workflow to skip for.
- Triage gains a mode-based invocation split: `args="preflight"` runs Phase 1 read-only as a caller-inline health check (no state writes, no dispatch); `args="full-health-check"` runs the 9-step deep runbook; direct invocation runs the full Phase 1–3 cycle interactively. Navigate, verify, build, and review's preflight steps call `Skill(skill="panther-ivy-plugin:workflow-triage", args="preflight")` with no caller/depth bookkeeping.

  > **Names in the entries above are pre-rename and no longer resolve.** They are left as written because they describe what those changes did at the time, but do not copy a call site out of them: the mode-first rename that followed made `workflow-triage` → `triage-ops`, `verify` → `refine-ops` (split with `experiment-ops`), `build` → `scaffold-ops`, `review` → `review-ops`, and folded `navigate` into the `ivy` orchestrator. `reflection-patterns` no longer exists at all — the Reflection Gate is inlined into the ops-skills that use it. `track-workflow-skill.py` was removed (see the `.backup/2026-04-28/` line below), but its behaviour was later re-introduced as `hooks/scripts/record/skill-invocation.py`, so read that file rather than assuming the capability went with the name. Current names: `skills/README.md`.

### Removed
- **The server launcher's `IVY_LSP_WORKSPACE` export** (2026-10-11). `start-ivy-server.sh` hands
  its server the detected root as `IVY_WORKSPACE_ROOT` alone; no engine has read the old name since
  the engine's workspace root took one name. A server already running keeps the variable it
  inherited until its next start, which is harmless because nothing reads it.
- **The parameter card's hint for a retired parameter name** (2026-10-08). An ivy-tools call that
  carries `target` or `protocol` on `ivy_workspace`, `target` on `ivy_verify`, or `payload` on
  `ivy_workflow_state` still gets the `[ivy-params]` card, which names the dropped key and lists
  the declared parameters; it no longer adds a `<key>= -> use <declared>` line for these four. The
  table behind it goes from `lib/hook_utils/tool_params.py`. A near-miss by spelling still gets
  its suggestion, and the hook still warns and never denies.
- **SessionEnd no longer removes a session's statusline files** (2026-10-08). They are kept with
  the Session folder, like the session's side-state, and `cleanup/ivy-lsp.py`'s line no longer
  carries `N statusline overlay dir(s) removed` or `; statusline session file removed`.
  `statusline_cache.clear_session_overlays` and `clear_session_file` are gone. A new launch still
  clears the session file's server sections at the startup wait's first look.
- **`PANTHER_IVY_STATUSLINE_SESSION_PATH` and `PANTHER_IVY_STATUSLINE_OVERLAY_PATH`** (2026-10-08).
  A test redirects `IVY_OBSERVABILITY_DIR` instead; `PANTHER_IVY_STATUSLINE_CACHE_ROOT` and
  `PANTHER_IVY_STATUSLINE_CACHE_PATH` stay for the group files.
- **The cold-start "Which mode?" menu** (2026-10-07). The loop classifies a request from what the
  user typed, so a menu of three modes asked for what it already decides. The cold form of the
  block says how to begin.
- **The `-latest.log` links** (2026-10-06). The launcher no longer writes `ivy-lsp-latest.log`,
  `ivy-lsp-lsp-latest.log` or `ivy-mcp-latest.log`, and `cleanup/stale-pids.py` no longer unlinks
  them; `IVY_LSP_LOG_PATH` and `IVY_MCP_LOG_PATH`, which moved the swept paths, are read by
  nothing. A link named whichever server started last on the machine, so it could be another
  session's; a session's logs are found in its own directory. A link already on disk is left
  alone, and a session running an older copy of the plugin keeps writing them until it ends.
- `_session_activity_path`, `_hook_dedup_cache_path`, `get_mcp_health_state_path`,
  `read/write_mcp_health_state`, `get_plan_approved_watermark_path`, `resolve_sessions_dir`,
  `gate_tally`'s storage functions (`open_gate`, `record_verdict`, `read_tally`, `clear_gate`),
  `log_event._maybe_rotate`, `_retire_legacy_deny_counter`.

### Fixed
- **The index freshness verdict's walk has a budget** (2026-10-11).
  `lib/freshness.py::index_freshness` decides whether a protocol's `.ivy-index/` still
  describes the tree, and counted the `.ivy` files on disk its manifest never saw with an
  unbounded walk, inside three hooks that cannot report their own timeout: the SessionStart
  card, the ivy-tools readiness gate and the drift advisory before `ivy_verify` and
  `ivy_compile`. It now takes them from `walk_ivy_files`, the walker `count_ivy_files` also
  counts over, and stops after `INDEX_WALK_BUDGET_S`, 1 s. A walk cut short decides nothing
  it has not proved: a `stale_major` its partial count already reached stands, with its
  unindexed count marked `+`; anything gentler grades `absent` with a detail, which the card
  prints as `Index: undecided -- <detail>.` and the readiness gate refuses. By the walker's
  rule a `.ivy` file under a dot-directory or `__pycache__` no longer counts as one the index
  missed, as the engine's own source walks skip dot-directories; on the PANTHER tree there is
  no such file. The wire case `card-index-dot-directory-rule` checks the line the card
  delivers.
- **A wire-probe case refused before launch exits 2, VOID** (2026-10-11).
  `scripts/probe/wire-probe.py` refuses a case it cannot run before it starts a
  session: a missing or invalid case file, a malformed `expect` or `setup`, a tree
  copy it cannot make, an ARM line without its `arm` block. Its docstring promises
  exit 2 for such a run, which says nothing about the plugin, but each refusal exited
  1, the FAIL code, because Python exits 1 for a `SystemExit` that carries text. The
  command line now turns a `VOID:` refusal into exit 2 with the same text on stderr.
  Usage errors, every verdict and an error raised mid-run keep their codes.
- **The session-start card's model count has a budget** (2026-10-10). The SessionStart card
  counted every `.ivy` file under `protocol-testing/` with an unbounded walk, inside a hook
  registered for 10 s that cannot report its own timeout, so a large or network-backed tree
  could cost the whole card. It now counts with `lib/freshness.py::count_ivy_files`, the
  walk the startup wait's `(N .ivy files)` suffix already used, moved there from that hook:
  it stops after 0.25 s, and a walk cut short reads `Models: N+ .ivy files`, a lower bound.
  By the same rule a `.ivy` file under a dot-directory or `__pycache__` is not counted, and
  no symlinked directory is descended; on the PANTHER tree both rules count the same files.
  The wire case `card-ivy-count-rule` checks the count the card delivers.
- **The unfinished-run notice warns when its de-duplication fails, and lets a broken import
  crash** (2026-10-10). `lib/hook_utils/unfinished.py::model_notice` caught every exception
  around its lazy import of `io.py` and gave no notice; it now catches `ImportError` alone, so
  any other failure there reaches the crash guard and is recorded as a crash. When its
  once-per-session de-duplication fails, the notice is still told, as before, and the run's user
  line now carries `[ivy-hook] model_notice: the notice's de-duplication failed (<Type>: <exc>);
  told anyway`. Both handlers leave the silent-handler test's `WAITING` set.
- **A verdict tool's failure is journalled in that tool's own words, and the six parsed tools are
  one list** (2026-10-09). `record/workflow-error.py` journalled a failed `ivy_iut_test` run, and
  every `ivy_verify` or `ivy_compile` FAIL on the shape the runtime delivers, as `MCP tool returned
  failure: <detail>`, the pattern a tool that broke gets, and filed a FAIL whose detail mentioned a
  timeout as `Operation timed out`. A verdict tool's FAIL now reads `<phrase>: <detail>`
  (`verification failed`, `compilation failed`, `the run failed against the implementation`, the
  verdict line's own words); the outcome contract's ERROR, a result from a server that predates
  the contract and a key/value tool's failure keep `MCP tool returned failure`. The six tools the
  two PostToolUse result hooks parse are now one list, `PARSED_TOOLS` in
  `lib/hook_utils/parsed_tools.py`, which `render/tool-result.py` and `record/workflow-error.py`
  both read.
- **A Language Server Serena starts imports Ivy from the source tree, and refuses Ivy work on a
  copy** (2026-10-09). `scripts/start-serena.sh` named no Ivy tree, so its `ivy_lsp` child imported
  the copy of Ivy installed in panther-serena's environment, which cannot load the BGP and apt
  models (its `network_implementation` takes one parameter fewer than they pass). It now puts the
  workspace's panther_ivy directory on `PYTHONPATH`, behind the engine's entry and in front of
  site-packages, and exports `IVY_LSP_REFUSE_ON_MISMATCH=1`, so a child that still imports a copy
  refuses Ivy work instead of answering from it. The entry is added by one function in
  `scripts/workspace-common.sh`, `prepend_panther_ivy_to_pythonpath`, which `start-ivy-server.sh`
  calls too; it never writes an empty entry. `start-ivy-server.sh`'s own line wrote one whenever no
  `PYTHONPATH` came in, which put the server's working directory on its search path. The engine's
  install check now judges a process against the `ivy/` package directory itself, so the copy reads
  as a mismatch (the `ivy_install` entry in `skills/ivy-toolkit/references/tool-catalog.md` says
  where the root lies). The launch harness of `tests/test_performance_profile.py` moved to
  `tests/_launchers.py`; pinned by `tests/test_launcher_ivy_tree_path.py`.
  `start-serena.sh`'s last entry, Serena's own source, no longer leaves an empty one behind it either.
- **A whole-isolate `ivy_verify` verdict line names the isolate the run evaluated** (2026-10-09).
  `ivy_verify(isolate="this")` that passed reached the model as `PASS: * (…)`, and `*` is the
  journal's spelling of "no single isolate". The outcome contract leaves `subject` off a
  completed PASS or FAIL on purpose, since the evaluated isolates are in `evidence.subjects`; the
  result reader now takes the isolate from there when `checks` evidence names exactly one. It
  never takes it from the call's `isolate=`, and a load failure's evidence, which names files,
  never labels the line. A run that names no isolate and checks several still reads `*`.
- **The bar's `lsp` segment reads this Claude Code process's own Language Server, after a `/clear`
  and with Serena on** (2026-10-09). A `/clear` starts a new session in the same process, and the
  Language Server keeps logging into the earlier session's folder, so the bar read `not started`
  over a running server; with Serena on, it read Serena's Language Server instead. The `.lsp.json`
  launcher now leaves `<runtime dir>/ivy-lsp-<workspace hash>-<Claude Code pid>.pointer`, naming
  its log and the start of Claude Code's record of its parent, and every reader of `lsp` trusts
  its own parent's pointer while that record carries the same start. With no trusted pointer only
  a log the launcher wrote in this session's folder counts; a Language Server Serena started is no
  `lsp` evidence, so Signal 1 does not fire on it and `lsp` reads `not started`. `lsp` is now also
  refreshed at every prompt and turn end, and `cleanup/stale-pids.py` removes the pointers no
  reader can trust any more. The sentence that a `/clear` can keep the id is gone from the docs.
- **A server launched under an id read from the shared hint file neither ends nor can be ended by
  the session that id names** (2026-10-09). With no session variable and no record of its parent,
  `scripts/start-ivy-server.sh` takes its id from `/tmp/ivy-session-<hash>.id`, which names the last
  session to start in the workspace. With that id as its PID tag, the restart kill ended that
  session's live server, and that session's own restart (for `mcp`, its SessionEnd cleanup too)
  could end this one. Such a launch now tags its PID file and heartbeat `unknown`, so it ends no
  older server, as a launch with no id already did, and logs one line naming the borrowed id. The
  id still names its log folder, whose readers already refuse a borrowed id.
- **The delivery table records three more events as measured, and a SubagentStart injection as
  delivered to the subagent it starts** (2026-10-08). `_RUNTIME_DELIVERY` in
  `lib/hook_utils/io.py` gains `PermissionRequest`, `PreCompact` and `SessionEnd`, each an explicit
  `none`: on the wire the runtime refuses the `additionalContext` envelope on all three, and the
  entry now tells that measurement apart from an event nobody has measured, which still reads
  `none` by default. `SubagentStart` reads `subagent` instead of `parent`: its context reaches the
  started subagent's first turn and never the model that dispatched it, so its injection-ledger
  rows no longer claim a delivery to the parent. The `/injections` report reads the same (it
  shows the target only on a dropped row), and the `formatting-card` wire-probe case now also
  checks the ledger row.
- **A recorded `mcp` `down` stays until there is evidence of life** (2026-10-08). After this
  session's MCP server died and its relaunch failed, the bar read `mcp:?` from the third
  ivy-tools call on, for a server that stayed dead: `mcp/health.py`, finding neither a PID file
  nor a port file, wrote `unknown` over the `down` it had recorded, and the statusline showed a
  cached `down` only beside a dead PID file. That branch now writes nothing over a `down`, under
  the cache lock, so the record keeps its `last_error` and its time, and the line ends
  `mcp left down (no evidence of life since it was recorded)`; the model's hint for a PID file
  whose liveness `ps` could not read says the same. The statusline shows a cached `down` with no
  PID file of this session's as `down ⚠`. A live server of this session's, the heal once a
  server newer than the record is alive, a new launch or the session's end still clears it. Any
  other record is still written `unknown`, a PID file whose liveness cannot be determined still
  renders `?`, and the breaker counts and resets as before.
- **The loop reads this session's id through the plugin's one resolver, from its own environment
  alone** (2026-10-07). The orchestrator skill told the loop to read `IVY_SESSION_ID` from
  `os.environ` in a `python3` child of the Bash tool, where that name is never set. So in every
  session the loop skipped its owed-gate read and its knowledge-capture read and said that owed
  gates were not read. It now calls `lib.hook_utils.session.session_id_from_own_environment()`,
  which asks the resolver and keeps the answer only when `IVY_SESSION_ID`, `CLAUDE_SESSION_ID` or
  `CLAUDE_CODE_SESSION_ID` in that process's environment supplied it. Any other source is refused
  and named: the workspace's session file names whichever session started last, which can be a
  peer. The two skip lines are reworded to carry the refused source, `[ivy-loop] owed-gate drain
  skipped: this session's id did not come from its own environment (source: <source>), …` and
  the `G6 skipped` line in the same words. With the read working the loop fans out one owed gate
  per turn, oldest first; a typed `/ivy status` lists the owed gates and fans out none. The triage
  skill's log check takes the id from the same call, in place of a shell expansion that had an
  order of its own. When it cannot name this session's log directory it reads no log, and a folder
  with no Language Server log is a warning that says what it does not show, no longer a failed
  step: a server started before a `/clear` keeps logging under the earlier session's folder. The
  runbook's log step uses the directory the check printed. The resolver, its written order and
  every hook are unchanged.
- **Every `Agent` call leaves a dispatch-registry entry, and the list of three agent names is
  gone** (2026-10-07). A start and a stop carry one value: the type for a call made without a
  name, the label for one made under a name. The dispatch hook filed an entry only for a named
  call, and the classifier knew `Explore`, `general-purpose` and `Plan` from a hand-kept list, so
  any other type dispatched without a name (`claude`, `claude-code-guide`, a fork) drew
  `[ivy-journal] ERROR no dispatch-registry entry …` at its start and the matching `WARN` at its
  stop. The hook now files the type under the label, when the call has one, and under the type
  itself, and the list is deleted: the three names resolve through their entries like any other
  type. A value that holds a colon is another plugin's type by its shape, because a label cannot
  hold one; it files nothing and needs no entry. A call that names no type is the default agent:
  it is filed as `general-purpose`, and its dispatch no longer draws `WARN: [ivy-dispatch] no
  agent identity on PreToolUse`. The loud line now means one thing: no dispatch of this session
  filed the value. Nothing removes an entry, so for a given type the line fires only when no
  dispatch of the session has filed that type yet. A label spelled exactly like a bare type
  shares that type's entry, and the later dispatch wins. The return-shape no-op names a type
  found under its own name once, without "dispatched as". The wire-probe case
  `agent-outside-the-roster` expects the plain no-ops for an unnamed `claude`, and a second case,
  `agent-kinds-leave-entries`, reads three unnamed dispatches in one session: one of Claude
  Code's own types, another plugin's, and a call that names no type.
- **The annotation hook asks the shared classifier what an agent is** (2026-10-07). At the return
  of an `Agent` call, `render/workflow-aware-annotation.py` kept its own copy of the six specialist
  names and took only a type that began with `panther-ivy-plugin:` for one of the plugin's agents.
  The shared classifier (`lib.hook_utils.classify_type`) holds the one roster and reads a roster
  name with or without that prefix, so the two could disagree. The hook now asks the classifier,
  and its two private names, `_SPECIALIST_AGENTS` and `_PLUGIN_AGENT_PREFIX`, are gone. For a type
  that carries the prefix, for any other agent and for a call that names no type, nothing changes.
  A roster name written without the prefix is now read as the plugin's: a specialist marks session
  activity, and a specialist, a critic or the read-back auditor gets the `[ivy-state]` line where
  it got the no-op "non-plugin agent dispatch (…)". No such call has been recorded, so the cases
  are in `tests/test_post_write_workflow_aware.py`.
- **The session-start card lists the workspace's own groups** (2026-10-07). With no workspace
  set, the card ended on a list written in the hook, "Available: quic, apt, apt_quic, minip, bgp,
  coap, scaffolds", whatever workspace it had detected; `apt_quic` is not a group the PANTHER
  workspace file defines. The card now reads the names from the detected workspace's
  `.ivyworkspace` file and lists them in the file's order, so in PANTHER it ends "Available: quic,
  apt, minip, bgp, coap, scaffolds." Where the file is absent, does not parse, defines no group,
  or holds a name that is empty or carries whitespace or a control character, the card names none
  and says "List this workspace's groups with `ivy_workspace(action="list")`." The file's loader
  moved from `workspace/scope.py` to `lib/workspace_root.py` as `load_ivyworkspace`, so the card
  and the scope hook read the file through one function. `tests/test_card_workspace_groups.py`
  holds the cases, among them that no string the hook holds names a group; the wire-probe case
  `card-workspace-groups` reads the sentence in a workspace that defines two made-up groups.
- **The session primer names no workspace group** (2026-10-07). The overview every session
  receives at start listed seven groups, "quic, apt, apt_quic, minip, bgp, coap, scaffolds". The
  primer is a constant, so it cannot know the workspace at hand, and `apt_quic` is not a group
  the PANTHER workspace file defines. Its Workspace paragraph now says "List this workspace's
  groups with `ivy_workspace(action="list")`." and names none. Two tests in
  `tests/test_iron_law_card_parity.py` pin the sentence: it carries the call and enumerates
  nothing.
- **A dispatch of an agent that is not the plugin's no longer draws a warning or an error**
  (2026-10-06). Three hook scripts decide what kind of agent an event is about, and they now ask
  one resolver in `lib/hook_utils/agent_identity.py`. A type of another plugin, or one of Claude
  Code's own, dispatched through the `Agent` tool is a **non-plugin agent** by rule: it no longer
  draws `WARN: [ivy-dispatch] unrecognized agent_type=…`, at its dispatch or at the stop of a
  dispatch made under a name. An agent the Workflow tool starts no longer draws
  `[ivy-journal] ERROR … contract NOT injected` at its start, nor a registry-miss `WARN` at its
  stop. One line stays loud and says only what the event shows: `[ivy-journal] ERROR no
  dispatch-registry entry for agent_type='<value>'; if it is a specialist dispatched by name, it
  started without its contract`, with the matching `WARN` at the stop. It fires for a bare value
  that no dispatch of the session filed. The return-shape no-op names the value it is about, and the stop that
  carries no agent type says only that. The lines say "non-plugin agent" where they said "generic
  agent". Glossary: **Non-plugin agent** in `CONTEXT.md`.
- **The last four ambient-session writers follow the payload-session rule** (hook-review map
  ticket 47, 2026-09-29, applying ticket 44's rule as 46 extended it). Each took its session from
  `resolve_session_id`, which falls through a payload naming none (absent, `""`, `"None"`,
  `"null"`, `"unknown"`) to `IVY_SESSION_ID` or the workspace session file — a peer's id — and
  the side-state store keys every slot that way, so each fix is a guard at the caller on
  `payload_session_id`. **Flag stamp**: `record/workflow-session.py` ended the peer's flag in
  every other home with `workflow_ended {superseded}` and stamped the new flag with the peer's
  id; a sessionless `set` now stamps nothing and supersedes nothing, `[ivy-noop] the hook input
  names no session — <workflow> in <home> left unstamped; nothing superseded`. **Summary**:
  `render/summary/main.py` read the peer's journal rows as activity and wrote the peer's
  `SESSION_SUMMARY`; it now stops with `[ivy-noop] the hook input names no session — no summary
  written`, replacing the old `session unknown` branch. **Prompt**: `prompt/style.py` could
  delete the peer's in-flight `GATE_TALLY` and composed the peer's overlay; it now stops with
  `[ivy-noop] the hook input names no session — no fan-out discarded, no overlay composed`.
  **Questions**: `record/askuserquestion.py` stamped the peer's id into the JSONL record, and its
  workflow lookup kept a literal `"unknown"` as an id; it now computes the payload's session once,
  keeps the record with `"session_id": null` (the user's ruling), and its line — recorded or
  FAILED — gains `; session not stamped (the hook input names no session)`. `_build_record` takes
  `session_id` in place of `hook_input`. The unreachable sessionless guards in `turn-end.py`'s
  `_record_g6` and `unfinished.py`'s `turn_clean` are kept and commented.
  `tests/test_hook_utils.py::test_fail_closed_when_session_id_unknown` is retired: it patched
  `resolve_session_id`, which no longer decides fail-closed, and ticket 46's
  `test_an_ambient_session_is_not_this_runs` pins the payload side. Two citations of
  `journaling-contract.md` §11 now name `journaling-internals.md`.
- **The remaining per-session side-state follows the payload-session rule** (hook-review map
  ticket 46, 2026-09-29, applying ticket 44's rule to the sites 44 left). A hook run reads and
  writes per-session state under the session its payload names, or not at all; a payload naming
  none (absent, `""`, `"None"`, `"null"`, `"unknown"`) used to fall through to `IVY_SESSION_ID` or
  the workspace session file and so touched another session's state. **Activity flag**:
  `mark_session_activity` returns whether the flag is set and writes nothing for a sessionless
  payload; `is_session_active` answers False for one. `record/skill-invocation.py` and
  `mcp/activity.py` report that return instead of the store's key, so a sessionless call reads
  `activity not recorded (the hook input names no session)`, not `recorded`. **Stop**:
  `record/turn-end.py` stops with `[ivy-noop] the hook input names no session — skipping summary`
  before the activity check, and matches flags by `payload_session_id` — a literal `"unknown"`
  closed out a flag stamped `unknown` as this turn's. **Dedupe slots**: `emit_dedup`'s `HOOK_DEDUP`
  and `unfinished.model_notice`'s `CRASH_NOTICED` write nothing for a sessionless payload and emit
  every time. **Statusline overlay**: the `.ivy` branch of `render/workflow-aware-annotation.py`
  takes the shared cache for `"unknown"` instead of creating `sessions/unknown/overlay.json`; its
  module docstring no longer says the in-workflow branch "exits silently". `turn_clean`'s
  unreachable `record is None` branch, which returned a silent clean verdict, now raises into its
  `except` arm and reads `clean unknown: RuntimeError: the outcome record resolved no path`. `tests/test_gates_registry.py` builds its subprocess env per call
  with the per-test `IVY_OBSERVABILITY_DIR` / `IVY_SIDE_STATE_ROOT` redirects, which its
  import-time env lacked (three `run-gate.py` rows reached the live record on 2026-09-29).
- **Gate fan-out rulings** (hook-review map ticket 42, 2026-09-23, landing ticket 27's R2–R8). **The critic count moved to `PostToolUse:Agent` (R2)**: `record/return-shape.py` gains
  `--event PostToolUse` and `--event PostToolUseFailure` on matcher `Agent`, and each return names
  its own gate by the dispatch `description`; `lib/gate_tally.pending_gate` is gone with no shim.
  On SubagentStop, which carries no description, a return was attributed to "the one open gate",
  so two open gates, or one stalled gate, silenced the tally for the rest of the session.
  SubagentStop's critic branch is now a noop; the §6.1 and §6.3 read-backs are unchanged. **An
  unreadable reply votes ABSTAIN (R4, R8)**: no `VERDICT_*` token, an empty reply, a result that is
  not `completed`, or an errored critic is tallied as `UNREADABLE`, journalled as
  `return_shape_violation`, and counted as ABSTAIN, so a fan-out always closes on its third return;
  `tally` keeps `UNREADABLE` literally, and an ABSTAIN decided with one carries
  `abstain_reason: unreadable_reply`. Until then a prose reply was never tallied and its gate
  stalled at two of three with no `gate_verdict` (probe `gate-fanout-unreadable-RED2-e94f204`).
  **The `[ivy-gate]` line reaches the model (R6)**: it is emitted as `systemMessage` and
  `additionalContext`, and `skills/ivy/SKILL.md` routes on it instead of aggregating by hand —
  hand aggregation is the fallback for a third return that brought no line. **Abandoned fan-outs
  are discarded (R5)**: `prompt/style.py` deletes every tally short of three at the next user
  prompt, writes no verdict, and tells the user and the model `[ivy-gate] <G> fan-out abandoned
  (<k> of 3 returned); tally discarded, gate still owed`; no age guard, because a prompt queued
  while critics run fired only after all of them returned (one headless measurement). **An unknown
  plugin agent gets an ERROR, not the critic stub (R3)**: `journaling/contract-inject.py` emits
  `[ivy-journal] ERROR: unknown panther-ivy-plugin agent <name>; contract NOT injected` and injects
  nothing, and a roster test holds `agents/*.md` equal to the three registries. Gate critics are no
  longer retried one at a time (a retry would be a fourth vote). Rules, `SKILL.md`,
  `parallel-dispatch.md`, the auditor agent and `CONTEXT.md` (R7's three new terms: gate fan-out,
  unreadable reply, abandoned fan-out) are updated with dated corrections; hooks count 58 / 42.
- **Lint, drift, pretooluse and gate-handler defects** (hook-review ticket 30, 2026-09-22; each
  site RED-first). `posttooluse/lint/python-format.py` runs ruff **once** (`--fix --output-format
  concise`, 10 s inside its 15 s registration, pinned to `hooks.json` by a test): two 10 s spawns
  could overrun and be SIGTERMed with nothing emitted. "N issues auto-fixed" is ruff's own applied
  count, not the pre-pass estimate (which counted unsafe fixes and missed fix-created findings); a
  rewrite ruff did not count is still reported, and a file with findings left is no longer called
  "clean". Its scope fallback also catches `RuntimeError`/`ValueError` (a looping plugin root
  crashed it). `posttooluse/lint/ivy.py` strips strings and comments in one pass, so `"#"` no
  longer yields a false `Unbalanced braces`; an empty file is still checked for its header; a file
  it cannot read marks no session activity. `pretooluse/drift-advisory.py` grades the protocol of
  the call's `relative_path` (the active group only when the call names no file), grades before
  taking the slot lock, and touches no side-state when nothing is stale.
  `posttooluse/drift/ivy-edit.py` locates `protocol-testing/` on the path as named before resolving
  symlinks. `pretooluse/block-direct-ivy.py` counts a tool only in command position (quoted text,
  arguments, comments and heredoc bodies no longer draw the suggestion table) and records on the
  outcome row when a tool was merely named. `posttooluse/gates/gate_handlers.py` prints the
  `tool_input_digest` its G0b ABSTAIN routing asks for, numbers the G2/G3 steps without a gap,
  orders G0b's journal timestamps as instants and names an unreadable one instead of crashing.
  Two sites changed no code: G2 and G3 can never both be owed by one file (their predicates are
  exact complements, now pinned by a test), and G5's dispatch measured 0.14–0.18 s against a
  full-size journal inside its 15 s registration.
  Probe cases: `drift-surfaces` extended; `python-format-budget`, `g0b-digest` and
  `block-direct-ivy-quoted` added.
- **The hooks read the build state from the file the engine writes** (hook-review ticket 41's
  ruling, landed by ticket 43, 2026-09-22). `lib/workflow_state/context.py` named
  `scaffold-state.yaml`, a file nothing in production writes: the engine's `set_build` writes
  `build-state.yaml`, and the hooks' own writer `set_scaffold_state` has no production caller. So
  from 2026-05-01 six readers read nothing. `posttooluse/gates/gate_handlers.py` lost G2's `layer`
  and G2/G3/G5's `methodology`, and G2/G3 fell back to the directory name for `protocol`.
  `record/workflow-error.py` lost G4's `protocol` and `methodology`. `render/summary/` lost the
  layer table and the decisions check. Every `gate_dispatched` row since then carries no `layer`
  and no `methodology`, and G2's directive said "Layer: unknown". The constant is now
  `_BUILD_STATE_FILE = "build-state.yaml"`, value and identifier. ADR 0001 made *build* the
  workflow's current name, so the hooks adopt the engine's filename: no engine change, no file move.
  `scripts/migrate-build-state.sh` is deleted without being run, because it would have moved the
  engine's live file out from under it. Every live mention of the filename follows: rules, READMEs,
  skills, critic prompts, styles, test fixtures. Function and module names (`get_scaffold_state*`,
  `scaffold.py`, `scaffold-ops`) and the workflow value `scaffold` wait for workflow-navigation's
  rename, and dated records stay as written. `tests/test_build_state_filename_parity.py` pins the
  hook constant to the engine's by reading the engine source, and checks that a bgp-shaped
  `build-state.yaml` gives G2 its layer and G4 its methodology. Glossary term *Build state* in
  `CONTEXT.md`. Wire-probed by `scripts/probe/cases/build-state-layer.json`. This also makes one
  failure reachable: the engine's non-atomic `set_build` write can now be read mid-write, and a torn
  read degrades to `None` plus one warning through `get_scaffold_state_safe`.
- The critic tally could lose a verdict under parallel SubagentStop and then never close
  the gate; it is locked, then migrated to the `GATE_TALLY` slot.
- `hook-dedup`, the indexing deny counter, drift-advisory's announced map and the MCP
  circuit breaker were unlocked read-modify-writes; each decision now runs under its slot's lock.
- Per-session state is reaped: the owning session removes its directory at SessionEnd,
  and SessionStart sweeps foreign directories older than six hours. The reaper two docs
  described (`_reap_stale_deny_counters`) had never existed.
- **Cluster 3 (bundled):** `build` workflow gains a Phase 0 plan-mode preamble matching verify's and review's treatment. Build no longer attempts to scaffold or compile `.ivy` files when plan mode is active; instead it routes to Plan-Author drafting with a `plan_approved` handoff.
- **Cluster 4 (bundled):** verify Phase 5 IUT testing now runs unconditionally on Phase 4 PASS. The pre-existing `invocation_depth > 0` skip guard — which had caused IUT testing to be silently bypassed in `build → verify` chains — is deleted. Any verify run reaching Phase 4 PASS proceeds through Phase 5.
- **Cluster 2/5 (bundled):** every workflow's "On Completion" prose is now one line; navigate's orphaned "Task 3" and "defined later in this skill" anchor references are replaced with explicit section-heading links; the `"navigate/init"` shorthand string in the Phase 1 Step 1 note is rewritten to the explicit `workflow="workflow-navigate", phase="init"` pair.

### Migration notes
- `set_active_workflow()` no longer accepts `invocation_depth` or `caller` keyword arguments. Callers that passed them hit `TypeError`; they should drop the arguments.
- A stored `active-workflow` YAML file from a prior session that still contains `invocation_depth` and `caller` is tolerated: the unknown keys are dropped with a one-shot WARN on `sys.stderr`. No migration script is required.
- `pending_dispatch` TTL: pending-dispatch entries older than the 2-hour staleness threshold (the same threshold as `active-workflow`) are ignored by navigate's Phase 1 Step 2c. A stalled chain left over from a prior session is not resumed silently.

## [0.11.0] — 2026-04-28 — Orchestrator refactor (approach E)

### Added
- `skills/ivy/` orchestrator skill (single entry point).
- 6 workflow ops-skills (`triage-ops`, `scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`, `meta-self-mod-ops`).
- 6 workflow specialist agents (`ivy-{triage,builder,refiner,experimenter,reviewer,meta}-agent`).
- 3 gate-critic agents (`g-plan-critic`, `g-fidelity-critic`, `g-knowledge-critic`).
- `scripts/migrate-active-workflow.sh` one-shot YAML schema migration.
- `systemMessage` output key on every kept hook with non-trivial output (Phase D table).

### Changed
- 7 `knowledge-*` skills renamed to bare names (`ivy-toolkit`, `ivy-syntax`, etc.) and restructured to thin SKILL.md (≤80 LOC) + on-demand references/.
- Hook footprint slimmed from 34 to 28 scripts.
- Rewrote directives in 4 gate-firing scripts (dropped reflection-patterns reference, renamed workflow filter).
- `check-workspace-scope.py` deny message uses `ivy_workspace` MCP tool.
- `inject-using-plugin.sh` primer points at `panther-ivy-plugin:ivy` orchestrator.
- 5 of 13 `.claude/rules/` rewritten (iron-laws, gap-markers, output-style, postuse-hook-ordering, skill-conventions).

### Removed
- `routing-rules.json` (programmatic dispatch deprecated; orchestrator description owns activation).
- 6 hook scripts (`compose-style`, `route-user-prompt`, `track-workflow-skill`, `auto-load-skill-references`, `interaction-checkpoint`, `tip-shown`) → `.backup/2026-04-28/`.
- 5 commands (`nct-check`, `nct-compile`, `nct-learn`, `nct-model-info`, `nct-observability`).
- 3 output styles (`ivy-default`, `ivy-audit`, output-styles/README.md).
- 11 deprecated skills (`workflow-*`, `cross-cutting-*`, `meta-using-panther-ivy-plugin`, `meta-plugin-self-mod`) → `.backup/2026-04-28/skills/`.
- 4 deprecated specialist agents (`spec-analyst`, `model-reviewer`, `traceability-agent`, `plugin-conventions-reviewer`) → `.backup/2026-04-28/agents/`.

### Migration notes
- Run `scripts/migrate-active-workflow.sh <protocol-testing-root>` once to rewrite `.panther-ivy/active-workflow` files from `workflow: workflow-verify` schema to `workflow: verify`.
- Workspace scope via `ivy_workspace(action='set'|'clear', group='<name>')` MCP tool, not slash commands. [This release shipped that parameter as `target=`; it was renamed and split in the Unreleased scope-name consolidation below.] Workflow tracking via `ivy_workflow_state(action='set', workflow='<name>', phase='<phase>', protocol='<name>')` MCP tool (separate from `ivy_workspace`).
- Stale `panther-ivy-plugin 2/` duplicate tree left untouched per the standing memory rule on backup retention.

## [0.10.0] — 2026-04-21

### Removed
- `ivy-lsp` plugin entry. The Ivy LSP is already declared in this plugin's own `.lsp.json`; the duplicate entry was incomplete (no `plugin.json`, missing launcher `lsp-start.sh`) and has been dropped from `marketplace.json`.
- `session-retrospective` skill. Its behavior is merged into `knowledge-capture`, which is now user-invocable.

### Changed
- `knowledge-capture` is now user-invocable and covers both session learning capture and skill/reference auditing. All existing workflow phases and `/nct-learn` continue to load this skill unchanged.
- Workflow-state lookups in hook scripts now use the new `WorkflowContext.current()` classmethod on `hooks/scripts/workflow_state.py`. The underlying primitives (`find_protocol_dir`, `get_active_workflow`) are unchanged. Note: `current()` returns `None` when the active-workflow YAML is missing the required `workflow` or `phase` keys, even if `find_protocol_dir` resolves — this protects callers from partial/corrupt state files. Unknown YAML keys are silently dropped so schema additions don't crash the dataclass.
- Plugin version is now declared only in `.claude-plugin/plugin.json`. The marketplace entry no longer sets a `version` field, per the Claude Code plugin docs' recommendation to avoid silent drift.

### Not addressed
- Known reliability issues flagged in `REVIEW.md` (shell quoting in `scripts/workspace-common.sh`, `cleanup-ivy-lsp.sh` session-isolation bug, 8 failing tests, wider skill audit) remain open. They will be handled in a follow-up reliability-hardening release.
