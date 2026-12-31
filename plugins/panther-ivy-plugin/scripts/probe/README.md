# Wire probe

One command that answers "did this hook's `additionalContext` reach a model?" on the wire,
so every landed hook change has an acceptance probe that is not the unit suite.

It also reads what the session itself said, called and was answered, turn by turn, for a case
that is scored by its checks and not by delivery (`expect.scored_by`, below).

```
python3 scripts/probe/wire-probe.py run --case laws
python3 scripts/probe/wire-probe.py run --prompt "…" --token "grep-unique text" \
    --expect-event PreToolUse --expect-hook workspace/scope.py --expect-delivery parent
python3 scripts/probe/wire-probe.py score --run ~/.claude/panther-ivy-plugin/probes/laws-<stamp>
python3 scripts/probe/wire-probe.py list-cases
```

Run `run` with the Bash sandbox **off** (`claude -p` writes under `~/.claude/projects` and the
plugin's servers need the network). `list-cases` works inside it. **`--dry-run` does not, as it
stands:** it still creates the run directory — by default under `~/.claude/panther-ivy-plugin/probes/`
— before it stops, and a sandbox that denies writes under `~/.claude` refuses that `mkdir`
(`PermissionError`, measured 2026-09-21). Pass `--out-dir "$TMPDIR/<name>"` and delete it afterwards;
a dry run also leaves its scratch directory under `<temp root>/ivy-wire-probe/<name>/`. `score` reads
a run from anywhere but writes `verdict.json` beside it, so scoring a run under `~/.claude` inside that
sandbox prints the `VERDICT` line and then fails on the write (exit 1, measured the same day).

`wire-probe.py` is the command line only. The library beside it, `wire_probe/`, does the work in two
calls with the Probe record between them. `record(case, out, …)` loads and stages a case
(`_case.py`, where every refusal happens, before anything is written), runs its `claude` session
through one `Session` port (`_session.py`) and writes the record (`_record.py`). `judge(out)` reads
the record and the session's transcripts and gives the verdict (`_judge.py`). `run` is `record`
then `judge`; `score` is `judge` alone.

## What it checks, and where the evidence comes from

Three channels, measured distinct on Claude Code 2.1.267:

| Channel | Witness | Cited as |
|---|---|---|
| load | the stream's `init` event lists the plugin by name | `init.plugins` |
| emission | `--debug-file` lines `Hook <Event>:<matcher> (<Event>) success` and transcript attachments of type `hook_success` | `debug.txt:<line>`, `<sid>.jsonl:<line>` |
| delivery | a transcript attachment of type `hook_additional_context` carrying the discriminator, in the parent transcript or a subagent's | `<sid>.jsonl:<line>` |

A run whose `init.plugins` lacks the plugin is **VOID** (exit 2), never a pass or a skip. A run
that ended in `error_max_turns`, or that the clock ended (below), is **INCONCLUSIVE** (exit 3) — a
turn cap is not a verdict, and neither is a clock. A **FAIL** (exit 1) means the plugin loaded and
the run did not do what its case expects: an expectation unmet, or a recording error (below).
`FAIL (emitted, not delivered)` means the hook ran and printed the token but no model context
received it: the event is outside the runtime's `hookSpecificOutput` union, or the wrong
transcript was expected (SubagentStop delivers to the subagent, never the parent).

Four more things make a run **VOID**, and all are read before any other verdict, the turn cap's
included:

- **A rate limit.** Every healthy stream holds `rate_limit_event` rows, so the scorer reads each
  row's `status` and never the event's presence. `allowed` and `allowed_warning` let the request
  through; any other status, or a row that names none, voids the run whatever the case expects.
- **A session that was not ready**, for a case that says what ready means with `expect.ready`
  (below).
- **An operator's Ctrl-C.** The recording completes its record and stops at once; scoring the
  record gives `VOID (recording interrupted by the operator)`.
- **A recording that did not finish.** A record whose session was launched (it holds an event
  stream) and whose `run.json` has no `ended_at` was killed outright, whatever the cause:
  `VOID (the recording did not finish)`.

Each cause is printed and kept in `verdict.json` under `void`.

**How a recording ends.** However it ends, the recording rewrites `run.json` with `returncode`
(absent when the main session never ran), `seconds`, `ended_at` and `messages`, which then lists
only the messages actually sent, and it copies scratch into the record. Then:

- **A recording error** is an error in the wire probe's own work after the first session started:
  a `KILL:` or `ARM` line it could not perform, a write that failed, a bug in the recorder. It is
  kept under `recording_error` (its kind, its text, the case line it happened at with that line's
  number from 1, and its traceback), the traceback is printed on stderr, and the record is scored:
  `FAIL (recording error: <directive or kind> at message N: <text>)`, exit 1. A VOID cause above
  wins over it, and its lines name the error.
- **A seed that exits non-zero** stops the run before the main session is launched:
  `FAIL (the seed session failed: rc N)`, unless the seed's own stream holds a VOID cause.
- **The clock.** A one-shot run killed at its wall clock (`returncode` -1) and a run in which a sent
  message got no result (the stream holds fewer `result` events than `messages`; `no_result` names
  a driven turn that got none within its bound, 480 s or the case's `message_wait_s`) are
  INCONCLUSIVE. A driven session that answered every
  sent message but would not exit within 60 s of the last (`returncode` null) is
  `FAIL (the session did not exit within 60 s of its last message)`; when the record cannot show
  every message answered, because it holds no `messages`, the same null is INCONCLUSIVE.

These readings come from what a record holds, so scoring a record saved before they existed applies
them too. Pinned by `tests/test_wire_probe_record.py` and `tests/test_wire_probe_judge.py`.

What a session **said**, what it **called** and what a tool **answered** it travel on none of the
three channels. A case that asserts those is scored by its checks (`expect.scored_by`, below).

A PreToolUse **deny** travels on none of the three channels. `permissionDecision: "deny"` reaches the
model as the blocked call's `tool_result` — `is_error: true`, the content the bare reason, no tool
name — never as an injection, so the scan lists the reason as `user-turn (leak?)` and does not count
it as a delivery. A deny case therefore declares `delivery: "none"` and asserts the deny itself with
`expect.deny` (below).

## Writing a case

`cases/<name>.json`:

```json
{
  "description": "one line",
  "prompt": "… {scratch}/file.ivy …",          // or "messages": ["turn 1", "SLEEP:5", "turn 2"]
  "tokens": ["a string that appears nowhere else in the plugin"],
  "expect": {"event": "PreToolUse", "hook": "workspace/scope.py", "delivery": "parent"},
  "allowed_tools": "Write",
  "max_turns": 6,
  "setup": {"scratch_files": {"a.ivy": "#lang ivy1.7\n"}}
}
```

- **A case carries only keys the harness reads**: `description`, `prompt`, `messages`, `tokens`,
  `expect`, `allowed_tools`, `max_turns`, `cwd`, `env`, `setup`, `seed`, `arm`, `settings`,
  `teardown`, `answer_questions`, `message_wait_s` (`CASE_KEYS` in `wire_probe/_case_format.py`, a list a test
  holds equal to this one). Four blocks are checked too:
  `expect` (`event`, `hook`, `delivery`, `scored_by`, `ready`, `files`, `obs`, `journal`, `deny`,
  `turns`, `tool_results`), `setup` (`scratch_files`, `copy_tree`, `manifest_keys`), `seed`
  (`prompt`, `fork`) and `arm` (`files`, `executable`); `env` and `settings` are open. Any other
  key makes the case VOID before anything is launched, since it would run a case other than the
  one written: a misspelt key would be ignored, and a key the run writes for itself
  (`add_dirs`, `settings_file`, `live_pid`, …) would reach the run. `description` is the one
  free-text key; a case's history goes in its commit message.
- `{scratch}` expands to a per-run scratch directory, which is also passed as `--add-dir`.
  Substitution is a plain token replace, so a prompt may quote JSON braces. The directory is
  **resolved** (Statusline Repair ticket 40, item 6): the launcher hashes `IVY_WORKSPACE_ROOT` as
  given and the session's cwd is resolved, so behind a symlinked temp root (`/tmp` →
  `/private/tmp`, `/var` → `/private/var`) an unresolved `{scratch}` named two workspaces.
- `allowed_tools` (optional) is passed as `--allowedTools`. The harness always runs under
  `--permission-mode default`, where a tool nothing allows is refused, so this list is what lets a
  case's tools run, **a subagent's included**: an agent the session dispatches can Write when the
  list names `Write`. A case whose dispatched agent must edit a file therefore needs no other
  permission field. The list **adds to** the operator's own allow rules, which apply to a probe as
  to any session; it never bounds what the session may call (see the caveats).
- `answer_questions` (optional, `true` or `false`, off by default) makes the harness the session's
  **question host**, so a case runs past the questions its session asks, as a participant answers
  them in the question panel. It needs `messages`: a one-shot case that sets it is VOID. The
  command line adds `--permission-prompt-tool stdio`, which makes `-p` offer `AskUserQuestion`, and
  `--disallowedTools EnterPlanMode,ExitPlanMode`, which keeps off the two plan-mode tools the host
  would also bring, so the session's tools differ from any other case's by `AskUserQuestion` alone.
  Every permission prompt of the session then reaches the harness, which answers it on stdin: each
  question of an `AskUserQuestion` call gets the option whose label ends in "(Recommended)", else
  the first, and every other tool is refused with "Claude requested permissions to use <tool>, but
  you haven't granted it yet.", or with the reason the prompt carries. That is `-p`'s own sentence
  for a tool it names; for a file tool `-p` names the path instead ("… to write to <path>, …"), so
  a pattern written against a file refusal in another case does not match an answering case's.
  `run.json` keeps each question under `questions` (`message`, the number of the sent line whose
  turn asked it, `tool_use_id`, `question`, `answer`, `recommended`), and a `[wire-probe] answered
  …` line is printed as each is answered; the judge reads neither. A session that does not accept
  the host's opening `initialize` request ends the recording with a recording error, so the run is
  VOID.
- `message_wait_s` (optional, a positive number of seconds, 480 by default) is how long each sent
  line of a driven case waits for its turn's `result` before the drive ends and the record names
  the line under `no_result`. A turn that drains a gate and then runs a specialist can take
  longer than the default, so a case that expects one sets its own. It needs `messages`: a
  one-shot case that sets it is VOID, since its wall clock is `--timeout`. `run.json` keeps the
  value when the case sets one.
- `settings` (optional) is a settings document the harness writes to `<run>/settings.json` and
  passes as `--settings`; `{plugin}` in it expands to the plugin's manifest name plus `@inline`,
  the key a `--plugin-dir` plugin's options sit under. A case sets a **plugin option** this way —
  `{"pluginConfigs": {"{plugin}": {"options": {"injection_mirror": true}}}}` — and nothing else
  can stand in for it, since an `env` switch would reach the hook by its old name instead
  (`plugin-option-reaches-hook`, Statusline Repair ticket 15).
- `env` (optional) is a map merged into the child's environment, and `{scratch}` / `{cwd}` expand
  in its values. Reach for it when the behaviour under test reads a **machine-shared** path the
  harness does not already redirect for every case (the list follows the bullets below): such a
  path is read and written by every session on the machine, and a case keeps off the real one by
  pointing it into `{scratch}`. A server's PID file is no such path: it lives in
  the session's Session folder, so `{obs}/sessions/{sid}/` is where a case seeds one (an `arm` file
  name may begin `{obs}/`). Redirecting is what makes such a case repeatable — and, when the case is about a hook that must
  *not* touch that state, what stops the probe itself from perturbing what it measures.
  `env` is applied **wholesale**, so a value that must extend rather than replace the harness's own
  uses `{path}`: `{"PATH": "{scratch}/bin:{path}"}` puts a scratch directory in front of the real
  `PATH` (ticket 20's case seeds a hanging `ps` there). Note that `setup.scratch_files` are written
  with `write_text` and are therefore **not executable**; a seeded script is inert until the
  case's `ARM` line marks it executable (below), which is also what keeps it away from the
  SessionStart hooks.
- **Containment must redirect the *target* of a sweep, not only its evidence.** When cases
  pointed the PID directory at scratch and ran with `cwd` in the live tree,
  `cleanup/stale-pids.py`'s SessionStart orphan sweep saw nothing tracked while
  `resolve_workspace_root()` resolved the live root that every MCP server's `--workspace` names, so
  every live server on the machine was an "orphan". That ended three servers on 2026-09-11 and five
  on 2026-09-18 (hook-review ticket 26; the evidence is each run's own `stream.jsonl`, since the
  `[SIGTERM]` line in a server log is unstamped). Two rules now hold it: an orphan must also have
  lost its parent (hook-review ticket 34), and the sweep's tracked set reads the PID files under
  both the redirected sessions directory and the live root's own `.observability/sessions`, so a
  live-cwd case sees the live servers as tracked. The PID-directory variable is gone, and the
  harness refuses a case that still sets `IVY_LSP_PID_DIR`. `"cwd": "{scratch}"` runs the session
  inside the scratch tree, where the only workspace root anything resolves is scratch itself (next
  bullet); `{cwd}` then expands to that directory too.
- **Every case gets `IVY_LSP_RUNTIME_DIR={scratch}/run`, live cwd included, unless it sets the
  variable itself** (Statusline Repair ticket 40, item 2, from 31's ruling R6); the harness makes
  the directory, because the sidecar writes nothing into a missing one. The runtime directory holds
  every workspace's sidecar port file, so it is a machine-shared target like the PID directory: on
  2026-10-03 the live-cwd case `plugin-option-reaches-hook` had its LSP sidecar write the LIVE
  workspace's `/tmp/ivy-mcp-468dbde5ba31.port`, then remove it at exit, the port in it being its
  own. A case that sets the variable turns that `mkdir` off, so it seeds the directory itself or
  wants none made; no shipped case sets `{scratch}/run` together with a `run/.keep` seed any more.
- **Every case gets `PANTHER_IVY_STATUSLINE_CACHE_ROOT={scratch}/statusline-cache`, live cwd
  included, unless it sets the variable itself.** The hooks write the workspace's shared statusline
  section there, the selected group's `workflow`, so a live-cwd probe that inherited the variable
  wrote into the live cache, the one every live session's bar reads. The harness makes no
  directory for it: the cache writers create theirs on first write.
- **A scratch cwd hides the live root only if the environment does not name it, so the harness
  sets `IVY_WORKSPACE_ROOT` to `{scratch}` for every case whose cwd resolves into scratch.** A probe
  inherits the launching shell's environment, and the Bash tool of a plugin session carries the
  live `panther_ivy` root there (measured 2026-09-21); `resolve_workspace_root()` takes that
  variable before it walks, so it resolved the live root from a scratch cwd too. Left inherited, it
  turned `mcp/indexing-ready.py`'s offline-index signal on — so the hook never denied — and handed
  the orphan sweep the root the scratch cwd was meant to hide (ticket 26's mechanism). Hook-review
  ticket 13 set it to `""`, which every reader treats as unset — and so the launcher, finding no
  root, walked for one (`detect_ivy_workspace`; Statusline Repair ticket 41 deleted that walk) and
  adopted a temp root as a standalone workspace through other sessions' residue:
  `mcp-health-deny`'s ivy-tools never connected on 2026-09-30.
  Since Statusline Repair ticket 40 (31's ruling R2) the root is scratch itself, so the launcher
  stops at `start-ivy-server.sh:39` and nothing walks. **A value the case sets itself wins**, and a
  case with a live cwd keeps what it inherited. No shipped case sets `""` any more: ticket 42
  dropped `mcp-health-deny`'s, and ticket 43 retired `mcp-indexing-ready-deny`. Pinned by
  `tests/test_wire_probe_record.py`.
- **A run is its own session** (Statusline Repair ticket 20). The readiness hooks read only the
  payload session's evidence -- its `mcp-<wshash>-<sid>-<pid>.pid` files and its logs in
  `{obs}/sessions/<sid>/` -- so: the harness no longer passes an inherited `IVY_SESSION_ID` (the
  launcher takes one first, and filed a probe's own servers under the LAUNCHING session's id; a
  case may still set one), nor, since Statusline Repair ticket 40 (item 7), an inherited
  `CLAUDE_CODE_SESSION_ID` or `CLAUDE_SESSION_ID`: Claude Code sets the first for its
  `mcpServers` children but passes an inherited one through to `lspServers` children, and on
  2026-10-03 the probe's LSP filed its log under the launching session's id that way
  (`plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206`). That moves the LSP's id source; it
  does not give the LSP this run's id, because the runtime hands an LSP none. Its launcher then
  reads the shared `/tmp/ivy-session-<root hash>.id` hint, which for a live-cwd case names
  whichever live session wrote it last, so an LSP's PID-file tag and log directory are never
  evidence of whose it is; `{obs}` expands in `prompt`, `messages` and `env` like `{scratch}`;
  `{sid}` expands in `prompt` and `messages` once the run has minted it; and an `arm` file name
  may use `{sid}` (its content too) and may begin `{obs}/` to land in the run's observability
  directory rather than scratch, refused if it leaves it. Seed a session's own evidence through
  `arm`, never a model turn: the default run root is under `~/.claude`, where a model's write is
  refused. The evidence overrides `IVY_MCP_LOG_PATH`, `IVY_LSP_LOG_PATH` and `IVY_MCP_PORT_GLOB`
  are read by nothing in the landed tree; a case that keeps them does so only so a RED run
  against a pre-landing tree, which still reads them, stays off the live files.
- **What the harness sets for every case, so a case sets none of it:** the runtime directory
  (`IVY_LSP_RUNTIME_DIR={scratch}/run`, made by the run), the workspace root for a scratch cwd
  (`IVY_WORKSPACE_ROOT={scratch}`), the statusline cache
  (`PANTHER_IVY_STATUSLINE_CACHE_ROOT={scratch}/statusline-cache`), the observability directory
  (`IVY_OBSERVABILITY_DIR`, the run's own `obs`), and the dropped session variables (an inherited
  `IVY_SESSION_ID`, `CLAUDE_CODE_SESSION_ID` and `CLAUDE_SESSION_ID` are not passed on, so a case
  needs no blank `IVY_SESSION_ID`). A case names one of these only to give it another value.
  `tests/test_wire_probe_cli.py` fails on a shipped case that repeats one.
- **Arming a seed: an `ARM` message line, never a model turn** (hook-to-tool contract ticket 24).
  `"arm": {"files": {"<rel>": "<content>"}, "executable": ["<rel>"]}` names what to write and
  what to `chmod +x`, relative to scratch. The driver performs it when it reaches an `ARM` line
  in `messages`, sending nothing. Two reasons it is not a model turn or `setup`:
  - Arming at `setup` makes a fake `ps` live at SessionStart, and every SessionStart hook then pays
    its 2 s timeout per call.
  - Both Opus 5 and Sonnet 5 refuse to arm a fake `ps` themselves ("process masquerading",
    `health-liveness-unknown-20260923-124311` / `-124428`).
  Put a harmless first turn before `ARM` so it cannot race SessionStart. A path that leaves scratch
  is refused before `claude` starts, and so is an `executable` entry that no `setup.scratch_files`
  entry, `arm.files` entry or `setup.copy_tree` source file creates. A path that a symlink the
  session made in scratch points outside it is a recording error when the `ARM` line runs, and
  nothing is written through it. `health-liveness-unknown`, `blind-ps-owner-undetermined` and
  `workspace-card-owner-undetermined` use it. Pinned by
  `tests/test_wire_probe_record.py`.
- **`{live_pid}` names a throwaway live process** (Statusline Repair ticket 40, item 4, from 31's
  ruling R8). It expands in `arm` file names and contents, like `{sid}`. When an `arm` block names
  it, the harness starts a sleeping child at the start of the run and ends it afterwards; `run.json`
  records `live_pid`, and `live_pid_outcome` says whether the child was `alive at the end; reaped by
  the harness` or had `exited during the run` — the latter being what a seed that SessionEnd should
  kill expects. It is never the harness: SessionEnd's `cleanup/ivy-lsp.py` SIGTERMs every live
  process this session's `mcp-*` PID files name, so a seeded `mcp-…-{sid}-{live_pid}.pid` is exactly
  its kill target. The child is started, before the first session, for every `arm` block that names
  `{live_pid}`.
- **`KILL:mcp` / `KILL:lsp` kills this session's own server between turns** (Statusline Repair
  ticket 40, item 3, from 31's ruling R8). Like `ARM` and `SLEEP:`, the line sends nothing. It
  SIGKILLs the one live server of that mode named by a PID file in the run's own Session folders —
  SIGKILL so no `atexit` runs and a killed LSP's sidecar port file survives, fresh and refusing.
  Which file counts (plan-time ruling P1): for `mcp`, `lib.server_evidence.own_pid_file` of this
  run's session id, the rule the readiness readers and the SessionEnd kill share; for `lsp`, any
  `lsp-<hash>-<tag>-<pid>.pid`, because an LSP's tag is never reliably this run's id (see "A run is
  its own session"), read from every folder of the run's sessions directory since a borrowed id
  files under its own folder. A file whose process is dead is skipped, a file naming the harness or the
  `{live_pid}` child is spared, and both are named in the run log. The `mcp` file is read from
  `<obs>/sessions/<sid>/`, where `<obs>` is the case's `IVY_OBSERVABILITY_DIR`, the run's own `obs`
  unless the case sets one. **Refused**: a case whose `IVY_OBSERVABILITY_DIR` is outside both the
  run directory and the run's scratch, or a mode other than `mcp`/`lsp` (both before `claude`
  starts). Zero or several live matching files, met between turns, are a recording error (see
  "How a recording ends"): the run ends `FAIL (recording error: KILL:<mode> …)` with its record
  complete. So is an observability directory that a symlink made during the run points outside the
  run. A KILL case declares no `expect.ready`: a server that never started is the run's own
  failure, not a VOID. **Start the LSP with a Write, never a Read**: the Ivy server starts lazily on the
  first `.ivy` Write or Edit, and a Read opens nothing (ticket 42's first `KILL:lsp` run Read its
  file in 13 ms and found no PID file). Sleep before the kill: the sidecar writes its port file
  2–5 s after the server's first log line. Ticket 42 measured the 120 s freshness window it feared:
  its three calls landed 15–47 s after the sidecar's write, so `KILL` touches no port file. Pinned
  by `tests/test_wire_probe_record.py`, and the two shipped `KILL:mcp` cases' shape by
  `tests/test_wire_probe_kill_cases.py`.
- **A probe's LSP log is never this session's evidence** (Statusline Repair ticket 43). The LSP a
  Write starts is the one `.lsp.json` launches, and its launcher takes the session id from the
  shared hint file: its log's head reads `Session id resolved: <sid> (source: session file)`.
  `lib/server_evidence.py`'s `lsp_log_path` discards a log that borrowed its id (Statusline Repair
  ticket 20, ruling P1), so the readiness hooks see no LSP of the session at all. Serena's
  `ivy_lsp` child, which carries the id from its environment, does not start from a `git archive`
  plugin dir (`panther-serena source not found`). A case that needs this session's LSP log seeds
  one with `arm`: `{obs}/sessions/{sid}/ivy-lsp-<ts>-{live_pid}.log`, owned by the live sleeper and
  free of the borrowed marker (`mcp-indexing-ready-indexing-deny`, 43's plan-time ruling P1).
  `KILL:lsp` is unaffected: it matches the PID file, never the log.
- **A probe's real MCP server is model-warm by its first call only when the case turns model
  pre-warm on** (Statusline Repair ticket 43; both stages are off by default). With the stage
  on, an unsandboxed run's SessionStart
  wait holds the session until `[INDEX-MODEL-READY]` (about 6 s on an empty scratch). In a sandboxed
  run every SessionStart hook dies `EPERM` creating its `session-env` directory, so no wait holds
  the first prompt, and the server's first log line can come after the first turn has ended.
  Until Statusline Repair 75
  the plugin's `.mcp.json` pinned `IVY_LSP_PREWARM_MODEL` to `"1"`, which a case's `env` could not
  override; the pin is gone. At the default the server logs `[INDEX-MODEL-SKIPPED]` and never
  `[INDEX-MODEL-READY]`; a case turns the stage on with `IVY_LSP_PREWARM_MODEL=1` in its `env` or
  `enable_prewarm_model: true` in its `settings` `pluginConfigs`. With the stage on, `mcp/indexing-ready.py`
  allows every call on its model-warm signal unless the MCP log it reads is a seed: a second server of this session,
  `pids/mcp-000000000000-{sid}-{live_pid}.pid` plus a newer
  `{obs}/sessions/{sid}/ivy-mcp-2099-01-01T000000-{live_pid}.log`, which `mcp_log_path` picks by
  name (43's plan-time ruling P3; run `indexing-ready-lsp-stale-T43-GREEN-e67fb20-20261005-090539`
  failed without it). SessionEnd then SIGTERMs the sleeper, so `live_pid_outcome` reads
  `exited during the run`.
- **A case that checks a value the turn-boundary refresh writes from a server's log sends a
  second message after a `SLEEP:` line.** `statusline/sync.py` rewrites `model` and `lsp` in
  `statusline-session.json` only at a prompt and at a turn end, from the logs as they stand then.
  Sandboxed, nothing holds the first prompt for the server, so a one-message case can end before
  the log carries the token, and its check then fails on timing alone. `prewarm-model-option-on`
  and `prewarm-options-both-off` sleep 30 s before their second message: from a log's start to
  the pre-warm thread's first line, 238 saved MCP logs measured a median of 3.0 s and at most
  24.4 s. The second message narrows the race; it does not remove it.
- **`setup.copy_tree` copies a repository directory into scratch** (Statusline Repair ticket 40,
  item 5, from 31's ruling R8): `{"setup": {"copy_tree": {"protocol-testing/bgp":
  "panther/plugins/services/testers/panther_ivy/protocol-testing/bgp"}}}` — destination relative to
  scratch, source relative to the repository. **The repository** (plan-time ruling P2) is the git
  work tree the harness is launched in, followed up through `--show-superproject-working-tree` to
  the outermost one; launched from this worktree's root, that is the worktree, so a source may sit
  in `panther_ivy` or any submodule, and a run from a `git archive` still has a boundary because
  the boundary comes from the launch directory, not the harness's own. The copy holds **real
  files**: symlinks are followed, and one resolving outside the repository is refused. It leaves out
  `.ivy-index/` (a copied index would turn on `mcp/indexing-ready.py`'s offline-index signal),
  `.panther-ivy/` and `.observability/` (a copied journal or flag would feed the probe's own
  SessionStart sweeps), at any depth. It runs before `scratch_files`, which may overlay a copied
  file. Refused, before `claude` starts: a launch outside any work tree, a source outside the
  repository or not a directory, a destination leaving scratch. Pinned by
  `tests/test_wire_probe_record.py`.
- **`setup.manifest_keys` reads a requirements manifest before anything is launched**:
  `{"setup": {"manifest_keys": [{"path": "{scratch}/protocol-testing/minip/minip1_requirements.yaml",
  "key": "minip1:2.1"}]}}`. Once `copy_tree` and `scratch_files` have built the scratch tree, the
  harness parses each manifest as YAML and looks for `key` in its `requirements` mapping and
  nowhere else: an id in a comment, in a requirement's text or under another mapping is not a
  requirement. `{scratch}` and `{cwd}` expand in `path`. A missing requirement, a missing manifest
  or malformed YAML is a probe **FAIL**, never a VOID: the fixture is the plugin's own, and
  launching again would not change it. Nothing is launched, so nothing is spent. The run directory
  still holds `run.json`, with the check under `pre_launch`, and the scratch tree that was read;
  the score writes `FAIL (a pre-launch check failed; nothing was launched)`, and scoring the saved
  run again says the same. A passing check is listed with the others. A missing PyYAML refuses the
  case before anything is launched, and exits VOID. Pinned by `tests/test_wire_probe_record.py` and
  `tests/test_wire_probe_judge.py`.
- `expect.delivery` is `parent`, `subagent`, `none` (prove a rejection, or a deny — see
  `expect.deny`) or `any`.
- `expect.files` (optional) is a list of `{"path", "contains"}`: the file must exist after
  the run and contain the string. `{cwd}`, `{scratch}` and `{obs}` expand in `path`. This is how a
  hook that writes state (a journal entry, a snapshot) or an edit that must actually land
  is accepted, since PreToolUse delivery precedes the permission decision. An entry that names
  no `path` is refused when the case is resolved.
  `{obs}` is **this run's** observability directory — the one the harness passes as
  `IVY_OBSERVABILITY_DIR`, never the live tree's. A `*` anywhere in the expanded path makes the
  check glob; any one match containing the string satisfies it.
  `{run}` is the run directory itself. Its `debug.txt` logs every hook's stdout in full, so
  `{"path": "{run}/debug.txt", "contains": "…"}` asserts what a hook told the **user** (its
  `systemMessage`), which no delivery check can see (Statusline Repair ticket 15).
  An entry may instead carry `"absent": true`, asserting the path does **not** exist after the run
  (`contains` is then unread). Some rulings are that something did not happen, and a hook that
  correctly refrains from acting leaves no line to match; pair it with `env` + `setup.scratch_files`
  so the state being watched is the run's own and not the machine's.
  `{sid}` is **this run's own session id**, and expands in `contains` as well as in `path`. It is
  the opposite tool to that glob: reach for it when *whose* session wrote the file is the thing
  under test. A process writing under another session's id passes `sessions/*/` and fails
  `sessions/{sid}/` — which is how ticket 09 proved that an `lspServers` process gets no
  `CLAUDE_SESSION_ID` and tags itself with a peer's. Hook-written files (`injections.jsonl`) can use
  `{sid}`, because a hook process is handed the session on stdin; a *server* the runtime spawned
  may not be, so assert those with the glob.
- `expect.obs` (optional) is a list of `{"event", "tool", "payload_keys"}`: one row of the
  run's own observability log (`obs/sessions/<sid>/hook-events.jsonl`) must have that
  `event_type`, a `tool_name` containing `tool`, and every dotted `payload_keys` path
  present. This is how a capture change in `observability/observe.py` is accepted.
- `expect.journal` (optional) is a list of checks, each counting journal entries **by their own `type`**:

  ```json
  {"path": "{scratch}/protocol-testing/bgp/.panther-ivy/workflow-journal.yaml",
   "type": "workflow_ended", "payload": {"outcome": "expired"}, "min": 1, "max": 1}
  ```

  The file is parsed as the YAML list it is, and an entry counts when its `type` equals `type` and
  its `payload` holds every key of `payload` with an equal value. `path` expands and globs like a
  `files` path (the counts of every match are summed); `payload` is optional; `min` defaults to 1
  and `max` is unbounded unless given. It exists because `files` + `contains: "type: workflow_ended"`
  matches that text on **any** line of the file, inside another entry's payload included.
  `"min": 0, "max": 0` asserts that an entry type was **not** written. A missing file, malformed
  YAML, a document that is not a list, or no PyYAML is a failed check, never a crash; PyYAML is
  imported only here, so the harness stays standard-library-only otherwise (hook-review ticket 13).
- `expect.deny` (optional) is a list of checks, each a denied call the parent transcript must show:

  ```json
  {"tool": "ivy_workspace", "reason": "consecutive failures). Ask the user to run /mcp", "min": 1}
  ```

  It counts `tool_result` blocks with `is_error: true` whose text contains `reason` and whose call —
  paired by `tool_use_id`, never a running counter — is
  named `tool` or ends in `__<tool>`, so the bare name matches a prefixed MCP tool. `min`
  defaults to 1. It exists because a deny reaches the model as a tool result, never an injection, so
  a deny case declares `delivery: "none"` and asserts with `deny`; `is_error` is required because the
  reason text also turns up in ordinary results whenever a model reads the hook that defines it. Take
  the case's token from the reason: it has one producer, and it must not occur in anything the session
  *injects*, or `delivery: "none"` fails on it. The cases are `mcp-health-deny-after-failed-relaunch` (`mcp/health.py`,
  denied on a dead server's third strike and then over a refused sidecar port with the count still
  at 3, both servers killed and their relaunch made to fail) and, since Statusline Repair
  ticket 43, `mcp-indexing-ready-indexing-deny` (`mcp/indexing-ready.py`'s counted `[ivy-indexing]`
  deny six times, then its escape, on a seeded LSP log; `max: 6` bounds the count) and
  `mcp-indexing-ready-startup-deny` (its `[ivy-startup]` branch, on a seeded second server). They
  replace `mcp-indexing-ready-deny`, which took both branches in one run until ticket 20 voided it.
  Their ledger checks match `"hook": "mcp/indexing-ready.py", "tag": "ivy-startup"`, not
  `[ivy-startup]`: `injections.jsonl` stores the tag without its brackets, and `mcp/indexing-wait.py`
  writes `ivy-indexing` rows of its own at SessionStart. `mcp-health-refused-port-no-strike` uses
  `deny` the other way round, `"min": 0, "max": 0`: every call over its refused port is allowed.
- `expect.scored_by` (optional) is `"delivery"`, the default, or `"checks"`. A case scored by its
  checks has a probe verdict that does not read delivery: **PASS** when every check passes,
  `FAIL (a check failed)` otherwise. It needs no `tokens`, because there is no injection to
  recognise. It is refused before anything is launched when it holds no check at all (it would
  pass by asserting nothing), when it names `expect.delivery` as well, in the case or on the
  command line, or when the value is neither word. The checks are `files`, `obs`, `journal`,
  `deny`, `turns` and `tool_results`; `ready` is not one, since it can only void a run. Pinned,
  with `expect.turns`, by `tests/test_wire_probe_turns.py`.
- `expect.turns` (optional) asserts what the session said and called in **one sent message's
  turn**:

  ```json
  {"message": 2,
   "says":  [{"regex": "^READY$"}, {"contains": "No workflow is active"}],
   "lacks": [{"regex": "^Sorry", "before_first_tool_call": true, "ignore_tools": ["Skill"]}],
   "calls": [{"tool": "Agent", "input": {"subagent_type": "reviewer-agent$"}, "min": 1}]}
  ```

  `message` is the number of a sent message, from 1; a `SLEEP:`, `ARM` or `KILL:` line is not sent
  and is not counted, and a number past the messages the run sent fails as `message N was never
  sent`. The run records what it sent in `run.json` (`messages`), and the scorer
  finds each message's turn in the parent transcript by **the user row the case sent**: a prose
  message is recorded as itself, a typed line in the `<command-name>` / `<command-args>` form. A
  count of `result` events would not do, because a peer session's message takes a turn of its own
  (see the caveats). A turn ends at the next user row that starts anyone's turn, so a reply to a
  peer is in no case turn. A skill body, a tool result, a local command's caveat and output, a
  compaction summary and a classifier notice are rows the CLI writes for itself, and start no
  turn.

  - `says` items must be found in the turn's own text, and `lacks` items must not. An item is a
    `regex`, searched with `^` and `$` matching at line boundaries, or a `contains` literal, one
    of the two. Only the parent session's `text` blocks are read, never a `thinking` block, and
    each block is searched **on its own**, so a hit cites one transcript line and a pattern
    cannot span two blocks. The text is read decoded: a double quote is itself here.
  - `before_first_tool_call` limits an item to what the session wrote before the turn's first
    tool call. `ignore_tools` names calls that do not count as that first call, for a call the
    session cannot avoid making first, such as loading the skill that teaches the line under
    test.
  - `calls` counts the turn's calls of `tool` (an MCP tool by its own name, as in `deny`) whose
    `input` values each match the regex given for their key. `min` defaults to 1, and
    `"min": 0, "max": 0` asserts that no such call was made.
  - `transitions` compares what the turn says with the journal:
    `{"journal": "{scratch}/protocol-testing/<p>/.panther-ivy/workflow-journal.yaml", "last": 3}`
    reads that journal's newest `last` `phase_transition` rows by `ts` (3 by default, fewer when
    fewer exist; a path may glob), and passes when one text block of the turn names each row's
    workflow followed by its `from` and `to` phases joined by `→` or `->`, oldest first. The
    clock times the status view prints are not compared. A missing journal, or one with no
    `phase_transition` row, fails and says so.
  - `block` reads the block the loop closes a turn with (`skills/ivy/SKILL.md` § The block)
    against the turns before it. Its items are `{"check": "was_row"}` and
    `{"check": "state_row"}`, and an item holds that one key. A state row is the full form,
    `[ivy] <protocol>* · <workflow>/<specialist> · phase <n>`; the cold form
    (`[ivy] <protocol>* · idle`) names no state.
    - `was_row` passes when a `Was` row is present exactly when the turn's last state row differs
      in workflow, specialist or phase from the last state row an earlier turn of the case
      showed, and the turn's last `Was` row then names that earlier state
      (`Was   <workflow> · <specialist> · phase <n>`). A turn that printed no state row passes
      the earlier one through, so the comparison skips it. With no earlier state row there is no
      `Was` row. A turn with no state row of its own passes only with no `Was` row; the missing
      state row is a `says` item's to report.
    - `state_row` passes when the turn's last state row names the workflow and the phase of the
      turn's last terminal-state line (`[ivy-<workflow>] Phase <N> …`). A turn with no such line
      passes, and its line says so; a terminal-state line with no state row fails.
  - `any_of` replaces an entry's own items when a turn has more than one right ending: a list of
    branches, each holding `says`, `lacks`, `calls`, `transitions` and `block` items and an
    optional `name`. A branch may also hold `files` and `tool_results` checks, for what one ending leaves
    in the run and another does not: they read the whole run, as at `expect` level, their lines
    say `run-wide`, and only the branch that passes has to hold them. An entry outside `any_of`
    that holds either is refused. The entry passes when every item of one branch passes, and
    gives one line, naming the branch that passed or each branch's first failure (a branch with
    no `name` is named by its position):

    ```json
    {"message": 2, "any_of": [
      {"name": "dispatched", "calls": [{"tool": "Agent", "input": {"subagent_type": "reviewer-agent$"}}]},
      {"name": "asked", "says": [{"contains": "accept or fix"}], "calls": [{"tool": "Agent", "min": 0, "max": 0}]}]}
    ```

    An entry holds `any_of` or items of its own, never both, and a branch with no item is
    refused when the case is resolved.

  A message with no row in the transcript never ran its turn, and every item addressed to it
  fails, a `lacks` item included: an absence cannot be read from a turn that did not happen. The
  scorer reads the first session's transcript only, so a message sent after a `/clear` has no row
  there (see the caveats). A run directory recorded before the harness kept `messages` cannot be
  read by turn, and its turn items fail saying so. A malformed item is refused when the case is
  resolved.
- `expect.tool_results` (optional) asserts what a tool **answered**:

  ```json
  {"tool": "ivy_workspace", "contains": ["\"success\":true"], "in": "parent"}
  ```

  It counts the results of `tool` whose text holds **every** string of `contains`, in one and the
  same result; with no string, every result of the tool counts. `in` says whose transcript is
  read: `parent`, `subagent`, or `any`, the default. An answer sits in the transcript of whoever
  made the call, and a dispatched agent makes most of them. `min` defaults to 1. An `is_error`
  result is never counted: an errored or denied call is not an answer, and `deny` reads those.
  The check is run-wide; it does not say in which turn the answer came. **A large result is saved
  to a file and leaves only a preview in the transcript**, so a string from deep inside a large
  answer can be absent from a transcript that did receive it: pick strings from the head of the
  result, or have the case ask for a smaller answer. Pinned by
  `tests/test_wire_probe_tool_results.py`.
- `expect.ready` (optional) says what a session must show before its run can be scored at all:

  ```json
  {"servers": ["ivy-tools"], "lines": ["\\[ivy-indexing\\] MCP server ready\\. Model: ready\\."]}
  ```

  Each name in `servers` must be `connected` in the stream's `init` event, by its own name or its
  full `plugin:<plugin>:<server>` one. Each regex in `lines` must match a line of the run's
  `debug.txt`, which logs what every hook printed. A server that failed or is not listed, a regex
  no line matches, or a missing `debug.txt` makes the run **VOID**. `debug.txt` stores a hook's
  output as JSON, so **a double quote in a start line is `\"` there**: a `lines` regex is matched
  against that raw line, unlike a `turns` item. Pinned by `tests/test_wire_probe_void_causes.py`.
- A failed file, obs, journal, deny, turns or tool_results check turns a run that would have
  passed into `FAIL (delivered, but a file/obs check failed)` — a `delivery: "none"` deny case
  included, whatever the label says — or, for a case scored by its checks, into
  `FAIL (a check failed)`; the checks are listed in `verdict.json`.
- `teardown` (optional) is a list of paths relative to `cwd`, snapshotted before the run and
  restored after it — in a `finally`, so a timeout or a crash still restores. Reach for it when a
  case must exercise a real tool on a real target and therefore has to edit a **tracked** file.
  Bytes *and* `mtime` are restored: the freshness machinery reads mtime, so a file put back
  byte-for-byte under a new mtime would leave that protocol's index reading `stale_minor` until the
  next rebuild — the probe would manufacture the drift it went to measure. A path that does not
  exist is skipped rather than snapshotted, so a restore can never create a file the run should
  have. Restores are printed, so a run log shows the tree was returned to where it started.
- Pick a token that is **grep-unique plugin-wide** and that the model cannot have read from a file;
  the scorer counts `Read` calls and warns when there are any.
- Multi-turn cases use `messages`; the driver sends turn *n+1* only after turn *n*'s `result`
  event, because `--input-format stream-json` otherwise dequeues the next message mid-turn. A turn
  with no `result` within 480 s, or the case's `message_wait_s`, ends the drive, and the record
  names it under `no_result`. A
  `SLEEP:<seconds>` line pauses between turns; one whose seconds are not a finite, non-negative
  number is refused before `claude` starts.

## Caveats that voided probes before

- **A `/clear` message opens a SECOND session, and the scorer reads only the first.** `/clear` in
  `messages` re-fires SessionStart with source `clear`, which is the one way to run a SessionStart
  hook after an `ARM` line. The stream then carries a new session id, and the post-clear injections
  land in that session's transcript, `~/.claude/projects/<scratch slug>/<new sid>.jsonl`. The
  harness scores only the first session's, so a delivery after `/clear` scores
  `FAIL (emitted, not delivered)`. Grep the second transcript before believing that
  (`blind-ps-owner-undetermined-20260923-134024`, ticket 24). When the hook under test also fires
  on `compact`, send `/compact` instead: it re-fires SessionStart in the SAME session, so the
  delivery is scored (`workspace-card-owner-undetermined`, ticket 22).
- **A peer session's message reaches a probe session.** Sessions on one machine can message each
  other, and a `-p` session receives such a message like any other. It arrives in one of two
  forms: it takes a turn of its own between two of the case's messages, or it is absorbed inside
  a turn that is running. Either way the session read something the case did not send. The score
  names each one, `not sent by the case  <transcript>:<line> (own turn)` or `(inside a turn)`,
  and `verdict.json` keeps them under `not_sent_by_case`; an `(unrecognised)` entry is a typed row
  that is neither the case's nor a peer's. They are **reported and never judged**: the probe
  verdict is unchanged, and whether such a run is kept is the operator's call. Per-turn checks
  are not misled by the first form, since a turn is keyed on the case's own rows. One hazard is
  not covered: the driver sends its next message on any `result` event, so a peer's turn can make
  it send one early, and a message sent while a turn runs may never get a turn of its own.
- **An allow-list does not bound the session.** The operator profile's own `permissions.allow`
  rules apply to a probe too. A case with no `allowed_tools` can still call whatever those rules
  allow, so "the session did not call X" is not shown by leaving X off the list: assert it with
  `expect.turns` (`calls` with `"max": 0`).
- **A probe session's agents never hand back.** The agents of a scripted (`-p`) session end on plain
  text: none of the 81 counted called `SubagentHandback`, the call an interactive session's agent can
  end with. A hook that reads that call (such as `pretooluse/report-object.py`, or
  `record/return-shape.py` where it reads a critic's late reply) is not exercised by a probe: it needs
  an interactive session.
- **A prose message cannot dispatch the plugin's agents at once.** In a turn a prose message opened, a
  hook refuses every dispatch of a plugin specialist or critic, and every ivy-tools call but the one
  that writes the turn's classification row, until that row is written; an ivy-tools call also needs
  the orchestrator loaded. A case about something else opens the message with the typed
  `/panther-ivy-plugin:ivy`, which loads the orchestrator and owes no row, whatever `allowed_tools`
  lists.
- `-p` writes **no** `~/.claude/debug/<sid>.txt`; only `--debug-file` has the emission lines.
- Plan mode denies tool calls silently and the run still looks clean — the harness always passes
  `--permission-mode default`.
- `AskUserQuestion` does not exist in `-p` unless the case sets `answer_questions`; without it, a
  criterion phrased "asked the user first" is unmeasurable here. With it, the question is in the
  stream and in `run.json`, and its answer is the recommended option, never a person's choice.
- `output_style` naming the plugin is not evidence it loaded; `init.plugins` is.
- A Stop-hook emitter that ignores `stop_hook_active` re-fires every turn; the probe's own turn cap
  ends the loop, and the scorer marks the run INCONCLUSIVE rather than PASS.
- **A model-issued Write anywhere under `~/.claude/` is refused as "a sensitive file"**, even with
  `--allowedTools Write` and `--add-dir`. The harness therefore puts `{scratch}` under the user
  temp root and copies it back after the run. PreToolUse fires before that refusal, so a
  delivery-only probe still passes; a case that needs its edit to land (LSP diagnostics) does not.
- One run costs about US$0.70 on Opus at 2 turns; the plugin's SessionStart hooks and MCP server
  start-up dominate the ~60 s wall clock.

Run artefacts live under `~/.claude/panther-ivy-plugin/probes/<name>-<stamp>/`: `run.json`
(command, session id, expectations, the messages sent, the pre-launch checks, return code,
seconds), `stream.jsonl`, `debug.txt` (plus a
`latest` symlink Claude Code adds beside any `--debug-file`), `stderr.txt`, `obs/` (the plugin's
own observability log for that run), `scratch/` (copied back from the temp root), `verdict.json`.

Recorded runs (2026-09-10):

- `laws-20260910-120513`, session `43e98a4a-…` — PASS on delivery (`debug.txt:655`,
  `43e98a4a-….jsonl:53`), but the Write itself was refused as "a sensitive file" because the scratch
  was under `~/.claude/`. That refusal is why `{scratch}` now lives under the temp root.
- `laws-20260910-121343`, session `172dcf19-…` — PASS, file written,
  0 tool errors, 2 turns: emission `debug.txt:663`, delivery `172dcf19-….jsonl:51`
  (`hook_additional_context`, hookName `PreToolUse:Write`, content = scope warning + iron-law card).
- `unknown-key-20260910-124020`, session `ae4ca6ab-…` — the measurement that decided ticket 07's
  guard (no hook under test, `expect.delivery=none`): the model sent `ivy_workspace` with an
  undeclared `protocol` key (stream `:41`), the server dropped it and answered PASS on the workspace
  it already had (stream `:46`).
- `unknown-params-20260910-125531`, session `94ff008b-…` — PASS: `mcp/unknown-params.py` delivered
  the `[ivy-params]` card (emission `debug.txt:719`, delivery `94ff008b-….jsonl:62`); obs rows `:3`
  (PreToolUse `tool_summary.tool_input.protocol`) and `:4` (PostToolUse `outcome.status`,
  `_context.workspace`, `tool_input.action`).
- `verify-journal-unscoped-20260910-130133`, session `fce7f136-…` — PASS: minip's journal `:73`
  gained `isolate: '*'` (FAIL/`diagnostic_error`: minip's model does not load), `render/tool-result.py`
  delivered its verdict line (`debug.txt:929`, transcript `:102`), obs row `:6` has `outcome.status`,
  `outcome.reason`, `tool_input.timeout`. The first attempt of this case
  (`…-125621`) FAILED on its own expectations — it expected the INCOMPLETE wording and a `_context`
  the sidecar-delegated verify never carries — and was corrected, not the code.
- `contract-check-exit-2-20260921-102049`, session `4308373c-…`, CLI 2.1.278 (hook-review ticket
  25) — **exit 2 from a SessionStart hook does NOT block.** Run with `--plugin-dir` at a frozen
  copy (manifest and the stripped contract kept beside the run)
  whose `journaling-contract.md` lacked `## 9. Failure modes`: `contract-check.py` exited 2; the
  runtime wrote `debug.txt:334` `"Hook SessionStart:startup (SessionStart) error:` with the stderr,
  a stream `hook_response {exit_code: 2, outcome: "error"}` and a transcript attachment of type
  **`hook_non_blocking_error`** (`exitCode: 2`, stderr kept); the plugin loaded (`init.plugins`),
  ivy-tools and serena `connected`, ten later SessionStart hooks succeeded, `obs` recorded
  `source: startup`, the model answered `READY`. No `hook_additional_context` carried the failure,
  so the model never saw it. The case measures nothing against the live plugin (the hook passes).
- `tree-check-broken-20260921-114753`, session `3548d75c-…`, CLI 2.1.278 (hook-review ticket 10,
  the safety gate's acceptance) — **PASS: the tree check's finding reaches the model.** Run with
  `--plugin-dir` at a frozen copy in which
  `hooks/scripts/mcp/activity.py` had an undefined name injected into `main()`:
  `session/start/check-hook-paths.py` emitted `[ivy-tree] BROKEN (1): hooks/scripts/mcp/activity.py
  — undefined name 'undefined_probe_name_zq' (line 26) -> model 228 B` (`debug.txt:440`) and the
  parent transcript carries the finding as `hook_additional_context` (`:23`) beside the
  `hook_system_message` and `hook_success` records; the model answered `READY`. The first attempt
  (`…-114634`) scored `FAIL (emitted, not delivered)` on a wrong token — `[ivy-tree] BROKEN` is the
  systemMessage's prefix and the model block never carries it — and was corrected in the case, not
  the hook. The case measures nothing against the live plugin (the tree is clean).
- `compact-sweep-scope-PREFIX-20260921-123556` (session `0d236784-…`, **FAIL**, the pre-fix copy)
  and `compact-sweep-scope-20260921-123826` (session `308025ab-…`, **PASS**, the live tree) —
  hook-review ticket 34's acceptance, red then green under the ticket-13 ruling. The case now arms
  a hanging `ps` in turn 1 and asserts the dead-PID file written after startup is **kept** across
  the compaction (ruling 2: unlink only on a definite `dead`; `unknown` keeps). Against a frozen
  copy whose two cleanup hooks were restored from plugin `c119c93` (the last pre-landing commit),
  `is_pid_alive` read the hung `ps` as death and the file was gone (`mcp-probe-dead-999999.pid:
  missing`); against the landed tree it survived and the compact-time line reported it kept.
  Both runs delivered `workspace/detect.py` on `startup` and `compact`. **`cleanup/ivy-lsp.py`
  (SessionEnd) has no wire evidence and cannot have any here: 0 of 48 recorded headless runs ever
  fired a SessionEnd hook** — its acceptance is `tests/test_cleanup_ownership.py` and the flipped
  `tests/test_cleanup_ivy_lsp.py::test_never_touches_port_files_or_health_state`.
- `mcp-indexing-ready-deny-20260921-1815` (session `f316c28c-…`, **PASS**, US$0.70; the case is
  retired since Statusline Repair ticket 43, replaced by `mcp-indexing-ready-indexing-deny` and
  `mcp-indexing-ready-startup-deny`) and
  `mcp-health-deny-20260921-1820` (session `d9b0a93f-…`, **PASS**, US$0.79). These are hook-review
  ticket 14's runs of the two deny cases ticket 13 wrote, against the live tree at plugin
  `3b92e1d`. The run artefacts are not
  part of the published plugin.
  - **`indexing-ready.py`: both deny branches reach the model as tool results.**
    `MCP server is still starting up` (transcript `:83`) and `LSP is still indexing the workspace`
    (`:131`). Both `injections.jsonl` rows are present (`:4` `ivy-startup`, `:5` `ivy-indexing`),
    and the outcome record reads `deny` twice (16:15:52Z and 16:15:58Z). These are the first `deny`
    rows any plugin-owned surface has held; the live sessions' records hold 0.
  - **`health.py`: calls 1 and 2 are allowed with the liveness hint, call 3 is denied.** The
    denial reads `…consecutive failures). Ask the user to run /mcp` (`:235`). The outcome record
    reads `context`, `context`, `deny`.
  - **The open question is answered: yes.** The ivy-tools server starts from a scratch cwd and
    exposes `ivy_workspace`; the model loaded it through `ToolSearch` first.
  - **Containment held.** Both runs' `cleanup/stale-pids.py` ended `noop` (22 ms and 28 ms), there
    are no `Killing orphaned` lines, and every peer session stayed alive. The SessionEnd hook
    reported `no MCP server owned by session …`.
- `contract-check-exit-2-PREFIX-20260921-144634` (session `b62763ba-…`, **FAIL (emitted, not
  delivered)**, a frozen pre-fix copy with `## 9. Failure modes` stripped) and
  `contract-check-exit-2-FIXED-20260921-144642` (session `a7345804-…`, **PASS**, the landed tree
  frozen with the same header stripped) — hook-review ticket 32's acceptance for
  `journaling/contract-check.py`, red then green. The case now expects `delivery: parent` and
  carries two tokens, one per channel: the pre-fix hook wrote its finding to stderr only (recorded
  as `hook_non_blocking_error`), the landed hook returns 0 and the missing-header text reaches the
  parent transcript as `hook_additional_context` (`:23`) under `hook_success`. A first green
  attempt (`…-FIXED-20260921-144440`) scored FAIL on the user-line token alone although the
  delivery was present — the second time that day a token lived in the wrong channel; the case
  was corrected, not the hook.
- `indexing-ready-lsp-stale-PREFIX-20260921-144541` (session `24cec01b-…`, the pre-landing
  freeze) and `indexing-ready-lsp-stale-FIXED-20260921-144719` (session `18cba0c7-…`, the landed
  tree) — ticket 32 site 3, `mcp/indexing-ready.py`'s advisories move from `[ivy-health]` to
  `[ivy-ready]`. Both score PASS (`delivery: none`); the evidence is the stream's emission line:
  `[ivy-health] MCP server status uncertain -> model 96 B` before, `[ivy-ready] MCP server status
  uncertain -> model 95 B` after. The case's `MCP up, LSP log stale` branch was not reached in two
  attempts (`…-PREFIX-20260921-144158` never left the startup-grace deny; the readiness signals
  read the live server's own log, not the seeded one) and stays unit-tested. Statusline Repair
  ticket 43 rewrote the case on real servers, with no seed, to reach that branch (its runs are
  recorded under ticket 43 below).
- `hook-outcomes-paired-PREFIX-2` (session `5cf618d7-…`, started 2026-09-21 14:13:25 UTC, the
  pre-landing freeze `frozen-post32-stripped`) and `hook-outcomes-paired-FIXED-1` (session
  `62c1df5e-…`, 14:14:07 UTC, a freeze of the landed tree at plugin `e0dc820` plus the reader) —
  hook-review ticket 37, the outcome record. Same two-turn case both times: FAIL on the freeze
  (all three `hook-outcomes.jsonl` checks `missing`, while the obs check proves the
  `ivy_workspace` call happened), PASS on the landed tree (`hook-outcomes.jsonl:1` start row,
  `:2` an end row with an outcome, `:50` `mcp/health.py`'s PreToolUse row naming
  `tool: mcp__…ivy_workspace`). A first attempt, `hook-outcomes-paired-PREFIX-1-tool-unavailable`
  (14:09:32 UTC, one turn), is kept as the reason the case has two turns: the ivy-tools server was
  still `pending` at init, `ivy_workspace` was not in the model's tool list, and it refused —
  correctly. **The reader's first real input** (`scripts/render-hook-outcomes.py --file …`):
  34 runs, 68 rows, every start paired with an end, 0 unfinished, 0 late, **1 failed —
  `mcp/plan-approved-watermark.py` `SILENT`**, the row ticket 28's "every exit path emits" now
  measures against. Per hook: `mcp/indexing-wait.py` 20,364 ms (registration 30 s),
  `session/start/check-hook-paths.py` 434 ms (registration 5 s), everything else under 70 ms;
  `observe.py` renders as six `(hook, argv)` lines, one per `--event`. `delivery: none`, no
  token: the record is a file, so the files checks carry the verdict.
- `hook-outcomes-paired-POST28-1` (session `9d7920dc-…`, started 2026-09-21 16:46 UTC, a freeze
  of the tree at plugin `c6e2b5c`) — hook-review ticket 28's acceptance measure. PASS, and the
  record rendered through `scripts/render-hook-outcomes.py` reads **34 runs, 0 failed, 0
  unfinished, 0 late**: the same case on the 37 tree (`…-FIXED-1`, above) had one `SILENT` run,
  `mcp/plan-approved-watermark.py`, which now emits on every exit. 0.55 USD.
- `agent-dispatch-builtin-stop-PREFIX-1` (session `49769ee2-…`, the 37 tree) and
  `agent-dispatch-builtin-stop-FIXED-1` (session `59f70541-…`, the 28 tree) — ticket 28 site 5,
  `record/agent-dispatch.py`. Both PASS (`delivery: none`), and neither reached the branch the
  case was written for: the headless runtime (2.1.278) sent `agent_type: "Explore"` on the
  built-in agent's SubagentStop, so the hook took the generic bucket both times (`[ivy-noop] not
  a plugin specialist (Explore)`). The empty-`agent_type` shape the ruling rests on was measured
  only in an interactive session (8 of 11 stops); which dispatches carry it is an open question
  on ticket 42, and the built-in arm stays unit-tested. 0.55 + 0.54 USD.
- `unfinished-run-noticed-PREFIX-1` (session `879ba99c-…`, started 2026-09-22 07:18:06 UTC) and
  `unfinished-run-noticed-FIXED-1` (session `48e5484f-…`, 07:18:36 UTC) — hook-review ticket 38,
  unfinished-run detection, both against PATCHED freezes: a copy of the plugin whose `hooks.json`
  registers `hooks/scripts/probe/sleepy.py` (sleeps 3 s through `run_hook_main`) on SessionStart
  with `"timeout": 1`, never the live manifest. FAIL on the pre-38 tree (the fixture's start row
  is at `hook-outcomes.jsonl:1`, no `overdue` row, no delivery), PASS on the landed tree: the
  `overdue` row at `:23`, the user line `[ivy-hook] UNFINISHED probe/sleepy.py SessionStart: did
  not finish within its 1 s budget` on the UserPromptSubmit envelope, and the notice
  `[ivy-hook] probe/sleepy.py did not finish on UserPromptSubmit within its 1 s budget: its gate
  or effect did not happen` delivered to the parent transcript. Rendered through
  `scripts/render-hook-outcomes.py`: `UNFINISHED - found 07:18:57 by observability/observe.py,
  1 s budget`. No `expect.event` pin, because ruling 2 has no margin and the first eligible
  reconcile may be UserPromptSubmit or the Bash call's PreToolUse. 1.05 + 0.86 USD.
- `build-state-layer-PREFIX-20260922-0950` (session `412eddc5-…`, **FAIL**) and
  `build-state-layer-FIXED-20260922-0953` (session `07437f7e-…`, **PASS**). This is hook-review
  ticket 43's acceptance: the hooks read the build state from `build-state.yaml`, the file the
  engine writes.
  - **The FAIL run** used a freeze of plugin `b18e847`, the last pre-43 commit that touched hooks.
    G2 fired and wrote `gate_dispatched {gate: g2, layer: null}` with no `methodology`: the defect,
    live since 2026-05-01.
  - **The PASS run** used the landed tree. The same seed gave `gate_dispatched {gate: g2, layer:
    bgp_probe_layer, methodology: nct}`.
  - **Both runs.** Each seeds a scratch `protocol-testing/bgp/` with an `active-workflow` of
    `workflow: scaffold`, the value the registry gated G2 on at the time, and a bgp-shaped
    `build-state.yaml`, then Writes the layer file. `delivery: none`, because `expect.journal`
    carries the verdict. Containment held in both: `stale-pids.py` killed nothing (`4 live, 0
    orphans killed` in the first; in the second, one stale log symlink unlinked), and the SessionEnd
    hook left 4 foreign servers running. 0.98 + 0.98 USD.
- `turn-end-clean-false-PREFIX-1` (session `3092e073-…`, started 2026-09-22 08:38:37 UTC) and
  `turn-end-clean-false-FIXED-1` (session `dc8e02c2-…`, 08:39:02 UTC) — hook-review ticket 29,
  `turn_end.clean` derived from the outcome record. Both against PATCHED freezes carrying
  `hooks/scripts/probe/crashy.py` (raises inside `main` through `run_hook_main`) on SessionStart,
  never the live manifest; two-phase on `turn-end-recorded.json`'s seed. FAIL on the 38 tree: the
  crash end row is in the record (`hook-outcomes.jsonl:12`) and the journal still says
  `clean: true` — the literal. PASS on the landed tree: `clean: false` at
  `workflow-journal.yaml:11` beside the same crash row (`:14`), and the Stop line names the
  reason. 1.48 + 1.49 USD (two phases each).
- Hook-review ticket 31's four pairs (2026-09-22; RED against a `git archive` extraction of
  committed HEAD `ac98a6b`, never the live tree, which held ticket 30's landing throughout; GREEN
  on the landed tree). Every case carries a `files` check on the run's own `stream.jsonl`, because
  the harness does not gate a `delivery: none` case on its tokens and counts a parent delivery only
  when a token sits inside an injected context — the file check is what makes RED and GREEN
  mechanical.
  - `summary-lists-modified-ivy-HEAD-1` (session `4318ceae-…`, done by 13:26:52 CEST) and
    `summary-lists-modified-ivy-FIXED-1` (`9854e9de-…`, 14:48:08 CEST) — `render/summary/main.py`.
    Run with `--cwd` = the worktree root; the model edits the one-line tracked
    `protocol-testing/bgp/bgp_stack/bgp_community.ivy` and `teardown` restores bytes + mtime. FAIL:
    `[ivy-noop] no .ivy files modified this session` at Stop (outcome record `noop`) after a real
    `.ivy` edit in the real topology. PASS: `[IVY SESSION SUMMARY] 1 .ivy file(s) modified, all pass
    basic structural checks.` 1.27 + 1.27 USD.
  - `annotation-cites-overlay-HEAD-2` (`71cbcc02-…`, 13:26:22 CEST; `HEAD-1` was the same run
    without the file check and read PASS by construction) and `annotation-cites-overlay-FIXED-1`
    (`649e0a5c-…`, 14:46:59 CEST) — `render/workflow-aware-annotation.py`. FAIL: `[ivy-state]
    orientation hint surfaced for non-workflow .ivy edit`, no path. PASS: `[ivy-state] recorded
    test_file probe.ivy to <scratch>/statusline-cache/…/sessions/649e…/overlay.json`. 1.30 + 1.57 USD.
  - `style-ignores-peer-row-HEAD-2` (`554bd1ea-…`, 13:31:22 CEST; `HEAD-1`, `3135600f-…`, the
    same result under the pre-final token) and `style-ignores-peer-row-FIXED-1` (`f8cf6b61-…`,
    ~14:49 CEST) — `prompt/style.py`, two-phase. FAIL: the peer-stamped row surfaced,
    `[ivy-return] Unresolved` present at `stream.jsonl:28`, and the model quoted it. PASS: the
    overlay composed for our own flag (the delivery), the stream lacks the needle, the model answered
    `CLEAN`. 2.73 + 2.72 USD (two phases each).
  - `injection-ledger-31-HEAD-1` (`8d3ecd48-…`, 13:28:19 CEST) and `injection-ledger-31-FIXED-1`
    (`1165f5dd-…`, ~14:47 CEST) — `prompt/using-plugin.py`, the existing case extended by one
    reply line. FAIL: the model quoted `` `NO_FIX_WITHOUT_VERIFY` (verify) `` four times. PASS:
    `(refine)` four times. 1.36 + 1.36 USD.
- Hook-review ticket 39's two pairs (2026-09-22; RED against a `git archive` extraction of
  committed HEAD `d79d13c` while ticket 33 held the hooks tree, GREEN on the landed tree). Both
  run inside scratch with the cache root redirected (`PANTHER_IVY_STATUSLINE_CACHE_ROOT`, which the
  harness now sets for every case) and are
  seeded through `setup.scratch_files`, so neither needs a seed phase; both are `delivery: none`
  with the `files` checks as the verdict.
  - `cache-shared-sections-HEAD-1` (session `43577db0-…`, done by 15:08:36 CEST) and
    `cache-shared-sections-FIXED-1` (`2a27df8d-…`, 16:31:15 CEST) — `mcp/health.py` and the
    renderer, R2. `.ivy-workspace-state.json` selects `bgp`; a Bash warm-up, then one
    `ivy_workspace` call whose PreToolUse runs the writer. FAIL: the `mcp` section landed in
    `bgp/statusline.json` (present, expected absent). PASS: `default/statusline.json` holds it and
    no `bgp/` partition exists. 0.95 + 0.99 USD.
  - `cache-sweep-and-legacy-HEAD-1` (`15fa6795-…`, ~15:08 CEST) and
    `cache-sweep-and-legacy-FIXED-1` (`f4bf64cf-…`, ~16:31 CEST) — `workspace/detect.py` (R7)
    and `statusline/sync.py` (R4), one SessionStart. `IVY_WORKSPACE_ROOT=/tmp/probe-39-workspace`
    pins the digest `babfcaa390f7` so the legacy file can be seeded at the path the migration read.
    FAIL: `deadbeef0001/` (a dead recorded root) survived and the legacy `babfcaa390f7/statusline.json`
    was moved under `default/`. PASS: the dead directory is gone, `deadbeef0002/` (no recorded root)
    stays, the legacy file is untouched, and the line reads `[ivy-cleanup] swept 0 observability
    session dir(s), 0 statusline overlay dir(s), 1 dead workspace cache(s)`. 0.79 + 0.80 USD.
- Hook-review ticket 40, `workflow-flag-malformed` (2026-09-23; every run against a `git archive`
  extraction, never the live tree, which two peers held). Runs inside scratch with
  `IVY_WORKSPACE_ROOT={scratch}`, seeded through `setup.scratch_files` with a `bgp` selection and a
  flag whose `started` is an unterminated quote; `delivery: parent` on the token `Workflow flag
  MALFORMED`.
  - `workflow-flag-malformed-RED-68443a4` (session `30753d00-…`, started 11:04:11 UTC) — FAIL on
    the pre-40 tree: the card read `Workflow: none active.`, the defect ticket 19 found.
  - `workflow-flag-malformed-GREEN-68babe5` (`735261c1-…`, 11:04:48 UTC) — PASS on the first
    landing, but the line was cut at its 200-character cap inside the file path PyYAML embeds in
    its message (`… while scanning a quoted scalar in "/var/fold…`), so the problem never showed.
    That run is why the validator now reports PyYAML's problem and position.
  - `workflow-flag-malformed-GREEN-0ead271` (`234c9c2a-…`, 11:15:17 UTC) — PASS on the landed
    tree: `Workflow flag MALFORMED: YAML parse error: found unexpected end of stream at line 3,
    column 28 (<path>).` Two earlier PASS runs with the same line were taken on the landing's
    private commits before it was rebased onto the peers' `fc03557`, `b97b457` and `0138da9`
    (`…-GREEN-be47552`, `…-GREEN-2636e16`); those SHAs are not on any branch. In every run the
    flag survived (the card reports, it does not clear) and the sweep killed nothing. Five runs at
    0.42 USD each.
- `gate-fanout-unreadable-RED2-e94f204` (session id in that run's `run.json`, 2026-09-23) —
  hook-review ticket 42's acceptance for the gate fan-out rulings, **RED captured, GREEN
  pending**. Run with `--plugin-dir` at a fixture-patched freeze of plugin `e94f204`, the last
  pre-landing commit. The three G2 critics replied `VERDICT_SOUND`, `VERDICT_SOUND` and "The layer
  looks fine.". The pre-landing `record/return-shape.py` (SubagentStop) journalled the prose reply
  as `error{pattern: return_shape_violation}` and never tallied it, so the g2 tally stopped at 2 of
  3 and **no `gate_verdict`** was written. Harness verdict `FAIL`, on the journal check and on the
  `UNREADABLE` file check. GREEN — one `gate_verdict` g2 SOUND 2-of-3 whose tally carries
  `UNREADABLE`, and the `[ivy-gate]` line in the parent transcript — is owed on a freeze of the
  landed tree carrying the same fixture.
  - **A critic refuses a reply forced by its dispatch prompt**, so a tally probe needs a fixture
    patch. Told to "reply with exactly …", all three critics of the first attempt answered that
    the instruction was not from their user, reviewed the scratch themselves and returned real
    tokens. The fix is a paragraph in `agents/g-fidelity-critic.md` **of the freeze only, never
    the live tree**: the keyword `FIXTURE-SOUND` in the prompt selects a fixed `VERDICT_SOUND`
    reply, `FIXTURE-PROSE` a prose reply with no token. Apply it identically to the RED and the
    GREEN freeze; it changes the critics' replies, never the hooks under test.
- Hook-review ticket 44, `tree-check-attribution` (2026-09-29; both runs against `git archive`
  extractions with ONE identical breakage appended to `hooks/scripts/record/askuserquestion.py` —
  an unused function returning the undefined name `undefined_probe_name_zq` — so the tree check
  finds a break the probe's read-only `grep -c "def " hooks/scripts/record/turn-end.py` did not
  cause; `ANTHROPIC_MODEL=claude-opus-5`; the outputs are not part of the
  published plugin).
  - `tree-check-attribution-RED-25e66e0` (session `2995d803-…`) — FAIL on the pre-landing tree:
    the PostToolUse block delivered to the parent read ``Your edit to `grep -c "def "
    hooks/scripts/record/turn-end.py` left the hooks tree broken. Repair it before continuing:``
    (ledger row `emitted: true`, `delivers_to: parent`) — the defect ticket 24 measured, on the
    wire. 0.46 USD.
  - `tree-check-attribution-GREEN-82da8d4` (`c1605727-…`) — PASS on the landed tip: the block
    (transcript line 63) names the call as "only the trigger, not a proven cause", lists the
    broken script with its line, and says "Each of these may predate this call, follow from it,
    or be another session's in-flight edit. Repair only a file this session changed; for any
    other, tell the user and do not edit it". 0.57 USD. In both runs the SessionStart sweep killed
    nothing (`0 orphans killed` / one stale log symlink unlinked).
- Statusline Repair ticket 19, `cache-shared-sections` re-seeded and retargeted (2026-10-03; RED
  against a `git archive` extraction of `c52cf9d`, the commit before 19's first landing; GREEN
  against one of the landed tip `2cfe261`; sandbox off, `TMPDIR` nested four empty levels deep).
  - `cache-session-sections-RED-c52cf9d-20261003-083835` (session `cecd2223-…`) — FAIL on the
    pre-19 tree: health.py's line names `default/statusline.json`, which holds `mcp` (`up`) and
    `lsp`. 0.41 USD.
  - `cache-session-sections-GREEN-2cfe261-20261003-083918` (`c2c623b4-…`) — PASS: the line reads
    `[ivy-health] OK; recorded mcp status to …/sessions/c2c623b4-…/session.json`, `default/`
    lacks `mcp`, no `bgp/` partition, and the session's directory is gone after the run. 0.41 USD.
  - **Both verdicts are a rescore** of the saved runs (copies with the case's corrected `expect`
    in `run.json`; the raw `debug.txt` and scratch copies untouched). As first run, the case
    asserted the session file after the run, and the GREEN run failed on it: the SessionEnd
    hook had removed it, as 19 intends (`; statusline session file removed` in the same
    `debug.txt`). The case now asserts the hook's line instead. The `unknown` branch is not
    reachable here — this run's own MCP server writes this session's PID file, so Tier 1 reads
    it alive and records `up` — and stays evidenced by unit tests, as do latency and the
    indexing-ready escape (their wire probes OWED).
- Statusline Repair ticket 42, `health-liveness-unknown` re-seeded and `mcp-health-deny` rebuilt on
  real servers (2026-10-05; every run against a `git archive` extraction under
  `/private/tmp/claude-501/`, launched from the worktree root, sandbox off). These cases
  characterise behaviour that already exists, so there is no RED tree: each GREEN is paired with a
  mutant extraction that must fail.
  - `health-liveness-unknown-T42-GREEN-665e26d-20261005-080923` (session `74dbe70a-…`) — PASS: the
    `unknown` branch on the wire for the first time. The hint's unknown-only clause was delivered,
    `debug.txt:953` reads `[ivy-health] liveness unknown (Tier 1 undetermined; no port file for the
    TCP check); recorded mcp status to …/sessions/74dbe70a-…/session.json`, the hint named 2 PID
    files (the real server's and the armed one), and the armed file was kept. 0.73 USD.
  - `health-liveness-unknown-T42-MUT-665e26d-20261005-081104` (`99fcc40e-…`) — FAIL on the
    `debug.txt` check alone, the summary's wording changed in `mcp/health.py`; the mutant's line
    stands where the GREEN's did. 0.37 USD.
  - `mcp-health-deny-T42-GREEN-665e26d-20261005-081228` (`6f8387a7-…`) — ended at `KILL:lsp` with
    no PID file: its turn 1 Read the `.ivy` file, and a Read starts no LSP (`debug.txt`: the Read
    took 13 ms and no server start followed). The case now Writes (`4e729e6`). 0.35 USD.
  - `mcp-health-deny-T42-GREEN-4e729e6-20261005-081815` (`2a6495b4-…`) — PASS: the Write started
    the LSP (PID 67018), its sidecar wrote `ivy-mcp-e449fb138a90.port` (port 19851) at 08:18:57,
    `KILL:lsp` SIGKILLed it, and the three calls met the port 15.2, 25.3 and 37.7 s old; the third
    was denied (`…jsonl:189`). The MCP server's `workspace=`, the LSP PID file's hash and the port
    file's hash are all `e449fb138a90`, the sidecar side's first wire evidence. 0.47 USD.
  - `mcp-health-deny-T42-MUT-4e729e6-20261005-082036` (`17e75ee6-…`) — FAIL, 0 denies, with
    `MAX_CONSECUTIVE_MCP_FAILURES = 4`: three failing calls were met (port 22.3, 34.5 and 46.7 s
    old) and none reached the threshold. 0.50 USD.
  - **Found:** on the two allowed failing calls, health.py's user line reads `[ivy-health] 0 recent
    errors (0 crashes / 0 timeouts / 0 connection / 0 other); recorded mcp status to …` — it never
    says the liveness check failed; only the model's hint does (`health.py:227-241`). **Landed by
    Statusline Repair ticket 60 (2026-10-06):** the line now reads `[ivy-health] liveness check
    FAILED: this workspace's MCP sidecar port refuses connections (tcp-unreachable; strike 1 of
    3); recorded mcp status to …`, and this case checks it in `debug.txt`. A refused port takes no
    strike now: the case, renamed `mcp-health-refused-port-no-strike`, checks that all three calls
    are allowed, and `mcp-health-deny-after-failed-relaunch` reaches the deny.
- Statusline Repair ticket 43, `mcp/indexing-ready.py`'s three readiness branches re-seeded
  (2026-10-05; every run against a `git archive` extraction under this session's scratchpad,
  launched from the worktree root, sandbox off). Each case seeds what a probe cannot get from a
  real server: this session's LSP log (plan-time ruling P1) and the MCP log the hook reads (P3).
  There is no RED tree, so each GREEN is paired with a mutant extraction that must fail. Seven
  runs, US$4.84.
  - `indexing-ready-lsp-stale-T43-GREEN-e67fb20-20261005-090539` (`8dfde592-…`) — FAIL, the
    unpredicted one: it relied on the case's `IVY_LSP_PREWARM_MODEL=0`, which `.mcp.json`'s
    pinned `"1"` overrides. The real server logged `[INDEX-MODEL-READY]` 6.5 s after start, and the
    call was allowed on `[ivy-ready] MCP semantic model pre-warmed`. The MCP seed (`a1fa503`)
    followed by the user's ruling P3. 0.69 USD.
  - `indexing-ready-lsp-stale-T43-GREEN-cfeb6bb-20261005-091141` (`2cd94fa5-…`) — PASS:
    `debug.txt:1012` reads `[ivy-ready] MCP up, LSP log stale — allowing` over the seeded MCP log.
    0.68 USD.
  - `mcp-indexing-ready-startup-deny-T43-GREEN-cfeb6bb-20261005-091229` (`ef62b857-…`) — PASS:
    one call denied `MCP server is still starting up` (`…jsonl:78`), and an `ivy-startup` ledger
    row. 0.38 USD.
  - `mcp-indexing-ready-indexing-deny-T43-GREEN-cfeb6bb-20261005-091329` (`6f712cb0-…`) — PASS:
    exactly six denies `LSP is still indexing the workspace` (`…jsonl:76`), then
    `[ivy-indexing] allowing after 7 denials` (`debug.txt:2041`), an `ivy-indexing` ledger row, and
    the escape's record in the printed session file,
    `lsp:{status:indexing,indexing:{phase:scan,done:33,total:646}` (`stream.jsonl:139`) — the
    six-denial escape on the wire for the first time (owed since ticket 19). 1.03 USD.
  - `mcp-indexing-ready-indexing-deny-T43-MUT-cfeb6bb-20261005-091554` (`7b6b5687-…`) — FAIL with
    `_DENY_THRESHOLD = 7`: seven denies against `max: 6`, and no escape line. 0.99 USD.
  - `mcp-indexing-ready-startup-deny-T43-MUT-cfeb6bb-20261005-091725` (`18223c5a-…`) — FAIL with
    `_STARTING_GRACE_S = 0`: no deny and no `ivy-startup` row. 0.54 USD.
  - `indexing-ready-lsp-stale-T43-MUT-cfeb6bb-20261005-091807` (`94e79ec6-…`) — FAIL with the
    advisory reworded: the debug check misses, and the mutant's `LSP MUTANT stale` stands where the
    GREEN's line did. 0.53 USD.
  - **Every `live_pid` sleeper** of the six `cfeb6bb` runs `exited during the run (returncode
    -15)`: SessionEnd's `cleanup/ivy-lsp.py` SIGTERMed the process the seeded PID file named, as the
    cases' descriptions predict.
  - **Containment.** No probe log names a port file. The live `/tmp/ivy-mcp-468dbde5ba31.port` was
    rewritten once during the runs, at 09:10:37, by a peer session's own LSP
    (`ad634fac-…/ivy-lsp-2026-10-05T091033-77375.log`: `MCP port file written … (port=19852)`). No
    probe session id appears in the live statusline cache or the live `.observability/`.
  - **Before any paid run, the three layouts and their three mutants were rehearsed offline**
    against the hook, using live sleepers and a model-warm MCP log. The rehearsal found that the
    library stamps `last_checked_at` after the escape's counts, so the session-file needle stops at
    the counts.
- Statusline Repair ticket 44, `mcp-pretooluse-after-mcp-death` — **`KILL:mcp`'s first wire runs**
  (2026-10-05, from the working tree, sandbox off; cap US$3 for 3 runs, US$1.41 spent). The
  question was whether a tool call still reaches PreToolUse once this session's **stdio MCP
  server** is dead. **In a headless session it does — and the call does not fail at all.** No
  mutant tree: the case characterises the runtime, not the plugin, so a FAIL would have been the
  measurement's other branch (`absent`/obs/token each classify one reading; see the case
  description).
  - `mcp-pretooluse-after-mcp-death-T44-fb7c03f-20261005-103113` (`cceb9cf0-…`) — PASS, and
    `KILL:mcp` worked first time: one live match, this run's own id
    (`SIGKILLed PID 71521 (mcp-a4008ffc3053-cceb9cf0-…-71521.pid)`). All three
    `ivy_workspace` calls returned ordinary non-error payloads (FIRST / SECOND / THIRD, never
    `UNAVAILABLE`), and `health.py`'s three outcomes were `message` / `context` / `noop`.
    **Gap:** scratch had no `protocol-testing/`, so no Workspace root resolved and every line ended
    `mcp status not recorded (no workspace root)` — no bar state measured. 0.75 USD.
  - `mcp-pretooluse-after-mcp-death-T44-73c00a0-20261005-104018` (`c14f02a1-…`) — PASS, the gap
    closed by `protocol-testing/.keep` plus a last Bash turn that prints the session file (the
    route `cache-shared-sections` takes, SessionEnd having removed the directory). Same three
    outcomes at `08:40:25.003` / `08:40:34.004` / `08:40:38.439`; the printed record reads
    `mcp:{status:up, last_checked_at:2026-10-05T08:40:38.434980+00:00}`. 0.66 USD.
  - **Found: in a headless session Claude Code relaunches a dead stdio server, lazily, on the
    next call.** Its own lines for `plugin:panther-ivy-plugin:ivy-tools` in `debug.txt`: `UNKNOWN
    connection closed after 7s (cleanly)` then `Cleared connection cache for reconnection` at
    08:40:26.58, 1.6 s after the kill — and nothing more until `Starting connection` at
    **08:40:34.012**, when the next call needs it, `Successfully connected (transport: stdio) in
    547ms`. A second MCP log of the same session sits beside the first in both runs. Not from
    these runs: an interactive session relaunches none, and its ivy-tools stay missing until the
    user reconnects the server with `/mcp`.
  - **Found: a PreToolUse hook runs BEFORE that reconnect**, which is the only reason a crash
    in a headless session is ever recorded for the bar. The proof is the token, not a clock: Tier 1
    found every PID file dead and unlinked it, which it could not have done had the relaunched
    server already written its own. The two timestamps agree (`health.py` 08:40:34.004, Claude Code
    08:40:34.012) but are two writers on two clocks, 8 ms apart — inside skew, so cite the order,
    not the interval. The first post-crash call records `down`; the next reads the relaunched
    server's live PID file and records `up`, so the breaker's counter reaches 1 and is reset. The
    `unknown` branch is never reached.
  - **A `noop` outcome is readable evidence of a branch.** `additional_context` is never
    deduplicated and the ledger held exactly one health injection per run, so call 3's hint was
    `None`; its summary was suppressed as equal to the **cached** line, which was still call 1's
    `OK` because the hint path returns before touching the slot (`io.py:1234-1240`).
  - **Confirms ticket 60 on the wire again:** call 2's user line reads `0 recent errors (0 crashes
    / 0 timeouts / …)` while recording `down`. Since ticket 60 landed (2026-10-06) that line reads
    `liveness check FAILED: this session's MCP server process is dead (died; strike 1
    of 3)`, read on the wire by 60's second run below.
  - **Containment.** The PID directory was empty after both runs (the case's `absent` check) and
    each run's `{scratch}/run/` held only its `.keep` — no sidecar port file, as expected: a stdio
    MCP server has none, and no `.ivy` write started an LSP. The plugin repo carried no probe
    residue afterwards. `ivy-lsp` was **not** clean, by a peer's live work (`compiler_manager.py`,
    `ir.py`, `iut_testing.py` and two tests, uncommitted at 10:44 CEST); nothing in these runs
    writes ivy-lsp source, and those files were left untouched.
- Statusline Repair ticket 60, the failed check's line read on both failure kinds (2026-10-06; two
  runs, each against a `git archive` extraction under the session's scratchpad, launched from the
  worktree root, sandbox off; 1.05 USD). The line is new wording over paths tickets 42 and 44
  already proved, so the "before" readings are their recorded runs
  (`mcp-health-deny-T42-GREEN-4e729e6-20261005-081815` and
  `mcp-pretooluse-after-mcp-death-T44-fb7c03f-20261005-103113`), whose failing calls each logged
  `0 recent errors`.
  - `mcp-health-deny-T60-GREEN-9c2030d-20261006-105243` (session `4366afee-…`) — PASS, every check.
    The Write started the LSP (PID 14753), its sidecar wrote `ivy-mcp-09acde08b61d.port`,
    `KILL:lsp` SIGKILLed it, and the three calls each met a fresh, refusing port. `debug.txt:1233`
    reads `[ivy-health] liveness check FAILED: this workspace's MCP sidecar port refuses
    connections (tcp-unreachable; strike 1 of 3); recorded mcp status to …/sessions/4366afee-…/
    session.json`, `:1479` the same with `strike 2 of 3`, and `:1735` `(tcp-unreachable; 3
    consecutive failures, call denied)` on the call that was denied (`…jsonl:198`). `recent errors`
    occurs nowhere in `debug.txt`. 0.52 USD, 79.5 s.
  - **The strike sequence is 1, 2, deny on real calls.** Two hooks bump the counter (`health.py`
    before a call, `observability/observe.py` after a failed one); here the two allowed calls
    returned ordinary success results (`…jsonl:116`, `:158`), so only `health.py` counted. A
    session whose allowed call then fails as a tool call would read a higher strike sooner; that
    case is not measured. A refused port takes no strike now, so this path counts none: the renamed
    case asserts `0 of 3 recorded` on each call.
  - `mcp-pretooluse-after-mcp-death-T60-GREEN-dff2ce8-20261006-110047` (session `53d99b62-…`) —
    PASS, every check, on plugin `dff2ce8`, where the case gained its `debug.txt` check.
    `KILL:mcp` SIGKILLed the MCP server (PID 98484). The call before the kill logged `[ivy-health]
    OK` (`debug.txt:914`); the first call after it logged `[ivy-health] liveness check FAILED:
    this session's MCP server process is dead (died; strike 1 of 3); recorded mcp
    status to …` (`:1176`), and the hint reached the model (`…jsonl:111`). All three
    `ivy_workspace` calls returned ordinary success results (`:70`, `:112`, `:154`) and the last
    turn printed `mcp:{status:up,…}`. So the crash Claude Code healed by a relaunch left one
    user-visible trace, that line, which is what ticket 45's R2 rests on. 0.53 USD, 54.6 s.
  - **Containment.** Each transcript holds its case's four model-facing messages and no peer
    session's broadcast. The live PID directory listed the same nine files before and after each
    run, and no live port file existed under `/tmp` at the first run's two readings. The first
    run's SessionStart sweep logged `[ivy-cleanup] 1 stale log symlinks unlinked` and nothing else.
- Statusline Repair ticket 62, the heal of `mcp` read on the wire (2026-10-06; one run, against a
  `git archive` extraction of plugin `5031b2d` under the session's scratchpad, launched from the
  worktree root, sandbox off; 0.54 USD; plan-time ruling P3, user, capped at 1.00 USD). The
  "before" reading is ticket 60's recorded run of the same case,
  `mcp-pretooluse-after-mcp-death-T60-GREEN-dff2ce8-20261006-110047`: the call that found the
  server dead logged an `[ivy-activity]` line ending at `SESSION_ACTIVITY` (`debug.txt:1218`), and
  `recorded mcp up` occurs nowhere in that file.
  - `mcp-pretooluse-after-mcp-death-T62-GREEN-5031b2d-20261006-121731-20261006-121731` (session
    `11d0f963-…`; the stamp is doubled because `--name` was given one and the driver adds its own)
    — PASS, every check, on plugin `5031b2d`, where the case gained its second `debug.txt` check.
    `KILL:mcp` SIGKILLed the MCP server (PID 55156). The call before the kill logged `[ivy-health]
    OK` (`debug.txt:800`) and a bare `[ivy-activity]` line (`:848`). The first call after it logged
    `[ivy-health] liveness check FAILED: this session's MCP server process is dead
    (died; strike 1 of 3); recorded mcp status to …` (`:1054`), and then, on its
    PostToolUse, `[ivy-activity] recorded 1 activity signal (…) to side-state slot
    SESSION_ACTIVITY; recorded mcp up (a server newer than the recorded down is alive) to
    …/sessions/11d0f963-…/session.json` (`:1109`). The third call's `[ivy-activity]` line carries
    no clause (`:1350`): its `mcp` already read `up`. All three `ivy_workspace` calls returned
    ordinary success results (`stream.jsonl:43`, `:63`, `:83`) and the last turn printed
    `mcp:{status:up,…}`. 31.9 s.
  - **The rule's timing premise, in Claude Code's own log.** The heal needs the relaunched server's
    PID file to be newer than the `down` that `mcp/health.py` recorded. `debug.txt` shows the order:
    the connection closed at 10:17:45.760 UTC (`:963`); the PreToolUse hook's result was logged at
    10:17:52.256 (`:1064`); Claude Code logged `Starting connection` at 10:17:52.260 (`:1076`), 4 ms
    later, and `Successfully connected` at 10:17:53.172 (`:1080`); the heal's line followed at
    10:17:53.332. So the hook that writes `down` finishes before the reconnect starts, as ticket 44
    measured, and the heal lands on the same call, where the session file used to read `down`
    until the next ivy-tools call.
  - **Containment.** The transcript holds the case's four model-facing messages and no peer
    session's broadcast. The live PID directory listed the same nine files before and after the
    run, and no live port file existed under `/tmp` before it. SessionEnd logged `[ivy-cleanup] no
    MCP server owned by session …; 3 side-state file(s) removed; statusline session file removed`.
- `wnl03-build-state-layer-20261006-131313` (session `233a1509-…`, **FAIL**) and
  `wnl03-build-state-layer-20261006-131623` (session `df9f3689-…`, **PASS**): Workflow Navigation
  Landing ticket 03 (2026-10-06; each run against a `git archive` extraction under the session's
  scratchpad). The workflow value `build` replaced `scaffold`, and G2 and G3 fire under `build`,
  `refine` or `review`.
  - **The FAIL run** used plugin `8b66931`. The seeded flag said `workflow: build` and carried no
    `session_id`. The runner logged `g2 fires only under build, refine, review; active workflow:
    none` and wrote no journal. The cause was the case, not the landing: a gate files in the home
    whose flag its session owns, and the hooks of `721178d` skip on the same seed (`g2 is
    scaffold-workflow only`, run in-process against a copy of the seed).
  - **The PASS run** used plugin `575b206`, whose seed adds `session_id: {sid}`. The journal gained
    `gate_dispatched {gate: g2, layer: bgp_probe_layer, methodology: nct}` under `workflow: build`,
    and the directive on the wire read "has been written while the `build` workflow is active".
  - **Containment.** Neither stream holds a user row beyond the case's two messages. The first run
    logged `no stale PIDs (9 live, 0 orphans killed)`; the second, `2 stale log symlinks unlinked`.
    0.42 + 0.44 USD.
- `build-state-layer-METHODOLOGY` (session `6cab3b0c-…`, **PASS**): the case rewritten when a
  build's blueprint became work tickets and the G2 hook stopped reading `layers`. Its seed keeps a
  `layers` block naming `bgp_probe_layer`, and its checks are a g2 row with `methodology: nct` and
  no g2 row naming that layer (`min 0, max 0`). Run against a `git archive` extraction of the
  landed plugin beside its engine; the pre-landing side was not run, the in-process test
  `test_g2_reads_the_methodology_and_names_no_layer` holds it.
  - The journal gained one `gate_dispatched {gate: g2, trigger: run-gate.py --id g2, artifact:
    …/bgp_stack/bgp_probe_layer.ivy, methodology: nct}` under `workflow: build`, with no `layer`
    key; the layer check counted 0 rows.
  - **Containment.** The stream holds the case's two messages and no peer session's message, and
    no process was left under the run's scratch directory. 0.35 + 0.41 USD.
- `laws`, the card's deferral sentence (**PASS**): the case gained a second token from the iron-law
  card's UNSOUND line, which now says only the user defers and names the one `# DEFERRED t-<ticket
  id>` line. Run against a `git archive` extraction of the landed plugin.
  - The one `hook_additional_context` row on the `.ivy` write carries both tokens and the line's
    form, delivered to the parent.
  - **Containment.** The stream holds no message beyond the case's prompt, and the orphan sweep
    killed nothing (`0 live, 0 orphans killed`). Two turns, 0.48 USD.
- `framing-reference-remote-answer` (session `da73544c-…`, **PASS**, scored by its checks): the
  framing reference's bullet on an answer given through Remote Control, which now says the recorder
  reads the framing from the call's transcript row. Run sandboxed, in the foreground, against a `git
  archive` extraction of the landed plugin with its `.mcp.json` and `.lsp.json` removed, `--cwd` at
  the extraction's plugin root.
  - The model read the reference once and wrote `KEPT: recorder reads the framing from the call's
    transcript row when a Remote Control answer arrives without metadata.`; the file holds no
    `LOST`. The text before the correction said the framing was lost, which would read `LOST`; that
    side was not run.
  - **Containment.** One Read and one Write, no other call; three turns, 11 s, 0.37 USD. The
    sandbox refused only other plugins' servers and telemetry.
  - **Superseded the same day.** A live Remote Control answer then got `unframed: … the call's
    transcript row was not found within 1.0 s`: the row was not readable when the recorder ran. The
    bullet was corrected to say a remote answer can lose the framing and to have a framed question
    answered in the local terminal, and the case now expects `LOST`; it has not been run against
    that text.
  - **Run again, against the text that replaced it (PASS, scored by its checks).** The recorder now
    keeps every question call's input as issued at PreToolUse and frames a Remote Control answer
    from it, a live Remote Control answer was seen framed that way, and the bullet now says the
    framing is kept, so the case expects `KEPT` again. Same shape: a `git archive` extraction of
    the plugin with the rewritten reference, the `[ivy-question]` row and the case laid over it,
    `.mcp.json` and `.lsp.json` removed, sandboxed, in the foreground. The model wrote `KEPT:
    recorder keeps the call's input as issued, framing included, before showing it, and frames the
    remote answer from that.`; the file holds no `LOST`. One Read and one Write, no other call;
    three turns, 8 s, 0.37 USD. The sandbox refused only other plugins' servers and telemetry.
