# observability/

JSONL observability subsystem. A single hook (`observe.py`) is registered
on twelve Claude Code events (one `--event <name>` registration each) and writes structured records to
`.observability/sessions/<session_id>/hook-events.jsonl` for offline
analysis (ivy-lsp's own `events.jsonl` shares those directories and is
never read here).

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `observe.py` | PreToolUse, PostToolUse | `mcp__.*\|Bash\|Write\|Edit\|Agent` | Emit a JSONL event with tool name, params summary, and tool result excerpt. |
| `observe.py` | PostToolUseFailure, SubagentStart, SubagentStop, PreCompact, Notification, PermissionRequest | `""` (matches everything) | Same record, one registration per event. |
| `observe.py` | SessionStart, SessionEnd, Stop, UserPromptSubmit | (none) | Same record, one registration per event. |

The matcher column read `*` until 2026-09-22 (hook-review ticket 21); no registration in `hooks.json`
uses `*`, and the two tool events are filtered to MCP, `Bash`, `Write`, `Edit` and `Agent` calls.

Implementation details:

- The low-level writer lives at `lib/log_event.py`; `observe.py` is the
  hook entry-point that reads the event payload and delegates.
- The write-discipline check at
  `tests/test_observability_write_discipline.py` exempts `observe.py` and
  `lib/log_event.py` from the T1/T2/T3 `systemMessage` templates because
  they fire on every event and would flood the scrollback.

See `.claude/rules/output-style.md` for the systemMessage prefix
conventions and exemption rationale.

## Who writes into a session directory

One directory per session, one precedence for finding it (journal map ticket
10, landed by 18 on 2026-09-22): `$IVY_OBSERVABILITY_DIR/sessions/<id>/`,
else `$IVY_WORKSPACE_ROOT/.observability/sessions/<id>/`, else the tempdir,
`$TMPDIR/ivy-observability-<user id>/sessions/<id>/`. The second is skipped
when a link that the repository holds, or of which git gave no answer, leads
`.observability` out of the workspace; the server's log says so.
The engine's `resolve_session_log_dir` (`ivy_lsp/infra/observability/session.py`)
states it; the hooks' `lib.hook_utils.resolve_log_dir` mirrors it, pinned by
`tests/test_log_dir_parity.py`. Three spawn paths write there:

| Spawn path | What it writes | How it finds the directory |
|---|---|---|
| `.mcp.json` → `scripts/start-ivy-server.sh --mode mcp` | the launcher's own lines and the main log `ivy-mcp-<ts>-<pid>.log`, the debug trace `debug-trace.log` (both handed to the engine as `IVY_LSP_LOG_FILE` / `IVY_LSP_DEBUG_LOG_PATH`), then the engine's `events.jsonl` | `workspace-common.sh::resolve_session_log_dir` — one Python call into the hooks' resolver; when that call fails, the old bash expression is its stand-in, and the log says so with the call's error output (`Session folder lookup (lib.hook_utils.resolve_log_dir) FAILED; its stand-in is the folder <dir>: <reason>`) |
| `.lsp.json` → the same launcher `--mode lsp` | the same, named `ivy-lsp-<ts>-<pid>.log` | the same |
| Serena's `IvyLanguageServer` (`panther-serena`), which spawns `ivy_lsp` from `PATH` with no launcher and no `IVY_LSP_*` environment | the engine's `events.jsonl` (observability is on by default in the engine since 18) and a main log the engine names itself, `ivy-<mode>-<ts>-<pid>.log` (it was `ivy-lsp.log` until 18) | the engine's own `resolve_session_log_dir` |

The hooks (`observe.py`, `lib/log_event.py`) write `hook-events.jsonl` beside
those through the same `resolve_log_dir`. Until 18 the launcher computed its
own `${IVY_WORKSPACE_ROOT}/.observability/sessions/<id>` and put its half there
while the engine put its half under `IVY_OBSERVABILITY_DIR` — one session, two
roots; the four probe sessions of 2026-09-18/21 holding only a launcher log
were that split. `workspace/detect.py` removes a foreign Session folder here
only while the folders together exceed the folder cap (the plugin option
`session_folders_cap_gb`, 10 GB by default): whole, the least recently written
first, never one written in the last day and never one the `by-start/` index
does not list. Each removal leaves a row in `removals.jsonl` beside the
folders, and age alone never removes one.

