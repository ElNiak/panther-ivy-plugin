# panther-ivy-plugin — Ivy Formal Protocol Testing

> **Developer reference.** This README is for contributors reading the source; it is not auto-loaded by Claude Code. Runtime content lives in `skills/*/SKILL.md`, `.claude-plugin/plugin.json`, and `.claude/rules/*.md` — all auto-discovered. The agent-facing "Specification Engineer" framing lives canonically in `skills/ivy/SKILL.md` (the orchestrator skill).

Provides Ivy LSP (diagnostics, navigation), MCP tools (verification, compilation, analysis), specialist agents, gate-critic agents, and skills.

## Requirements

The hooks need a PyYAML built with its C parser (libyaml); the PyPI wheels include it. Where it is missing, every hook that reads or appends to a workflow journal stops with an error naming the cause and the fix. A session that touched Ivy then records no turn end and no Session summary, and while a workflow is active no hook writes a journal row, no style overlay is composed and PROJECT.md is not regenerated. Hooks that touch no journal, and the ivy-tools server's own journal writes, keep working.

Developing the plugin's hooks also needs `pyflakes` (`pip install pyflakes`): the SessionStart tree check requires it, and reports the hooks tree BROKEN when it is absent rather than checking less.

## Developing the plugin in a shared checkout

**Sessions run a snapshot of the plugin (maintainers only).** Start sessions with
`scripts/launch/ivy-claude [claude args]` from this directory, run by path, instead of
`claude --plugin-dir <live plugin dir>`. It exports the committed `HEAD` into
`<PANTHER root>/.plugin-snapshots/<sha>/` and runs the session from there, so a peer's half-finished
edit never reaches it. A session that lands hook changes uses `IVY_PLUGIN_LIVE=1 …/ivy-claude`. The
`[ivy-workspace]` card's `Plugin:` line says which one a session runs. It needs no shell
configuration, and an installed plugin never uses it. Never run `git clean -fdx` at the PANTHER
worktree root, because running sessions execute those snapshots. See
[ADR 0004](../../docs/adr/0004-sessions-run-a-pinned-session-snapshot.md).

**Engine code reaches a server only once it is committed (maintainers only).** With a local engine
tree, each server the plugin starts exports that tree's current commit to
`<PANTHER root>/.engine-snapshots/<sha>/` and runs the export for its whole life, so a peer's
uncommitted engine edit never reaches it. Commit an engine change, then restart the server (`/mcp`
for the MCP server, a fresh session for the Language Server). A session that lands engine code and
must run its own uncommitted edits starts with `IVY_ENGINE_LIVE=1`. Each server's log names the
commit it runs. The same rule about `git clean -fdx` holds: running servers execute those
snapshots. See [ADR 0008](../../docs/adr/0008-each-server-runs-an-engine-snapshot.md).

## Components

Counts below are computed by `scripts/inventory_counts.py`. Update the script's output and this table together when components change.

| Component | Count | Description | Details |
|-----------|-------|-------------|---------|
| Agents | 10 (7 specialist + 3 critic) | Specialists (`ivy-builder`, `ivy-experimenter`, `ivy-meta`, `ivy-refiner`, `ivy-reviewer`, `ivy-triage`) handle workflow execution, and `ivy-readback-auditor` renders blind read-backs of tagged assertions; critics (`g-plan`, `g-fidelity`, `g-knowledge`) run adversarial-vote gates | [agents/](agents/) |
| Commands | 6 (shortcuts) | `/nct-health` (9-step diagnostic runbook), `/nct-iut-test` (IUT experiment via PANTHER), `/set-workspace` and `/clear-workspace` (verification scope), `/injections` (what the hooks put in front of the model), `/hook-outcomes` (how every hook run ended, and how long each takes) | [commands/](commands/) |
| Skills | 15 (1 orchestrator + 6 ops + 8 knowledge) | Orchestrator (`ivy`) routes intent; ops skills (`scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`, `triage-ops`, `meta-self-mod-ops`) own workflow procedures; knowledge skills (`methodology`, `specification-patterns`, `propagation-patterns`, `ivy-syntax`, `ivy-toolkit`, `verification-failures`, `apt-attack-patterns`, `reference-drift`) provide domain references | [skills/](skills/) |
| Hooks | 73 commands / 48 matchers across 13 events | PreToolUse, PostToolUse, PostToolUseFailure, SessionStart/End, Stop, SubagentStart/Stop, PreCompact, UserPromptSubmit, UserPromptExpansion, Notification, PermissionRequest | [hooks/](hooks/) |
| Rules | 13 | Auto-loaded `.claude/rules/` files (iron-laws, agent-dispatch, journaling-contract, journaling-writers, journaling-internals, gate-verdicts, plan-mode, output-style, mcp-tool-reliability, postuse-hook-ordering, gap-markers, skill-conventions, orchestrator-entry) | [.claude/rules/](.claude/rules/) |

The output style, `output-styles/ivy-guided.md`, shapes the main conversation (see Style System below).

## Tooling Architecture

