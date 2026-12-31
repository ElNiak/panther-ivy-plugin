---
paths:
  - "hooks/hooks.json"
  - "hooks/scripts/posttooluse/**"
  - "hooks/scripts/record/**"
  - "hooks/scripts/render/**"
  - "hooks/scripts/statusline/**"
---

# PostToolUse Hooks Are Order-Independent

Claude Code fires the hooks matching one event **in parallel**; the order they
happen to appear in `hooks.json` is not a scheduling guarantee. A hook that
depends on another PostToolUse hook's output for the same event is a defect,
not a documented ordering to preserve — fix it by moving the shared state
through the journal (`append_journal_event`, which is `flock`'d — see
`.claude/rules/journaling-contract.md` §4.2) or an atomic file write, never by
reordering `hooks.json` entries.

One pair below does share a file within a single event, and it is worth being
precise about why that is still safe. On `mcp__.*ivy_workflow_state`,
`record/workflow-session.py` **writes** `.panther-ivy/active-workflow` (stamping
`session_id`, per `journaling-contract.md` §4.3) while `render/project-md.py`
**reads** the same file to derive PROJECT.md's `mode`/`phase`. They fire in
parallel, so the read may land before or after the write — and both orders are
fine, because the stamp changes no field PROJECT.md derives. `statusline/sync.py`
reads the same file on the same event too, and for it the stamp *is* an input;
its entry below says why both orders still mirror the same flag.

What would *not* be fine is a non-atomic write: `open(path, "w")` truncates
before the bytes land, so a read inside that window returns an empty file, and
PROJECT.md renders `mode: idle` while a workflow is active — which makes the next
session's Phase 1 scan cold-start instead of warm-resume. Every writer of that
file therefore goes through `lib/workflow_state/schema.py::dump_yaml_atomic`
(temp file plus `os.replace`), and `tests/test_workflow_session_stamp.py` pins it
by asserting the inode changes. **This is the ordering-independence rule's real
content: not that hooks never touch shared state, but that they reach it through
a write that has no observable intermediate state.**

Otherwise, no hook below depends on another's output within the same PostToolUse
event — each resolves its home for itself (a writer through
`WorkflowContext.current(protocol, session_id)`: the tool call's protocol, else the flag the
payload's session owns; a render hook through `WorkflowContext.visible(session_id)`; never the
workspace's `active_group` or the edited file's path — journal map ticket 16) or reads its own
tool-specific input, independently. `posttooluse/gates/gate_handlers.py`'s
G5 predicate is a pure function of `tool_response` alone; the two journal
writers in this cluster (`record/workflow-error.py` and the gate
dispatchers) both go through the `flock`'d `append_journal_event`, so a
concurrent append from either never corrupts the other's write. What
follows is a reference to what each PostToolUse consumer matches and does,
not a sequence.

## The PostToolUse consumers

- `record/workflow-session.py` (matcher: `mcp__.*ivy_workflow_state`) — on
  `action="set"` only, stamps the calling session's id onto
  `.panther-ivy/active-workflow` so session-scoped consumers (the style overlay)
  do not read a peer session's workflow. Writes through `dump_yaml_atomic`; never
  exits non-zero. The id is the payload's alone (`payload_session_id`): a payload
  that names no session stamps nothing, supersedes no flag in another home, and
  says so — `[ivy-noop] the hook input names no session — <workflow> in <home>
  left unstamped; nothing superseded` (hook-review ticket 47, 2026-09-29). Until
  then the id came through the ambient chain, so such a `set` ended the flags of
  whichever peer `IVY_SESSION_ID` or the workspace session file named, and
  stamped the new flag with that peer's id.