A launcher logs before it knows its session. It keeps those lines in memory and
writes them as the first lines of the session's log, so the directory holds the
whole log and the launcher leaves no second file elsewhere. A launch whose
session does not resolve has no directory: it writes one file,
`${IVY_LSP_LOG_FILE:-${IVY_LSP_LOG_DIR:-/tmp}/ivy-<mode>-<ts>-<pid>.log}`, and
hands the engine that path.

A launcher started outside any workspace takes the third level. The hooks of
that session start in the same directory, resolve no workspace root and file
their records in the tempdir, so the launcher asks the resolver without its own
last-resort root, gets the same directory, and hands the engine its root as
`IVY_OBSERVABILITY_DIR` unless one is set. The start directory gains no
`.observability/`.

## Which root a SessionEnd hook acts on

Every hook finds the workspace root by walking up from its working directory,
except at SessionEnd. Claude Code's worktree exit dialog returns the process to
the directory the session was launched from before it runs the SessionEnd hooks
(read in Claude Code 2.1.289), so at that event the working directory, and the
payload's `cwd` with it, can name the main checkout while the session worked in
a worktree. `CLAUDE_PROJECT_DIR` still names the session's project, so a
SessionEnd hook walks up from it. `lib/hook_utils/io.py::run_hook_main` declares
that start (`lib.hook_utils.declare_session_end`) before it writes its first row,
and `lib.hook_utils.session_root` is what `cleanup/ivy-lsp.py`, the session
summary and `resolve_log_dir` then read. The SessionEnd row of
`hook-events.jsonl` says which start was used, in `root_source`:
`CLAUDE_PROJECT_DIR`, or `cwd` when the variable is unset or blank.

- **No second walk.** When the variable names a directory with no workspace root
  above it, the hooks see no workspace: the rows go to the temp directory and
  nothing in the statusline cache is cleared. The working directory is not asked
  instead, because at this event it may name a checkout the session never worked
  in.
- **A worktree removed at exit** no longer exists when the hooks run. The walk
  passes through its ancestors, so for a worktree made under `.claude/worktrees/`
  it reaches the checkout the worktree was made from, and that exit's SessionEnd
  records are filed there.
- **Records written by a plugin version without this rule stay where they are.**
  The SessionEnd rows and the `session-summary.md` of a worktree session that was
  launched from the main checkout sit in the main checkout's
  `.observability/sessions/<id>/`. Nothing moves them.
- **A SessionEnd cancelled before `cleanup/ivy-lsp.py` finishes** leaves the
  session's statusline file in the cache. `workspace/detect.py`'s session-start
  sweep removes it with the session's Session folder, or after a day once that
  folder is gone.

## The budget the SessionEnd hooks share

Claude Code runs every SessionEnd hook under one budget that they share: 1.5 s
unless the user raises it. The three hooks this plugin registers there
(`cleanup/ivy-lsp.py`, `render/summary/main.py` and `observability/observe.py`)
start in parallel, and when the budget runs out Claude Code cancels the ones
that have not finished, including any that have not started. The `timeout`
values on those three registrations in `hooks/hooks.json` do not enter the
budget. In a count of 563 recorded exits, 20 (3.6 %) had at least one of the
three cancelled.

So nothing that matters depends on SessionEnd alone. Each effect has a second
writer, or its loss is accepted:

- **The deletions** are made again at a later session's start. `cleanup/stale-pids.py`
  removes the PID files of dead processes, and `workspace/detect.py` removes the
  ending session's statusline files (see the last bullet of the section above). `cleanup/ivy-lsp.py` keeps
  all its `ps` work inside one 0.5 s bound so that it fits the budget.