The plugin relies on one MCP server plus native LSP support:

| Component | Role | Capabilities | Source |
|-----------|------|--------------|--------|
| **Native Ivy LSP** | Language intelligence for `.ivy` files | Diagnostics, go-to-definition, find-references, hover | [ivy-lsp](https://github.com/ElNiak/ivy-lsp) (configured via `.lsp.json`) |
| **ivy-tools MCP** | Verification, analysis, and visualization | `ivy_verify`, `ivy_compile`, `ivy_model_info`, `ivy_diagnostics`, `ivy_coverage`, `ivy_rfc`, `ivy_visualize`, `ivy_quality`, `ivy_patterns` | [ivy-lsp](https://github.com/ElNiak/ivy-lsp) (configured via `.mcp.json`) |
| **Claude's native tools** | Code navigation and editing | `Read`, `Edit`, `Write`, `Grep`, `Glob`, `Bash` | Built into Claude Code |

A **PreToolUse hook** (`hooks/scripts/pretooluse/block-direct-ivy.py`) intercepts Bash tool calls and warns about direct invocations of `ivy_check`, `ivyc`, `ivy_show`, and `ivy_to_cpp`, suggesting the corresponding MCP tool. This encourages all Ivy operations to go through the MCP server for consistent behavior and structured output.

A **PostToolUse hook** (`hooks/scripts/posttooluse/lint/ivy.py`) runs fast structural checks on `.ivy` files a subagent writes or edits, reporting missing `#lang` headers or unbalanced braces to that subagent, which receives no Language Server diagnostics for its own edits. The main session gets the Language Server's diagnostics instead.

A **SessionStart hook** (`hooks/scripts/workspace/detect.py`) detects the Ivy workspace root and injects context for Claude, including the path to protocol models and MCP server scope.

## Workflow Routing

Runtime routing lives in the orchestrator skill at `skills/ivy/SKILL.md`. The orchestrator is the entry point for every request made in prose or as `/ivy`: a session loads it first, and it routes to one of the six specialist agents (builder, refiner, experimenter, reviewer, triage, meta) or reads its own `references/` for knowledge questions. The shortcut commands below run without it. Activation is driven by the orchestrator's description matching the user's request.

### Routing Rules
1. If a workflow is already active (check `<protocol-directory>/.panther-ivy/active-workflow`), stay in it unless the user explicitly asks to switch.
2. Direct tool requests ("call ivy_verify on X") use shortcut commands, not workflows.
3. Learning questions ("how does NCT work?") are answered using loaded knowledge skills, no workflow activation.
4. Every workflow returns to the orchestrator on completion.

## G6 UX cost

The G6 knowledge-capture gate dispatches inline on **cold-start-eligible session-resume turns** after Ivy activity. Dispatch cost: 3 Sonnet-tier critics × ~90s wall-clock = ~90s blocking before Phase 1.5 yields control.

PROJECT.md warm-resume turns and turns that dispatch after a SOUND plan gate do **NOT** pay this cost — G6 sits after both branches and only fires when Phase 1.5 would otherwise drop to cold-start.

Knowledge capture can be turned off: set the `enable_knowledge_capture` plugin option to off, or set `IVY_DISPATCH_G6` to an off spelling (`0`, `false`, `no`, `off`) in the environment Claude Code starts from. The Stop hook `record/turn-end.py` reads the switch at each turn end, where the record would be written. While it is off the hook writes no `gate_dispatched{gate=g6}`, so nothing new is owed, and its `[ivy-session]` line ends `G6: off by <the name that says off>; nothing recorded`. Off stops new records only: a record this session already owes is still drained once, and candidates seen while off are offered again once the gate is back on, for as long as they stay in the journal's last 200 rows. A change to the option applies from the next session start.

## State Management

Read `.panther-ivy/active-workflow` on every turn to know your current workflow phase.

**Active-workflow flag** (`<protocol-dir>/.panther-ivy/active-workflow`):
```yaml
workflow: refine
phase: "2"
started: "2026-04-28T14:30:00Z"
```

**Build-state file** (`<protocol-dir>/.panther-ivy/build-state.yaml`): Multi-session build progress. Written by the builder agent at Phase 2. Read by the orchestrator for warm session resume.

**Workflow composition:** Workflows compose through the orchestrator (`skills/ivy/SKILL.md`), not via a caller chain. When a workflow needs another workflow to run next (e.g., build → refine after Phase 4), its specialist clears its own active-workflow flag and names the next step in its reply's `next_dispatch_hint`; the orchestrator reads the reply and dispatches the next specialist in the same turn.

## Tool Rules — CRITICAL

**CLI commands with MCP equivalents** — a PreToolUse hook warns when these are used directly. Prefer MCP tools for structured output:

| Warned CLI | Required MCP Tool | Purpose |
|---|---|---|
| `ivy_check` | `ivy_verify` | Formal verification (isolates, invariants, safety) |
| `ivyc` | `ivy_compile` | Compile test executable (`target=test`) |
| `ivy_show` | `ivy_model_info` | Model introspection (types, relations, actions) |
| `ivy_to_cpp` | `ivy_compile` | C++ code generation |

**Verification & compilation**: ivy_verify, ivy_compile, ivy_model_info
**Analysis & diagnostics**: ivy_diagnostics (modes: structural/full/dashboard), ivy_analysis (modes: includes/scope)
**Workflow & workspace**: ivy_workspace, ivy_workflow_state, ivy_status (modes: health/capabilities), ivy_index
**Coverage & traceability**: ivy_coverage (stats/gaps/matrix), ivy_extract_requirements, ivy_manifest
**RFC lookup**: ivy_rfc (mode: get/search/section)
**Visualization**: ivy_visualize (views: dependencies/state_machine/layers/summary/requirements)
**Quality & patterns**: ivy_quality, ivy_patterns (modes: analyze/validate/compare/check/scaffold)
**Propagation**: ivy_propagation (modes: variants/serdes/impact)
**Testing**: ivy_iut_test

For parameters, timeouts, error handling, and rendering details, see the **ivy-toolkit** skill.

**LSP policy (scoped access):** Do not call the `LSP` tool directly for everyday navigation — use `Read`/`Grep`/`Glob` and MCP tools (`ivy_model_info`, `ivy_diagnostics`). Direct LSP calls (`hover`, `goToDefinition`, `findReferences`, `documentSymbol`) are permitted when dispatched by workflow skills. See the `ivy-toolkit` skill for invocation patterns.

**Note**: The LSP server pushes structural diagnostics on file edits. The PostToolUse hook runs `ivy_diagnostics(mode="structural")` automatically after `.ivy` file writes.

**Claude native tools**: `Read`/`Grep`/`Glob` for navigation, `Edit`/`Write` for modification.

### Available Workflows

The orchestrator (`skills/ivy/SKILL.md`) routes natural-language requests and `/ivy` forms to one of six specialist agents, each preloaded with its matching ops-skill:

| Specialist agent | Ops-skill | Purpose |
|---|---|---|
| `ivy-builder-agent` | `scaffold-ops` | Construct or extend protocol models (NCT/NACT/NSCT) |
| `ivy-refiner-agent` | `refine-ops` | Run `ivy_verify` / `ivy_compile`, dispatch G4 inline, diagnose counterexamples, drive Phase 7 fix loop |
| `ivy-experimenter-agent` | `experiment-ops` | Configure + run IUT experiments, dispatch G5 inline, apply 9-step trace analysis |
| `ivy-reviewer-agent` | `review-ops` | RFC coverage audit, quality scoring, traceability |
| `ivy-triage-agent` | `triage-ops` | MCP/LSP/Serena health repair, 9-step diagnostic runbook |
| `ivy-meta-agent` | `meta-self-mod-ops` | Plugin source modifications (skills, agents, hooks, rules, commands) |

### Shortcut Commands

These commands run on their own, without the orchestrator's routing:

- `/nct-iut-test <protocol> <test> <iut>` — runs an IUT test via `panther run`
- `/nct-health` — 9-step MCP/LSP diagnostic runbook
- `/set-workspace [<target>] [<roles>]` — scope verification, diagnostics and coverage to one protocol workspace; with no arguments, reports the current scope and available groups
- `/clear-workspace` — remove that restriction and return to full scope

### Internal Components

**Specialist agents** (dispatched by the orchestrator) — see the Available Workflows table above.

**Gate-critic agents** (dispatched at adversarial quality gates, not user-facing):
`g-plan-critic`, `g-fidelity-critic`, `g-knowledge-critic`.

**Knowledge skills** (loaded by workflows, not user-facing):
`verification-failures`, `specification-patterns`, `propagation-patterns`, `apt-attack-patterns`, `ivy-syntax`, `ivy-toolkit`, `methodology`.

Knowledge capture (review session learnings, audit plugin skills/references) is now handled by the orchestrator's G6 Knowledge Gate (see `skills/ivy/SKILL.md`), which dispatches `g-knowledge-critic`. There is no separate user-invocable knowledge-capture skill.

## Workspace Awareness

The plugin supports active workspace scoping to prevent cross-protocol collisions in Ivy formal models.

### Management

Workspace management is exclusively via the `ivy_workspace` MCP tool (the table below documents its actions). The previous `/set-workspace` and `/clear-workspace` slash commands were removed in Phase E of the orchestrator refactor; use the MCP tool instead.

### How It Works
- **Edit isolation**: When a workspace is active, writes to `.ivy` files outside the active protocol are **blocked** by a PreToolUse hook
- **Include resolution**: The LSP resolver only searches within active layers + stdlib (`ivy/include/1.7`)
- **Auto-restore**: Previous session's workspace is restored on session start with a notice
- **Auto-detection**: Per-protocol `.ivyworkspace` markers auto-scope when opening protocol files
- **Progressive narrowing**: Without explicit workspace, the system suggests scoping after cross-protocol edits

### Scoping Rules
- All MCP tool `relative_path` and `test_file` parameters are workspace-relative
- Use `test_file` parameter for NCT-aligned coverage scoping
- Reads across protocols are always allowed (only writes are constrained)
- Stdlib files (`ivy/include/1.7/`) are always accessible regardless of workspace
- Calling `ivy_workspace(action='clear')` removes all restrictions

### Available Workspaces
The groups are those the workspace root's `.ivyworkspace` defines: `ivy_workspace(action="list")` returns them, and the session-start card lists them when no workspace is set.

### MCP Tool
`ivy_workspace` — programmatic workspace management:
| Action | Parameters | Purpose |
|--------|-----------|---------|
| `set` | `target`, optional `roles` | Activate a workspace |
| `get` | — | Show current workspace state |
| `list` | — | Show available workspace groups |
| `clear` | — | Remove workspace restrictions |

## Style System

Output formatting reaches two audiences by two paths:

1. **The main conversation: the output style** (`output-styles/ivy-guided.md`). It sets the mentor
   voice and a **teaching floor** that no workflow overlay may override: counterexample walkthroughs,
   what a result means, a gloss of each Ivy construct, an announcement before an `.ivy` edit, and the
   difference between induction and reachability. It also owns the citation and formatting rules (RFC
   quotes, `ERROR:`/`WARN:`, the three severity systems) and lists the dimensions a workflow overlay
   may override. The user selects it; it is not forced.
2. **Specialists and critics: the formatting card.** An output style never reaches a subagent, so
   `hooks/scripts/journaling/contract-inject.py` appends the same citation and severity rules as a
   compact `[ivy-format]` card to every plugin specialist's and critic's SubagentStart directive.
   `tests/test_formatting_card_parity.py` keeps the card byte-identical to the style's copy. The
   read-back auditor gets no card, because it must not judge.

Tool result formatting is handled programmatically by `render/tool-result.py`
(PostToolUse hook). Do not duplicate tool formatting rules in the output style.

`render/tool-result.py` adds one **workflow-neutral verdict line** for `ivy_verify`, `ivy_compile`
and `ivy_iut_test`: `<STATUS>: <subject> (<duration>)`, in the outcome contract's own words (PASS,
FAIL, VACUOUS, INCOMPLETE, ERROR, or UNKNOWN when the result cannot be read). How a workflow presents
it is that workflow's overlay's business. The hook's code and tests are its spec.

`styles/` carries two directories consumed by hooks, neither of them user-facing:

- `styles/overlays/` — one overlay per workflow, composed on every prompt by `prompt/style.py`
  (UserPromptSubmit) for as long as this session's own workflow is active.
- `styles/summaries/` — the session summary's templates: one per workflow plus `none.md`.
  `render/summary/build.py` renders them from this session's journal rows into
  `session-summary.md` in the session's observability directory: for `record/turn-end.py` at
  each turn end of a session that touched Ivy, which names the file on its `[ivy-session]`
  line, and for `render/summary/main.py` a last time at SessionEnd, on an `[ivy-summary]` line.
  The model never sees the summary.

### Style Precedence Rules

- Skills that define fixed output formats (the `verification-failures`
  resolution-comment prefixes and counterexample trace format, finding IDs)
  override the output style's structure dimension for those specific artifacts.
  The style applies to surrounding prose, not to structured artifacts with
  fixed schemas.
- Memory and persistence artifacts (build-state.yaml, session logs, workflow
  journal, knowledge-capture entries) are never styled. They use the shared
  rules citation format but not style dimensions.
- Agents do not inherit output styles. They inherit shared rules via CLAUDE.md
  and carry their own output format sections.

## Status Bar

The plugin ships a Claude Code status bar at `scripts/statusline/main.sh`. Inside an Ivy workspace
it shows your global statusline followed by the selected protocol, the active workflow, a badge for
this session, the ticket this session holds, this session's own LSP and MCP server with that
server's semantic model, and the test file this session last edited.
Outside a workspace it runs your global statusline (`~/.claude/statusline-command.sh` by default)
unchanged.

Enable it with the **absolute path** of `main.sh` in your `~/.claude/settings.json`. Claude Code
does not expand `${CLAUDE_PLUGIN_ROOT}` in user settings:

```json
"statusLine": {
  "type": "command",
  "command": "/absolute/path/to/panther-ivy-plugin/scripts/statusline/main.sh"
}
```

It is configured only by environment variables, `PANTHER_IVY_STATUSLINE_MODE` and
`PANTHER_IVY_STATUSLINE_DEBUG` among them (see the table below). Set them in your `settings.json`
`env`; no plugin option reaches the statusline. The plugin's hooks keep a cache under
`~/.claude/panther-ivy-plugin/cache/`, and the renderer reads it. Beyond the cache, it checks only
whether this session's MCP process is alive and whether the test file still exists. For the
command that prints the path, the segments and what `?`, `down ⚠` and `!` mean, the cache layout
and its writers, see [`scripts/statusline/README.md`](scripts/statusline/README.md).

## Environment Variables

Most settings are **plugin options**, set in Claude Code's plugin configuration (`/plugin`; declared in `plugin.json` `userConfig`). A hook receives each one as `CLAUDE_PLUGIN_OPTION_<KEY>` (the key upper-cased), and the MCP and LSP servers also get it by placeholder in `.mcp.json` / `.lsp.json`. Each boolean option keeps an environment-variable twin that still works: **a value that moves the behaviour away from its default wins from either name** — on for a default-off option, off for a default-on one — and both names accept `1`/`true`/`yes`/`on` and `0`/`false`/`no`/`off` ([ADR 0005](../../docs/adr/0005-a-plugin-option-and-its-environment-variable.md)). A numeric option has no such rule: `session_folders_cap_gb` is read by the session-start hook alone, and its variable, when set, decides before the stored option. Neither has `startup_wait_seconds`, which has no twin: it can only shorten the startup wait, and `IVY_LSP_INDEX_TIMEOUT`, when set, decides before it and may lengthen the wait up to 25 s. Nor has `starting_workspace`, a free string: `IVY_STARTING_WORKSPACE`, when it is set and not blank, decides before the stored option ([ADR 0007](../../docs/adr/0007-each-session-keeps-its-own-active-workspace.md)). Nor has `performance_profile`, a closed choice: the launchers expand `low` or `high` into the engine's own per-count variables, and a count already set in its own variable keeps its value ([ADR 0009](../../docs/adr/0009-a-choice-option-is-a-preset-the-launcher-expands-into-the-old-variables.md)). Nor has `tool_timeout_scale`, a number that can only stretch the tool budgets: the launchers hand a value above 1 to the engine as `IVY_LSP_TOOL_TIMEOUT_SCALE`, which, when already set, decides before it, and the option decides before `.ivy-lsp.yaml` (the same record). `enable_rfc_offline` follows the boolean rule through the launchers: when either name says on they export `IVY_LSP_RFC_OFFLINE=1` to every server, and otherwise nothing. `enable_prewarm_model` and `enable_prewarm_graph` follow it the other way round, being on by default: when either name says off they export `IVY_LSP_PREWARM_MODEL=0` or `IVY_LSP_PREWARM_GRAPH=0`, and otherwise nothing. A few internal variables are set at runtime by the SessionStart hooks and consumed by later hooks and the MCP servers.

### Plugin options

| Option | Environment variable | Default | Purpose |
|---|---|---|---|
| `log_level` | `IVY_LSP_LOG_LEVEL` | `INFO` | LSP / MCP log verbosity (`DEBUG` / `INFO` / `WARN` / `ERROR`) |
| `enable_serena` | `PANTHER_IVY_ENABLE_SERENA` | off | Launch the Serena MCP server (requires the `panther-serena` submodule) |
| `force_reinstall` | `IVY_LSP_FORCE_REINSTALL` | off | Force `uvx` to reinstall `ivy-lsp` on every server start (useful during local `ivy-lsp` development). Acts only on the local-source `uvx` path: no effect when the `ivy-lsp` tree has its own `.venv-3.11`, or when it comes from the remote git URL |
| `observability_enabled` | `IVY_OBSERVABILITY_ENABLED` | on | Emit JSONL observability events to the session log. The engine's own default is on too since journal map ticket 18 (2026-09-22), decoupled from `IVY_LSP_DEBUG_LOG`, so a server spawned with no environment (Serena's `IvyLanguageServer`) writes its events as well; off from either name disables both surfaces |
| `observability_log_level` | `IVY_OBSERVABILITY_LOG_LEVEL` | `WARNING` | The level at which the engine mirrors its Python log records into `events.jsonl` (`DEBUG` / `INFO` / `WARNING` / `ERROR`). DEBUG and INFO stay in `ivy-lsp.log`, which `IVY_LSP_DEBUG_LOG=1` keeps at full verbosity; the structured `mcp` and `analysis` rows are unaffected (journal map ticket 17) |
| `injection_mirror` | `IVY_INJECTION_MIRROR` | off | Echo the full text of every hook injection into the terminal, not only its size; run `/panther-ivy-plugin:injections` to read the ledger back |
| `enable_knowledge_capture` | `IVY_DISPATCH_G6` | on | Run the knowledge-capture gate (G6). While off, the turn-end hook records nothing new as owed, so the gate's three critics are not dispatched for it; see "G6 UX cost" above |
| `enable_ticket_claim` | `PANTHER_IVY_TICKET_CLAIM` | off | Record the tickets this session holds in a `.scratch/` tracker: the open or claimed tickets, under the nearest `.scratch/<map>/` with a `map.md`, whose `Claimed:` line carries the session's full id. A hook reads the ticket headers at session start, at every prompt and turn end, and after a Write or Edit of a ticket, and says so when an edit writes a `Claimed:` line without the id. While off, nothing is scanned or recorded |
| `session_folders_cap_gb` | `IVY_SESSION_FOLDERS_CAP_GB` | `10` | The folder cap: the size, in decimal gigabytes (1 GB = 1,000,000,000 bytes), that the Session folders of one workspace root may reach together. At each session start, while they exceed it, the session-start hook removes whole Session folders of other sessions, the least recently written first, and records each removal in `removals.jsonl` beside them. A removal is permanent. It never removes the current session's folder, one written in the last 24 hours, or one the `by-start/` index does not list. A number from 1 to 1000, fractions allowed: one outside that range is moved to the nearest bound, and zero, a negative or a non-number is ignored, each with a warning on the session-start line |
| `starting_workspace` | `IVY_STARTING_WORKSPACE` | (empty) | The starting workspace: the workspace a session starts with when it has chosen none of its own, given as the name of a group that the workspace root's `.ivyworkspace` file defines. Empty means none: such a session starts with no workspace, which means every file. A session that has chosen a workspace, or cleared its choice, keeps that across its launches and does not read the option. A name the workspace root does not define counts as none. The option is the same for every session of one user. Each launcher logs what it was handed and which name said so: `Starting workspace: <name> (source: …)`, or `Starting workspace: none set` |
| `startup_wait_seconds` | none (`IVY_LSP_INDEX_TIMEOUT` decides first) | `10` | The startup wait: how long, in seconds, a session start waits for this session's Ivy MCP server to be ready, from 0 to 10. The wait usually ends at this limit, because the semantic model takes minutes to build. 0 switches the wait off: nothing sleeps, the hook takes one look at the evidence already there, and the ivy-tools checks judge the server at the first ivy-tools call. Fractions allowed: a value above 10 is moved to 10, and a negative or a non-number is ignored, each with a warning on the session-start line and a sentence to the model |
| `performance_profile` | none (each count's own variable wins for that count) | `balanced` | How much parallel work each server the plugin starts may do: `low`, `balanced` or `high`. The launchers turn `low` or `high` into the engine's per-count variables, in the order `IVY_LSP_FAST_INDEX_WORKERS` / `IVY_LSP_PARSE_WORKERS` / `IVY_LSP_BULK_WORKERS` / `IVY_LSP_COMPILE_WORKERS` / `IVY_LSP_MAX_CONCURRENT_TOOLS`. `low`: 2 / 2 / 2 / 1 / 2. `high`: 8 / 8 / 6 / 2 / 6. `balanced` sets none of them, so the engine's `.ivy-lsp.yaml` and then its own defaults decide. A count already set in its own variable keeps its value under every member. Each launcher logs a value outside the three and treats it as `balanced`. A change applies from the next session start |
| `tool_timeout_scale` | none (`IVY_LSP_TOOL_TIMEOUT_SCALE` decides first) | `1` | The tool budget scale: how many times longer every ivy-tools call may run before its server stops it, from 1 to 10, fractions allowed. Every tool's budget is multiplied by it (`ivy_verify` 900 s, `ivy_compile` and `ivy_iut_test` 360 s, `ivy_index` 300 s, the rest 10 to 120 s), except a tool given its own `IVY_LSP_TOOL_TIMEOUT_<TOOL>`. 1 sets nothing, so `IVY_LSP_TOOL_TIMEOUT_SCALE` or the `tool_timeout_scale` key in `.ivy-lsp.yaml` decides. The launchers hand any other value to every server: the language server, whose sidecar serves delegated calls, the MCP tool server and Serena's engine child. Each launcher logs a value that is not a number from 1 to 10 and hands nothing. A change applies at each server's next start; until every server has restarted, a server may warn that another serves different tool budgets. It does not change the 120 s a default `ivy_verify` call is given, which is the call's own `timeout` |
| `enable_rfc_offline` | `IVY_LSP_RFC_OFFLINE` | off | RFC offline mode: no server fetches an RFC from the network. Every ivy-tools call that needs an RFC's text or record (`ivy_rfc`, `ivy_extract_requirements`, `ivy_manifest(mode="refresh")`) is served from the cache in `.ivy-cache/rfc/`, whatever the cached copy's age, or from a local RFC file; an RFC in neither is refused with `environment_missing` and a sentence that names the mode, and `ivy_rfc`'s search is refused the same way. When either name says on, the launchers export `IVY_LSP_RFC_OFFLINE=1` to every server: the language server, the MCP tool server and Serena's engine child; off, they export nothing. A change applies at each server's next start |
| `enable_prewarm_model` | `IVY_LSP_PREWARM_MODEL` | on | Model pre-warm: each server builds its semantic model in the background at start, before any ivy-tools call asks for it. Off, the engine logs `[INDEX-MODEL-SKIPPED]`, the status bar reads `model:off`, and the first ivy-tools call that needs the model starts its build, then waits for it or is asked to retry. When either name says off, the launchers export `IVY_LSP_PREWARM_MODEL=0` to every server: the language server, whose sidecar reads it, the MCP tool server and Serena's engine child; on, they export nothing, so an inherited variable, then `.ivy-lsp.yaml`, decides. A change applies at each server's next start |
| `enable_prewarm_graph` | `IVY_LSP_PREWARM_GRAPH` | on | Graph pre-warm: the MCP tool server builds its requirement graph in the background at start. Off, the engine logs `[INDEX-GRAPH-SKIPPED]`, and the first ivy-tools call that needs the graph starts its build. Only the MCP server pre-warms a graph; the launchers export `IVY_LSP_PREWARM_GRAPH=0` to every server when either name says off, and the language server has no graph to skip. With both stages off the MCP server logs `[MCP-PREWARM-SKIPPED]`. A change applies at the next server start |

### Runtime-set (populated by SessionStart hooks)

These are written to `$CLAUDE_ENV_FILE` by `workspace/detect.py` so downstream hooks and the MCP / LSP server processes inherit them. Do not set them manually.

| Variable | Purpose |
|---|---|
| `IVY_WORKSPACE_ROOT` | Absolute path to the detected Ivy workspace root. One line per launch: Claude Code keeps the file across a session's launches, and before appending, the hook reads the earlier lines back. When one names another workspace root, the workspace card says so, since a launch reads none of the session's records or state kept under another root, and names `claude --worktree <name> --resume <id>` for a root in a worktree |
| `IVY_SESSION_ID` | The bare Claude session id, passed down by every launcher to the process it spawns; names the per-session log and cache directories. Bare since journal map ticket 19 (2026-09-22): the `%Y-%m-%dT%H%M-` prefix the SessionStart hook used to publish is retired, and chronological listing is the `sessions/by-start/<stamp>-<id>` symlink instead |
| `IVY_ACTIVE_WORKSPACE` | Workspace group name when one is explicitly set via `ivy_workspace(action='set')` |

### Optional overrides (user environment)

Set these in your shell environment before starting Claude Code if you need to override the defaults.

| Variable | Default | Purpose |
|---|---|---|
| `IVY_OBSERVABILITY_DIR` | `<resolved workspace root>/.observability` then `$TMPDIR/ivy-observability` | The root of every per-session directory. The precedence, written once in the engine's `resolve_session_log_dir` docstring and mirrored by the hooks' `resolve_log_dir`: `$IVY_OBSERVABILITY_DIR/sessions/<id>/`, else `$IVY_WORKSPACE_ROOT/.observability/sessions/<id>/`, else the tempdir. Since journal map ticket 18 (2026-09-22) it redirects **every** file of the session — the engine's `events.jsonl`, the hooks' `hook-events.jsonl`, the main log `ivy-<mode>-<ts>-<pid>.log`, the debug trace and the launcher's own lines — because `start-ivy-server.sh` takes its session directory from the same resolver instead of computing its own; an isolated run leaves nothing in the live tree. |
| `IVY_OBSERVABILITY_RAW_KEYS` | unset (off) | Add `input_keys`, the sorted top-level keys of the raw hook payload, to every observability record. Diagnostic: every other field is read by name, so a field the runtime never sends looks identical to one it sends empty, and the archive can only report what the hook chose to look for. Set this when you need to answer "does event X actually carry field Y?" without hand-feeding the hook a payload. |
| `IVY_LSP_LOG_DIR` | `/tmp` | The directory of an LSP or MCP server's log when its session does not resolve (a server with a session logs in that session's own directory), and of the Serena launcher's log |
| `IVY_LSP_INDEX_TIMEOUT` | unset (the plugin option, else 10 s) | The startup wait's budget in seconds, read before the plugin option `startup_wait_seconds`: it may lengthen the wait up to 25 s (a larger value is moved to 25) and shorten it to 0, which switches the wait off. Every wait the hook makes is charged inside it, so the hook stays 5 s under its 30 s registration |
| `PANTHER_IVY_STATUSLINE_MODE` | `suppress-overlaps` | Statusline composition: `ivy-only` / `minimal` / `full-delegate` / `suppress-overlaps`. Set it in your `settings.json` `env`: the statusline runs as your own `statusLine` command, which no plugin option reaches |
| `PANTHER_IVY_STATUSLINE_DEBUG` | `0` | Log statusline render errors to `statusline.log` in the session's Session folder once that folder exists, else to `~/.claude/panther-ivy-plugin/logs/statusline.log`; set it as above |
| `IVY_LSP_INCLUDE_PATHS` | `protocol-testing` | LSP indexing include paths (inside a PANTHER workspace without `.ivyworkspace`) |
| `IVY_LSP_EXCLUDE_PATHS` | `submodules,test,doc,examples,notebooks,patches,ivy` | LSP indexing exclude paths |

