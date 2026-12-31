# panther-ivy-plugin statusline

A Claude Code status bar for Ivy workspaces. Inside a **Workspace root** it prints your global
statusline, then its Ivy segments:

```
🤖 Opus │ 🐍 bgp · wf:refine:4 · sp:refiner▸ · S:3ca0 · tk:route-audit/07 · lsp:ready · mcp:up 1ms · model:ready · test:bgp_open.ivy
```

Outside a Workspace root it runs your global statusline unchanged, provided that script is
executable; otherwise the bar is empty there. It always exits 0, because a non-zero exit makes
Claude Code blank the whole bar.

## Setup

Claude Code does not expand `${CLAUDE_PLUGIN_ROOT}` in user settings, and a plugin cannot ship the
main statusline. The `statusLine` command is therefore the absolute path of `main.sh`:

```json
"statusLine": {
  "type": "command",
  "command": "/absolute/path/to/panther-ivy-plugin/scripts/statusline/main.sh"
}
```

To print that path for an installed plugin:

```bash
jq -r '.plugins | to_entries[] | select(.key | startswith("panther-ivy-plugin@")) | .value[0].installPath + "/scripts/statusline/main.sh"' ~/.claude/plugins/installed_plugins.json
```

The install path contains the plugin's version, so run the command again after an update. From a
source checkout of the plugin repository, use `echo "$PWD/plugins/panther-ivy-plugin/scripts/statusline/main.sh"`
at the repository root.

There is nothing else to set up. The plugin's hooks fill the cache that the bar reads.

**Idle sessions (optional).** Claude Code re-runs the statusline only on events, such as a new
assistant message, `/compact` or a permission-mode change, debounced by 300 ms. An idle session
does not re-run it, except when a rate-limit reset or a prompt-cache expiry time arrives, so a
value that a hook writes while you are idle usually appears only at the next event. To
re-render on a clock as well, add `"refreshInterval": 30` (seconds, minimum 1) to the `statusLine`
block. The cost is one render every 30 s, even when idle. A render measured 87 ms in `ivy-only` and
188 ms in the default mode (unsandboxed, 2026-10-03, minimal stdin); your global statusline's
share grows with what it computes. The plugin never sets this for you.

## Configuration

The renderer is configured by environment variables alone. Set them in the `env` block of your
`settings.json`, or in the shell that starts Claude Code. No plugin option reaches the renderer.

| Variable | Effect |
|---|---|
| `PANTHER_IVY_STATUSLINE_MODE` | The mode (below). Default `suppress-overlaps`; an unknown value falls back to it. |
| `PANTHER_IVY_STATUSLINE_DEBUG=1` | Logs render errors to `statusline.log` in this session's Session folder once the render has found that folder and it exists; the folder cap bounds it, and it is not rotated. Before that, and for a render with no session id, no root or no folder yet, the log is `~/.claude/panther-ivy-plugin/logs/statusline.log`, which rotates past 1 MB to `.1` and `.2`. |
| `PANTHER_IVY_GLOBAL_STATUSLINE` | Path of your global statusline script. Default `~/.claude/statusline-command.sh`. |
| `PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT` | Seconds the global script may run. Default `1`. Raise it if your global runs `git`, cost accounting or other sub-commands that sometimes take longer. A global that is killed at this limit shows the `!` below. |
| `IVY_OBSERVABILITY_DIR` | The root of the Session folders: this session's files are in `$IVY_OBSERVABILITY_DIR/sessions/<sid>/` when it is set. The hooks read the same variable, so set it for all of them or for none. Tests redirect it to keep their session files out of the live tree. |
| `CLAUDE_STATUSLINE_COLORS=false`, `NO_COLOR` | Turns off ANSI colour. |
| `CLAUDE_STATUSLINE_EMOJIS=false` | Turns off the `🐍` and `⚠` markers. |
| `PANTHER_IVY_STATUSLINE_CACHE_ROOT` | *(tests only)* The cache directory. |
| `PANTHER_IVY_STATUSLINE_CACHE_PATH` | *(tests only)* The group file. |

## Modes

Every mode except `ivy-only` runs your global statusline with `CLAUDE_STATUSLINE_ELEMENTS` set to
the elements below. The Ivy segments follow its output after ` │ `.