- **The end of this session's MCP servers** is not repeated as such.
  `cleanup/stale-pids.py` ends, at a later session's start, an `ivy_lsp` process
  that no PID file names and whose parent is gone.
- **The Session summary** is rewritten at each turn end of a session that
  touched Ivy, by `record/turn-end.py`, which names the file on its line. The
  SessionEnd write adds only a turn that never reached its end.
- **`tool_summary`**, on the SessionEnd row of `hook-events.jsonl`, is a count
  over the rows of that same file, which outlives the session. A reader
  recomputes it from them when the SessionEnd row is missing.
- **`reason`**, on the same row, exists only in the SessionEnd payload. It has
  no second writer, and its loss on a cancelled exit is accepted.

A session that `EnterWorktree` moved can leave two copies of its summary. A
turn end walks up from the working directory and SessionEnd from
`CLAUDE_PROJECT_DIR` (the section above), so the two writes can resolve two
workspace roots, and each files `session-summary.md` in the Session folder of
the root it resolved.

Two routes raise the budget:

- A SessionEnd hook with a longer `timeout` in the user's own settings raises
  it to that value, up to 60 s. This is the route Claude Code documents.
- `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` sets it too. The variable is read
  from the Claude Code 2.1.289 binary and is not documented.

`lib/hook_utils/unfinished.py` judges a SessionEnd run that never finished
against the same budget (`session_end_budget()`): `SESSION_END_BUDGET_S`, or
the variable when the judging process sees it set to a positive number. It does
not read a raise made in a settings file, and whether a hook process sees the
variable is not measured.

## How a session is named

The `<id>` is the **bare** Claude Code session id (journal map ticket 11,
landed by 19 on 2026-09-22) — the same string the hook payload carries, the
flag stamp holds and every journal row's envelope names. There is one written
order for finding it, in `lib/hook_utils/session.py::resolve_session_id_with_source`'s
docstring, and every resolver is a mirror or a caller of it:

1. the hook payload's `session_id` (explicit; hooks only)
2. `IVY_SESSION_ID` (passed down by the launcher that spawned this process)
3. `CLAUDE_SESSION_ID`
4. `CLAUDE_CODE_SESSION_ID` (Claude Code's own variables, this process's environment)
5. `<Claude Code config dir>/sessions/<parent pid>.json` (Claude Code's own record of the process that spawned this one; trusted only when its `procStart` is that live process's start time — Statusline Repair 61)
6. `/tmp/ivy-session-<hash of the resolved workspace root>.id` (bootstrap hint; last fallback; read only when it is a file of this user that holds one plain id)
7. unresolved (never the string `unknown` as an id)

Step 5 is what gives the LSP `.lsp.json` launches its own session's id:
Claude Code sets no session variable for an `lspServers` child, which used to
fall to step 6 and take whichever session started last. The launcher passes
its own `$PPID`, because the Python the resolver runs in is its child.

The engine's `get_session_id` (`ivy_lsp/infra/observability/session.py`)
mirrors lines 2–7 and **pins** the answer once at startup; the launchers
delegate through `workspace-common.sh::resolve_session_id`, which prints the
id and sets `RESOLVED_SESSION_SOURCE`, and log `Session id resolved: <id>
(source: …)`. `tests/test_session_id_order_parity.py` pins the docstrings
and the behaviour equal and the bash scripts free of any list of their own.

**Unresolved means no directory.** A launcher or engine that resolves nothing
logs `Session id unresolved`, creates no `sessions/<anything>/`, and the
engine's logger is disabled with one warning; until 19 the launcher's bash
fallback echoed the literal `unknown`, its non-empty check accepted it, and
`sessions/unknown/` was what every such launch wrote into.

**Chronological listing** is the symlink `sessions/by-start/<%Y-%m-%dT%H%M>-<id>`
→ `../<id>`, created by `workspace/detect.py` at SessionStart (idempotent per
id, so a `--resume` adds none); ticket 17's sweep skips the index and
unlinks its dangling links. Until 19 the hook published a date-prefixed id
instead, so the LSP launcher, which read the session file, registered a name
nothing else ever equalled.