- `record/phase-gates.py` (matcher: `mcp__.*ivy_workflow_state`) — on an
  `action="set"` that the engine accepted (the reply header's `**Success**: true`) and that
  ends the builder's blueprint (`build`, `"2"`), triage's diagnosis (`triage`, `"2"`) or its
  repair (`triage`, `"3"`), appends `gate_dispatched` for g1, g7 or g8 to the home the call
  named, `journal_destination(tool_input.protocol, session_id)`, unless this
  session already has that gate unpaired there: g1 of any age, g7 or g8 of the last two
  hours. It is registered on PostToolUseFailure too,
  where a failed triage `"2"` owes g7 and nothing else is recorded. It depends on nothing its three siblings on this matcher write:
  the flag stamp, the engine-row stamp and PROJECT.md are all irrelevant to it, and
  `record/journal-stamp.py`'s rewrite of the same journal and this append both take
  `journal_lock`. Hook-review ticket 33.
- `record/clear-held-claims.py` (matcher: `mcp__.*ivy_workflow_state`) — on
  every `action="clear"`, whatever the engine answered, names the ticket claims
  this session still holds in any home, with the calls that release or close
  each, so the model can settle them before its turn ends. It reads ticket
  files only (`lib/workflow_state/held_claims.py`), takes no lock (every record
  write is an atomic replace), writes nothing and depends on no sibling on this
  matcher: the engine's clear has written the flag and journal before any of
  them runs, and the claims it reads are not touched by a clear.
- `record/typed-twin.py` (matcher: `mcp__.*ivy_workflow_state`) — on an
  `append_journal` of a `classification` row the engine accepted (the reply
  header's `**Success**`), ends this session's `CLASSIFICATION_OWED` slot under
  the side-state store's lock and, on the turn's first row of a specialist
  route, shows the `[ivy-twin]` line (Workflow Navigation Landing 39). It reads
  its own `tool_input` and `tool_response`, the slot, and this session's selected
  workspace (`session_selection`, written by the session's MCP server and
  `workspace/change-notify.py` on an `ivy_workspace` call, never on this event),
  and depends on no sibling here: `record/journal-stamp.py` stamps the same row
  in parallel, and the twin reads none of what it writes. The next PreToolUse
  of the turn reads the slot, after every PostToolUse hook of this call.
- `statusline/sync.py` (matcher: `mcp__.*ivy_workflow_state`; also registered on
  SessionStart, and since Statusline Repair ticket 53 on UserPromptSubmit and Stop,
  where it refreshes the `model` and `claim` Session sections and heals `mcp` instead of mirroring the workflow)
  — mirrors the outstanding workflow into the statusline cache's
  `workflow` section and says so on an `[ivy-statusline]` line. It reads the
  `.panther-ivy/active-workflow` flag that `record/workflow-session.py` stamps on
  this same event, in parallel, and **the order between the two no longer
  matters** (hook-review ticket 44): on a `set` it mirrors the home
  `tool_input.protocol` names whenever that flag is unstamped or carries this
  session's id. Read before the stamp, the flag is unstamped (the engine drops
  `session_id` on every `set`); read after, it is this session's — either way the
  same home, and `dump_yaml_atomic` means it never reads a torn file. A peer's
  stamp there means the engine refused the `set`, and the hook falls back to this
  session's own flag, then the active group's, then the only one. Until then it
  keyed on "this session's own flag" alone, so running first mirrored a peer's
  workflow or none.
- `render/workflow-aware-annotation.py` (matcher: `Write|Edit|Agent`) — for a
  plugin `Agent` dispatch it emits an `[ivy-state]` line naming the agent (with
  a hint to invoke the orchestrator first when no workflow is active) and flips
  the session-activity flag for a specialist; for a specialist a second line
  names the skills its agent file's `skills:` list preloads, read from that file. It writes **no statusline
  section** there: the `active_agent` write had no reader and was deleted by
  hook-review ticket 39 (R6). For `.ivy` writes outside an active
  workflow it surfaces an orientation hint suggesting `review` or
  `ivy_diagnostics(mode="structural")`. On every `.ivy` write, inside a workflow
  or not, it records `test_file` in the session's current-test file, and its
  `systemMessage` is the T1 line naming what it just wrote,
  `[ivy-state] recorded test_file <basename> to <path>`
  (hook-review ticket 31, 2026-09-22; inside a workflow it was an `[ivy-noop]`
  until then, a write calling itself a no-op). When the payload names no session
  -- `session_id` omitted or one of the absent values such as `"unknown"` -- it
  records nothing and the line says
  `test_file <basename> not recorded (the hook input names no session)`.
- `statusline/claim.py` (matcher: `Write|Edit`; also registered on SessionStart) —
  acts only when `tool_input.file_path` is a ticket of this session's tracker,
  `.scratch/<map>/issues/<digits>-<slug>.md` under the nearest directory above
  the payload's `cwd` that holds a map. Any other file is one `[ivy-noop]`,
  decided from the path's text. It re-reads the ticket headers and writes the
  `claim` Session section of this session's file when the value changed, and it
  reads its own payload's `tool_response` (the lines the edit's patch adds) to
  say when the edit wrote a `Claimed:` line without the session's id. It depends
  on no other hook's output on this event: it reads ticket files and its own
  session file, writes under the session file's lock through an atomic replace,
  and reads no journal and no active-workflow flag.