| Mode | What comes before the Ivy segments |
|---|---|
| `ivy-only` | Nothing. |
| `minimal` | The global's `git`, `model` and `context` elements. |
| `full-delegate` | The global's full output (`all`). |
| `suppress-overlaps` *(default)* | Every global element except `dir`, which the protocol segment replaces: `git model context files tasks gitextra session diagnostics agents planmode permissions`. |

When neither `timeout` nor `gtimeout` is on `PATH`, the renderer cannot bound the global, so it
falls back to `ivy-only`.

## Segments

The segments are joined by ` · `, in this order:

| Segment | Looks like | What it shows |
|---|---|---|
| protocol | `🐍 bgp` | This session's selected group, read from the `selection` section of its statusline file in its Session folder (the session's own choice, else the starting workspace). Hidden when nothing is selected. |
| workflow | `wf:refine:4`, `wf:—` | The active workflow and its phase, the number of the last phase finished (or 3 for a builder an owed gate stopped in Phase 3), as mirrored from the workflow flag. `wf:—` means no workflow is active. |
| specialist | `sp:refiner`, `sp:refiner▸`, `sp:builder▸ +1` | The specialist this session dispatched last, inside a workflow or not, `▸` while it runs, and ` +N` when N other specialists run. It also names the maintainer command's agent, `meta`. Hidden when the session dispatched none. |
| session badge | `S:3ca0` | The last four characters of the session id, in one of six styles picked from its first byte, so you can tell your windows apart. Hidden when stdin carries no session id. |
| ticket | `tk:route-audit/07`, `tk:route-audit/07 +2` | The ticket this session holds, as `<map>/<number>`, and ` +N` when it holds N more. The map name is truncated to 20 characters with `…`; the number is printed as stored. Hidden when the session holds none. |
| lsp | `lsp:ready`, `lsp:idx scan 412/646`, `lsp:idx merge 412/646`, `lsp:indexing`, `lsp:starting`, `lsp:down`, `lsp:not started`, `lsp:?` | This session's LSP, as its last writer recorded it. |
| mcp | `mcp:up 1ms`, `mcp:starting`, `mcp:down ⚠`, `mcp:?` | This session's MCP server: a live check of its process plus the cached readiness. |
| model | `model:ready`, `model:building`, `model:building !`, `model:starting`, `model:failed`, `model:off`, `model:?` | The semantic model of this session's MCP server, the thing ivy-tools wait on, as its last writer read it from the server's log. |
| test | `test:bgp_open.ivy`, `test:old.ivy✗` | The **Current test file**: the `.ivy` file this session last wrote or edited while this group was selected. Truncated to 20 characters with `…`, and marked with a dim `✗` once the file no longer exists. Hidden when there is none. |

### What each mark means

- **`sp`** is the specialist this session dispatched last, read from the `specialist` Session
  section of its own file, which `record/agent-dispatch.py` writes: the dispatch names it, the
  agent's start adds it to the running list, and its stop removes it.
  - The name changes only at the next dispatch, so `sp:refiner` without `▸` is the refiner that
    already returned. A missed stop can leave `▸` on; it never leaves the name wrong.
  - A `--resume` keeps the name and drops the mark: no agent of the previous launch runs.
  - Claude Code redraws the bar when something happens in the session, and nothing does while it
    waits on an agent run in the foreground, so that agent's `▸` shows only at a redraw. To see it
    during the wait, give your `statusLine` setting a `refreshInterval` in seconds (`5`, say), which
    re-runs the bar on a timer as well; each run costs the renderer's usual spawns. A background
    agent's `▸` shows at the session's next event.
  - A session that dispatched no specialist has no token, so there is no `sp:?`.
- **`tk`** is the ticket this session holds, read from the `claim` Session section of its own
  file. Only the first ticket is named, and ` +N` counts the others. What makes a ticket this
  session's, and when the value is refreshed, is in
  [`hooks/scripts/statusline/README.md`](../../hooks/scripts/statusline/README.md).
  - A session that holds no ticket has no token. That is the ordinary state, not a missing
    reading, so there is no `tk:?`.
  - With the plugin option `enable_ticket_claim` off nothing is recorded, so no window shows one.
  - A `claim` that is not a list of tickets, each with a map and a number, hides the token and
    leaves the other segments as they are.