### Harness-provided

| Variable | Purpose |
|---|---|
| `CLAUDE_PLUGIN_ROOT` | Plugin install directory, used in `hooks.json`, `.mcp.json`, and `settings.json` for path resolution |
| `CLAUDE_ENV_FILE` | Path the harness reads after each hook run to propagate exported env vars to later tool calls |
| `CLAUDE_SESSION_ID` / `CLAUDE_CODE_SESSION_ID` | Claude Code's own session identifiers, lines 3 and 4 of the one written order every resolver follows (journal map ticket 11, landed by 19): the hook payload's `session_id`, then `IVY_SESSION_ID`, then these two, then the bootstrap hint `/tmp/ivy-session-<hash of the resolved workspace root>.id`, else unresolved — never the string `unknown` as an id. The order is written once, in `hook_utils.session.resolve_session_id_with_source`'s docstring; the engine's `get_session_id` mirrors it and both launchers delegate to it (`tests/test_session_id_order_parity.py`) |

## Directory Structure

The plugin repository, from its root:

```
panther-ivy-plugin/
├── .claude-plugin/
│   └── marketplace.json     # Marketplace metadata
├── CONTEXT.md               # The glossary
├── docs/
│   └── adr/                 # Decision records
├── plugins/
│   └── panther-ivy-plugin/
│       ├── .claude-plugin/
│       │   └── plugin.json  # Plugin manifest (name, version, plugin options)
│       ├── .mcp.json        # ivy-tools MCP server configuration
│       ├── .lsp.json        # Native Ivy LSP configuration
│       ├── agents/          # 10 agents: 7 specialist (ivy-*) + 3 critic (g-*)
│       │   ├── ivy-builder-agent.md, ivy-experimenter-agent.md, ivy-meta-agent.md
│       │   ├── ivy-refiner-agent.md, ivy-reviewer-agent.md, ivy-triage-agent.md
│       │   ├── ivy-readback-auditor.md   # blind read-back; not a gate critic
│       │   └── g-plan-critic.md, g-fidelity-critic.md, g-knowledge-critic.md
│       ├── commands/        # 6 shortcut commands
│       │   ├── README.md
│       │   ├── nct-health.md, nct-iut-test.md
│       │   ├── set-workspace.md, clear-workspace.md
│       │   └── injections.md, hook-outcomes.md
│       ├── docs/
│       │   └── user-guide.md   # The user guide
│       ├── evals/           # Routing and optimisation harnesses
│       ├── hooks/
│       │   ├── hooks.json   # 73 commands / 48 matchers across 13 events
│       │   └── scripts/     # Hook implementations (Python) and their shared library
│       ├── output-styles/   # The Ivy Guided output style
│       ├── skills/          # 15 skills: 1 orchestrator + 6 ops + 8 knowledge
│       │   ├── README.md
│       │   ├── ivy/                     # ORCHESTRATOR — session entry, warm resume, intent routing, gate-critic dispatch
│       │   ├── scaffold-ops/            # OPS — protocol model construction (NCT/NACT/NSCT scaffolding)
│       │   ├── refine-ops/              # OPS — Ivy spec verification (compile -> verify -> diagnose -> fix loop)
│       │   ├── experiment-ops/          # OPS — IUT execution + 9-step trace analysis
│       │   ├── review-ops/              # OPS — RFC coverage audit, quality scoring, traceability
│       │   ├── triage-ops/              # OPS — MCP/LSP/Serena health repair (9-step runbook)
│       │   ├── meta-self-mod-ops/       # OPS — plugin source modifications (skills, agents, hooks, rules)
│       │   ├── methodology/             # KNOWLEDGE — NCT / NACT / NSCT methodology reference
│       │   ├── specification-patterns/  # KNOWLEDGE — the layer template + scaffolding patterns
│       │   ├── propagation-patterns/    # KNOWLEDGE — type-change impact analysis + Ivy-to-C++ encoding
│       │   ├── ivy-syntax/              # KNOWLEDGE — Ivy 1.7 syntax + module system + RFC annotation
│       │   ├── ivy-toolkit/             # KNOWLEDGE — the MCP tool catalog + Serena semantic tools
│       │   ├── verification-failures/   # KNOWLEDGE — verifier-pattern catalog + counterexample interpretation
│       │   ├── apt-attack-patterns/     # KNOWLEDGE — NACT 6-stage attack lifecycle + around-block monitors
│       │   └── reference-drift/         # KNOWLEDGE — cross-reference audit (Skill/Agent calls, _KNOWN_* sets)
│       ├── styles/          # Workflow overlays and session-summary templates
│       ├── scripts/         # Server launchers, the status bar, inventory and maintenance scripts
│       ├── tests/           # Plugin test suite
│       ├── CHANGELOG.md
│       └── README.md        # This file
└── README.md                # The repository's landing page
```

## Quick Reference

**Orchestrator**: `skills/ivy/SKILL.md` — routes every request made in prose or as `/ivy` to a specialist agent.
**Specialist agents**: ivy-builder-agent, ivy-refiner-agent, ivy-experimenter-agent, ivy-reviewer-agent, ivy-triage-agent, ivy-meta-agent.
**Gate-critic agents**: g-plan-critic, g-fidelity-critic, g-knowledge-critic.
**Shortcuts**: /nct-iut-test, /nct-health, /set-workspace, /clear-workspace.
**Cross-cutting knowledge skills**: verification-failures, specification-patterns, propagation-patterns, apt-attack-patterns, ivy-syntax, ivy-toolkit, methodology.