- `record/journal-stamp.py` (matcher: `mcp__.*ivy_workflow_state`, and the
  six-tool `ivy_(verify|…)` family) — fills this session's id into the rows and
  the record the engine's call just wrote, which the engine leaves `null`. On a
  record act it stamps the record's `null` session fields carrying the act's
  `at` under the home's record lock, then the named journal rows under
  `journal_lock`, then, after a claim, release or close, the `claim` Session
  section of this session's file (source `record`) and of the session whose
  claim the act ended. It depends on no other hook's output on this event: the
  record and the rows are the engine's, keyed by what the tool response names,
  and the session files are written under their own lock through an atomic
  replace. `record/phase-gates.py`'s append to the same journal and this
  rewrite both take `journal_lock`, so either order leaves both.
- `posttooluse/lint/ivy.py` (matcher: `Write|Edit`) — marks the session active
  for a readable `.ivy` file. In a subagent (the payload carries an `agent_id`)
  it runs three structural checks (`#lang` header, balanced braces, non-empty)
  on the edited file (the header and native-block rules follow the engine's
  structural lint) and emits a short pass/fail summary; in the main session,
  which receives the Language Server's diagnostics, it emits one `[ivy-noop]`
  line and runs no check. A file it cannot read is reported in both. Fast (~100 ms).
- `posttooluse/gates/run-gate.py --id g2,g3` (matcher: `Edit|Write|NotebookEdit`)
  — adversarial G2 / G3 critics dispatched
  through the parametric runner against the registry in
  `posttooluse/gates/registry.py`. The per-gate `dispatch_g{2,3}` handlers (in
  `posttooluse/gates/gate_handlers.py`) read the runner's
  `WorkflowContext.current(protocol, session_id)` and
  `build-state.yaml`, append a `gate_dispatched` journal event, and emit a
  directive that tells the writer the gate is owed and who fans it out.
- `posttooluse/gates/run-gate.py --id g5` (matcher:
  `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test`) — fires only
  after IUT runs; dispatched through the same parametric runner. The
  `dispatch_g5` handler emits the G5 trace-analysis directive and
  appends a `gate_dispatched` journal event.
- `record/workflow-error.py` and `render/tool-result.py` (matcher:
  `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_(verify|compile|diagnostics|coverage|iut_test|quality|assumptions|manifest)`
  — anchored on the server because Serena also exposes `ivy_diagnostics`) —
  record-workflow-error appends `error` journal events on failure patterns
  and, after `ivy_verify`, emits the G4 verification-gate dispatch directive
  with a `PASS`/`FAIL`/`UNKNOWN` status hint. render-tool-result adds no data
  — the server's result has already reached the model — only a one-line,
  workflow-neutral verdict (`ivy_verify`/`ivy_compile`/`ivy_iut_test`) or a one-line
  digest of the result's key/value pairs
  (`ivy_coverage`/`ivy_diagnostics`/`ivy_quality`/`ivy_assumptions`/`ivy_manifest`).
  Both read the result through `lib/hook_utils/rendered_result.py`, which
  reads the reply header the runtime delivers: ivy-lsp sends no
  `structuredContent` on stdio, so the hook receives the reply's markdown,
  which opens with the header. Claude Code delivers a reply's
  `structuredContent` in place of its text when both are present, which is
  why stdio carries none. A reply that opens with no header reads UNKNOWN.