- **`lsp`** is whatever its last writer recorded, however long ago, and there is no age threshold.
  `lsp:idx <phase> k/N` appears while the LSP indexes. Its phase is `scan` while files are read
  and lexed, then `merge` while they go into the symbol table (about half the time). The counts
  come from the LSP's own `[INDEX-PROGRESS]` log lines. `lsp:idx k/N` is a count without a phase,
  and `lsp:indexing` a state without counts. `lsp:not started` means this session has no LSP
  log: Claude Code launches its LSP at the first `.ivy` edit or LSP request (Statusline Repair
  61). On a resume that holds too: an LSP log born before this Claude Code process started is the
  previous launch's, and counts as none (Statusline Repair 48). The LSP log is the one this Claude
  Code process's own Language Server writes. After a `/clear`, a new session in the same process,
  that log sits in the earlier session's folder, and the readers find it through the pointer the
  server's launcher left. A Language Server that Serena started is not this session's, so with
  Serena on and none of Claude Code's own the bar reads `lsp:not started`. `statusline/sync.py`
  also reads `lsp` at every prompt and every turn end, and writes it only when it changed.
  `lsp:?` means no writer has recorded anything for this session yet, or the last record
  was `unknown` (an unreadable LSP log, or only logs whose launcher borrowed the id).
- **`mcp`** is tested live on every render: `kill -0` on the PID in this session's own
  `mcp-<wshash>-<sid>-<pid>.pid` file in its Session folder. This PID test and the `test:`
  file check are the only things the renderer reads besides the cache and the selection. A
  server whose launcher read its id from the shared hint file writes no PID file, so no
  session's `mcp` counts it.
  - A dead process shows `down ⚠`, whatever the cache says.
  - A live process shows the cached readiness: `up` or `starting`. A cached `down` or `unknown`
    beside a live process shows `?` until the next writer runs, and so does any other value.
    After a relaunch (Claude Code starting a new server once the previous one died, which it does
    at the next ivy-tools call of a headless session and not in an interactive one) that writer
    is the PostToolUse of the same ivy-tools call: `mcp/activity.py` records `up` when the live
    server is newer than the recorded `down` (Statusline Repair 62). Until 62 the `?` stayed
    until some later ivy-tools call.
    A session that makes no ivy-tools call gets the same heal at its next prompt or turn end,
    from `statusline/sync.py`: after a `/mcp` restart that follows a recorded `down`, or when
    its server came up after the startup wait had given up, the bar reads `up` one turn later.
  - When there is no PID file of this session's, a cached `down` shows `down ⚠` and any other
    value `?`: a recorded `down` stays until there is evidence of life. A server whose relaunch
    failed leaves no PID file, and `mcp/health.py` keeps the `down` it recorded while it finds
    no evidence either way, so the bar keeps `down ⚠` until a live server of this session
    appears or a new launch clears the section.
  - When the PID file's liveness cannot be determined, the segment shows `?`, whatever the
    cache says.
  - A refused signal counts as alive, because the kernel finds the process before it checks the
    permission. A sandboxed render sees a refusal.
- **`NNms`** after `up` is how long `mcp/health.py` took to connect to this workspace's MCP
  sidecar, the one this session's server delegates to and every session of the workspace shares.
  It is absent when there is no port file.
- **`model`** is the MCP server's semantic model, read by token from that server's own log by
  the two readiness hooks: the startup wait at SessionStart and `mcp/indexing-ready.py` at every
  ivy-tools call (Statusline Repair 52). `statusline/sync.py` also reads it at every prompt and
  every turn end and writes it only when it changed (Statusline Repair 53), so the bar leaves
  `building` at the first prompt or turn end after the model lands, with no ivy-tools call. On
  2026-10-05 it took 871 s to build.
  - `model:building` runs from the server's first `[INDEX-PREWARM]`, the background workspace load,
    which comes before the model stage itself; the model cannot answer during either.
  - `model:building !` is a build past its reporting deadline (`[INDEX-MODEL-DEADLINE]`), still
    running. It ends at `ready` or `failed`.
  - `model:off` means the pre-warm finished without a model token: the model stage was not
    requested or never reached, and the model builds on the first tool call that needs it.
    Model pre-warm is off by default, so a fresh session reads `model:off` until that call.
  - `model:starting` is a server whose log shows no pre-warm yet.
  - `model:?` means nothing was recorded, because no log of this session's server was readable.
  - The engine logs no token when a build starts, and none when a rebuild lands inside its
    deadline. So after `ready`, a rebuild (only an `ivy_index` rebuild invalidates the model) shows
    only if it misses its deadline.
- **A dim `!` at the join** (`! │ 🐍 bgp · …`) means the global statusline failed, or was killed
  at `PANTHER_IVY_STATUSLINE_GLOBAL_TIMEOUT`. Apart from `model:building !`, no segment carries a
  `!`.
- **`[ivy: initializing]`** appears when neither this session's file nor the group file exists
  yet. One file is enough to render its own half. A session start writes this session's file, and
  the group file only when it has a workflow to record or clear. So a session with no id, or one
  whose own file cannot be written, shows the token until something is recorded in `default/`.
- **`[ivy: cache error]`** marks an unreadable file: corrupt, not a JSON object, or a `version`
  other than 1. The token stands where that file's first segment would be (`wf` for the group
  file, `lsp` for the session file). An unreadable session file also leaves out `tk`, `sp`, `mcp`
  and `model`, and with it goes the session's selection: the bar names no protocol and reads
  `default/` as the group file. An unreadable group file leaves out nothing more. When the session
  file and the group file the bar then reads are both unreadable, the token is all the Ivy half
  shows.
  An unreadable group file keeps its token until the next write to it, which replaces it. That
  holds for `default/` too, the group file when no workspace is selected: a session start that has
  nothing new to record there leaves it as it is.
- **`[ivy: jq missing]`** means `jq` is not on `PATH`.
- **No session id on stdin** gives `lsp:? · mcp:? · model:?`, no badge, no `tk` and no `test`.
  With no `default/` file either, the bar is `[ivy: initializing]`.

Two windows in one workspace show their own badge, `tk`, `lsp`, `mcp`, `model` and `test`, and
share the protocol and `wf`.

### At session start

1. `workspace/detect.py` records a provisional `mcp: starting` when this session's server is on its
   way.
2. The startup wait, `mcp/indexing-wait.py`, runs only when the session has a Workspace root. It
   first removes the previous launch's `mcp`, `lsp` and `model` from this session's file, which a resume
   would otherwise inherit; a provisional `mcp` stays, and its line
   names what it removed (Statusline Repair 48). It then waits up to 5 s for a log or PID file of this session's server to appear (on a resume, up to the
   whole budget, because a resumed launcher can come about 10 s late), then for a real readiness
   signal. All of this fits in its budget: 10 s by default, `IVY_LSP_INDEX_TIMEOUT` (at most 25),
   else the plugin option `startup_wait_seconds` (0 to 10; 0 switches the wait off).
3. Its final write records `mcp`, and also the `lsp` that this session's LSP log shows (`ready`,
   or `indexing` with its phase and counts), whatever the MCP verdict. That holds at a timeout
   too, so the first bar can read `lsp:idx merge 594/646 · mcp:up`. It records `model` whenever
   it could read the MCP log, so the usual first bar ends `model:building`, until the first prompt
   or turn end after the model lands.

Two bars right after start are normal:

- **`lsp:? · mcp:?`**: no server of this session's appeared within the grace (5 s, or the whole
  budget on a resume), or the session has no Workspace root. Nothing was recorded (on a resume the
  previous launch's values were still cleared), and the first ivy-tools call writes the first
  values.
- **`lsp:not started · mcp:up`**: the usual start. Claude Code has not launched its LSP yet;
  the first `.ivy` edit or LSP request does, and the next ivy-tools call records its state.
- **`lsp:? · mcp:up`**: this session's LSP log showed no progress yet when the wait ended. The
  first ivy-tools call fills it in.

## Cache

The cache lives under `~/.claude/panther-ivy-plugin/cache/`, keyed by the first 12 hex digits of
the SHA-1 of the **Workspace root**'s real path. The Workspace root is found from the session's
directory after resolving it to a real path. It is the nearest directory, at most ten levels up,
that holds `protocol-testing/`; in a PANTHER checkout it is `panther/plugins/services/testers/panther_ivy`.
There is no name check, so any standalone Ivy project gets a bar. A directory with no Workspace
root gets your global statusline only, and no hook writes for it.

```
cache/<hash>/
└── <group>/statusline.json               # workflow  (the Per-protocol section)

<Session folder>/
├── statusline-session.json               # this session's mcp, lsp, model, claim, selection  (Session sections)
└── statusline-current-test.json          # this session's test_file, per group
```

`<group>` is the `ivy_workspace` selection, or `default` when nothing is selected. Each group
directory is a **Partition**. The name `sessions` is reserved: a selection with that name is filed
as `default`. Every cache file carries `version: 1` and a top-level `root`, the Workspace root it is
keyed on.

This session's two files are in its **Session folder**, the folder its records are in:
`$IVY_OBSERVABILITY_DIR/sessions/<sid>/` when that is set, else
`<root>/.observability/sessions/<sid>/`, where `<root>` is the launcher's root. That root is the
Workspace root, except from a directory four or more levels below a protocol directory, or inside a
`panther_ivy` checkout outside PANTHER, where it is the protocol directory. The renderer finds the
folder in bash (`workspace.sh::statusline_session_folder`), by the same rule as the hooks. It is in the
temp directory only when a link that the repository holds, or of which git gave no answer, leads
`.observability` out of the workspace
(`session-folder.sh`). The files carry `version: 1` and no `root`. The current-test file keeps one
entry per group, `{"version": 1, "groups": {"<group>": {"test_file": {...}}}}`, so after a switch
the bar shows the new group's test. Both files last as long as the Session folder.

A render reads the selected group's file, this session's file and this session's current-test
file, with one `jq` pass each. It reads no other partition. The `test` segment shows this
session's entry for its group, and is hidden when there is none: a `test_file` that an earlier
version left in a group file is not read. A current-test file that is corrupt, or whose `version`
is not 1, counts as none, with no `[ivy: cache error]` token.

Sessions on an older plugin snapshot still write `<group>/sessions/<sid>/overlay.json` and
`sessions/<sid>/session.json` in the cache. The renderer does not read them; the SessionStart sweep
drains them.

### Writers

| Hook | Event | Writes | File |
|---|---|---|---|
| `workspace/detect.py` | SessionStart | `selection` (`group`, `set_by`): this session's selection, its own choice else the starting workspace | session file |
| | | a provisional `mcp: starting`, when this session's server is on its way | session file |
| `mcp/indexing-wait.py` | SessionStart | the final `mcp`, `lsp` as this session's LSP log reads, and `model` as its MCP log reads | session file |
| `statusline/sync.py` | SessionStart; PostToolUse `ivy_workflow_state` and `ivy_workspace` | `workflow`, mirrored from the active-workflow flag and cleared when there is none | the selected group's file |
| | UserPromptSubmit, Stop | `model`, as its MCP log reads, only when it changed (`[ivy-noop] model unchanged …` otherwise); nothing when the log was not read or the hook input names no session | session file |
| | UserPromptSubmit, Stop | `mcp`: `up` over a recorded `down` or `unknown`, by the rule `mcp/activity.py` applies (the heal for a session that makes no ivy-tools call); nothing otherwise, and its line names `mcp` either way | session file |
| | UserPromptSubmit, Stop | `claim`, by the rule `statusline/claim.py` applies, only when it changed; with the plugin option `enable_ticket_claim` off, nothing but the removal of a value left from when it was on | session file |
| `statusline/claim.py` | SessionStart; PostToolUse, a `Write` or `Edit` of a ticket of this session's tracker | `claim`: the tickets this session holds in a `.scratch/` tracker, only when it changed, removed when it holds none; nothing with the plugin option `enable_ticket_claim` off. The `tk` segment shows it | session file |
| `workspace/change-notify.py` | PostToolUse `ivy_workspace` | `selection` (`group`, `set_by`), only when it changed | session file |
| `record/agent-dispatch.py` | PreToolUse `Agent`; SubagentStart; SubagentStop | `specialist`: the specialist dispatched last (`agent`) and the agents running (`running`, each `{id, agent}`); the dispatch sets the name, a specialist's start adds its id, the stop with that id removes it. The `sp` segment shows it | session file |
| `mcp/health.py` | PreToolUse, every ivy-tools call | `mcp`: `up` with `latency_ms`, `down`, or `unknown` | session file |
| `mcp/activity.py` | PostToolUse, every ivy-tools call | `mcp`: `up` over a recorded `down` or `unknown`, only when a live PID file of this session's is newer than that record (the heal after a relaunch); nothing otherwise | session file |
| `mcp/indexing-ready.py` | PreToolUse, every ivy-tools call | `lsp`, as this session's LSP log reads (`ready`, `indexing` with `{phase, done, total}`, `starting`, `down`, `unknown`), and `model` beside it in the same write, as its MCP log reads (`ready`, `building` with `late` past the deadline, `failed`, `off`, `starting`) | session file |
| `render/workflow-aware-annotation.py` | PostToolUse, a `Write` or `Edit` of a `.ivy` file | `test_file` (`basename`, `path`) | this session's entry for its group in the current-test file; nothing when the hook input names no session |

Every write goes through `hooks/scripts/lib/statusline_cache/`, under an `fcntl` lock on a sibling
`.lock` file, and ends in an atomic replace. A section write replaces the whole section. A
hook names a section, never a file: `catalogue.py` in that package declares the file of each one, and a
write of a section it does not declare is refused. No hook removes this session's two files. Each write
returns what happened, and the calling hook's line says it, for example `recorded mcp status to
<path>`, or `not recorded (no workspace root)`. A result the hook never reads puts
`WARN: <sections> write result unread: …` on its line instead (ticket 39). At SessionStart, `workspace/detect.py` also removes
another session's directory an older snapshot left in the cache with that session's Session folder,
or after a day once the root stamped in its file holds no such folder, and a whole `<hash>/`
directory once every root stamped in it is gone.

## Render cost

There is no millisecond budget. With all three files present, one render runs `jq` five times
(stdin, the selection, the session file, the group file and the current-test file) and `shasum`,
or `sha1sum` where `shasum` does not answer, once (the Workspace root is hashed once, for the group
file). It runs `dirname` once for its own directory, plus once for each level it climbs to the Workspace root, so three times from a protocol
directory; the walk that finds the Session folder takes each parent by parameter expansion and runs
none.
It runs no `python` and no `cut`. `tests/statusline/run-tests.sh` pins exactly these counts, per
command and per mode, with a spawn ratchet.

The global statusline starts before the Ivy segments are built and is collected after them,
through a process substitution on file descriptor 9. A render therefore costs the slower of the
two halves, not their sum.

## Debugging

1. To see the raw cache, first get the `<hash>` with
   `printf '%s' "$(cd <workspace root> && pwd -P)" | shasum -a 1 | cut -c1-12`
   (`sha1sum` where `shasum` does not answer). Then run
   `ls -R ~/.claude/panther-ivy-plugin/cache/<hash>/` and `cat` the group file. This session's
   files are `statusline-session.json` and `statusline-current-test.json` in its Session folder,
   `<root>/.observability/sessions/<sid>/` (or under `$IVY_OBSERVABILITY_DIR`).
2. To render once with logging:
   `PANTHER_IVY_STATUSLINE_DEBUG=1 /absolute/path/to/main.sh <<< '{"workspace":{"current_dir":"<a directory in your workspace>"},"session_id":"<your session id>"}'`.
   Without a `session_id` the server segments read `?`.
3. `statusline.log` in the Session folder collects errors while debug is on; a render that has
   not found the folder writes to `~/.claude/panther-ivy-plugin/logs/statusline.log` instead.
4. Each writer's own line says what it recorded, or why not: `[ivy-health]`, `[ivy-indexing]`,
   `[ivy-ready]`, `[ivy-statusline]`, `[ivy-state]` and `[ivy-workspace]`, and `[ivy-activity]`
   for the heal of `mcp` (its clause appears only when the cached `mcp` read `down` or `unknown`).
   At a prompt or a turn end the line of `statusline/sync.py` carries a clause for `mcp` on
   every run, `mcp needs no heal (…)` included.
5. The renderer's tests are `tests/statusline/run-tests.sh` (run it by its absolute path), which
   pytest runs through `tests/test_statusline_renderer_suite.py`.

## File layout

```
scripts/statusline/
├── main.sh          # entry point (invoked by Claude Code)
├── cache.sh         # sourced: cache paths and the one-jq-pass-per-file loader
├── colors.sh        # sourced: ANSI and emoji constants
├── workspace.sh     # sourced: the Workspace root and the selected group
├── session-folder.sh # sourced by workspace.sh and the launchers: a link that git holds is not followed
├── segments/
│   ├── protocol.sh
│   ├── workflow.sh
│   ├── specialist.sh # the `sp` segment
│   ├── session.sh
│   ├── claim.sh     # the `tk` segment
│   ├── lsp.sh
│   ├── mcp.sh       # also the live PID check
│   ├── model.sh
│   └── testfile.sh
└── README.md        # you are here
```