- `record/skill-invocation.py` (matcher: `Skill`) — for plugin skills
  (`panther-ivy-plugin:*`), flips the session-activity flag (side-state slot
  `SESSION_ACTIVITY`, cited by the T1 clause on its `[ivy-skill]` line) and
  auto-loads `references/*.md` into `additionalContext` (capped at 8000
  chars). For `panther-ivy-plugin:ivy` loaded in the main thread it also
  records the orchestrator's entry, the side-state slot
  `ORCHESTRATOR_ENTERED` (Workflow Navigation Landing 34), which the
  prompt line and the backstop read on later events, never on this one.
  That load inlines no references since Workflow Navigation Landing 36: it
  sends the load line in their place, unless the payload's `permission_mode`
  is `plan` or the side-state slot `PLUGIN_COMMAND_TURN` is set, which it
  reads; `prompt/orchestrator-entry.py` writes that slot at UserPromptSubmit,
  an earlier event, so no sibling on this event is read. It writes **no statusline section**: its `active_skill` write went
  to the shared cache, where nothing read it, and hook-review ticket 39 (R6)
  deleted it. For non-plugin skills emits the `[ivy-skill]` status line only.
  **Writes no journal event** — its `progress{kind: "skill_invoked"}` append was
  removed in 2026-09-10 with 0 occurrences in 1,603 journal lines.
- `observability/observe.py --event PostToolUse` (matcher:
  `mcp__.*|Bash|Write|Edit|Agent|Skill`) — captures the structured event into the
  JSONL observability log. Runs alongside everything else, not "last".

**State read by each script:**

| Script | Reads | Writes |
|---|---|---|
| `render/workflow-aware-annotation.py` | `WorkflowContext.visible(session_id)` (this session's flag, else the only flag there is, else none), `tool_input.file_path` or `subagent_type`/`prompt`, and for a specialist the `skills:` frontmatter of `agents/<agent>.md` under the plugin root | on a `.ivy` write, the `test_file` section of the session's entry for its group in its current-test file, through its `Statusline` handle (nothing when the payload names no session -- `session_id` omitted or one of the absent values such as `"unknown"`); on a specialist `Agent` dispatch, the session-activity flag and no statusline section; orientation hint via `additional_context` |
| `posttooluse/lint/ivy.py` | edited file, the payload's `agent_id` | the session-activity flag; in a subagent, `additional_context` with finding bullets and an `[ivy-lint]` summary in `system_message`; in the main session, an `[ivy-noop]` line; for an unreadable file, the `Could not read file` finding in both |
| `statusline/claim.py` | `tool_input.file_path`, the payload's `cwd` and `session_id`, `tool_response.structuredPatch` (else `tool_input.new_string` or `content`), the ticket headers under the tracker root, the plugin option `enable_ticket_claim` | the `claim` Session section of this session's file through `lib/ticket_claim.py`, only when it changed, removed when the session holds no ticket; the claim-line notice via `additional_context` |
| `record/journal-stamp.py` | the payload's `session_id`, `tool_use_id`, `transcript_path` and `agent_id`; `tool_input.protocol` and `state.by`; the reply header's `**Act**`, `**Record id**`, `**Ticket id**`, `**At**`, `**Protocol dir**`/`**Journal protocol dir**` and `**Journal event ids**` lines; the record file; for a determination the transcript's tail, `.claude-plugin/plugin.json` and `git` on the plugin root | the record's `null` session fields carrying `at`, under the record lock; the named journal rows' `session_id`, under `journal_lock`; the `claim` Session section of this session's file and of a former holder's, through `lib/ticket_claim.py`, source `record` |
| `posttooluse/gates/run-gate.py --id g0b\|g2\|g3\|g5` (logic in `posttooluse/gates/gate_handlers.py`) | per-gate inputs: G2/G3 read `tool_input.file_path` (the row's `artifact`, never its address) + `WorkflowContext.current(None, session_id)` (the flag this session owns) + `build-state.yaml`; G5 reads the run artifacts from the reply header in `tool_response` (`**Output dir**`, `**Verdict**`, `**Test**`, `**IUT**`, `**Protocol**`, `**Experiment summary**`, `**Preserved**`) + `journal_destination(tool_input.protocol, session_id)` + active-workflow state + `build-state.yaml`; G0b reads `tool_input.file_path` or `tool_input.command` + journal entries (most recent `plan_approved` + any `gate_dispatched`/`gate_verdict` for `g0b`) for the F-C1/F-C2/F-C3 timestamp-pairing rule (no plan-mode check; orphan re-fires after 2h) | `gate_dispatched` journal event; per-gate dispatch directive via `additional_context` |
| `record/workflow-error.py` | `tool_response` (unwrapped; its reply header, whose `**Detail**` states the summary on a typical failure, and the body's `### Error Summary` only when one is printed: the engine prints it only when no other field states the summary), `WorkflowContext.current(tool_input.protocol, session_id)`, `build-state.yaml` | `error` journal entry on pattern match; `gate_dispatched` journal entry after `ivy_verify`; G4 dispatch directive via `additional_context` |
| `record/phase-gates.py` | `tool_input.action`/`phase`/`protocol`/`workflow`, `tool_response` (unwrapped; the reply header's `**Success**`), `journal_destination(tool_input.protocol, session_id)`, the home's journal (every row, for `owed_gates(…, session_id=…)`, with `window_hours=None` for g1 and the two-hour window for g7 and g8), `build-state.yaml` (`methodology`) | `gate_dispatched{gate: g1\|g7\|g8}` journal event, or nothing on any `[ivy-noop]` path |
| `record/clear-held-claims.py` | `tool_input.action`, the payload's `session_id`, every home's `.panther-ivy/tickets/<id>.yaml` (id-shaped names only) | nothing; the held claims and the calls that settle them via `additional_context` |
| `record/typed-twin.py` | `tool_input` (`action`, `event_type`, `state`), `tool_response` (unwrapped; the reply header's `**Success**`), the payload's `session_id`, the side-state slot `CLASSIFICATION_OWED`, this session's selection (`session_selection`) | the slot `CLASSIFICATION_OWED`, deleted; the `[ivy-twin]` line via `system_message` alone |
| `record/skill-invocation.py` | `tool_input.skill`, the payload's `agent_id` and `permission_mode`, `${CLAUDE_PLUGIN_ROOT}/skills/<name>/references/*.md` and `commands/<name>.md`, the side-state slot `PLUGIN_COMMAND_TURN` (`panther-ivy-plugin:ivy` in the main thread only) | the session-activity flag (plugin skills only); the orchestrator's entry, `ORCHESTRATOR_ENTERED` (`panther-ivy-plugin:ivy` in the main thread only); references payload via `additional_context`, or for `panther-ivy-plugin:ivy` in the main thread the load line in its place (Workflow Navigation Landing 36). No statusline section (hook-review ticket 39, R6), no journal write. |

**Adding new hooks.** Register the new entry under the matcher(s) it needs;
position in `hooks.json` has no runtime effect. If the new hook needs
another hook's output to do its job, that is the defect this file warns
about — route the shared value through the journal or an atomic file
instead of depending on firing order.

When debugging hook execution, query the JSONL observability log via
`ivy_workflow_state(action="get_journal")` or read the raw PostToolUse
stream directly. `lib/log_event.py` writes it to
`hook-events.jsonl` inside the directory `resolve_log_dir(<session id>)`
returns, checked in this order:
`$IVY_OBSERVABILITY_DIR/sessions/<session uuid>/` when that override is
set; otherwise `<workspace root>/.observability/sessions/<session uuid>/`;
otherwise `$TMPDIR/ivy-observability-<user id>/sessions/<session uuid>/` when
no workspace root resolves, or when a link that the repository holds, or of
which git gave no answer, leads
`.observability` out of the workspace, or
`<Claude Code config dir>/panther-ivy-plugin/observability/sessions/<session uuid>/`
when another user holds that name in the temp folder.
