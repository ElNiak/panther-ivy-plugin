---
status: accepted
date: 2026-10-08
---

# Each server runs an engine snapshot, never the engine's working tree

The engine (`ivy_lsp`) is developed in a shared checkout that several Claude Code sessions run at
once. Every Language Server and MCP server the plugin started imported it from that working tree,
and so did the processes each server spawns. Two failures were recorded, and both hit a server that
was already running when the tree changed. An uncommitted change to a signature reached the compile
children a running Language Server spawned, and every compile it ran failed until the server was
restarted. A committed change reached a running server through a module it imports lazily, and the
call that took that path failed, because the module it had loaded at start no longer matched. No
server start failed in hundreds of logged starts. And no server could say which engine code it was
running: nothing logged a commit, and the reported version did not change across many commits.

We decided that each server **pins** the engine. When a server starts, its launcher
(`scripts/start-ivy-server.sh`, and `scripts/start-serena.sh` for Serena's Language Server child)
calls `pin_engine_snapshot` in `scripts/workspace-common.sh`. That function has
`scripts/session-snapshot.py --kind engine` export the engine tree's current commit, the `ivy_lsp`
package only, with `git archive`, once per commit, into `<PANTHER root>/.engine-snapshots/<sha>/`,
and puts that directory first on `PYTHONPATH`. The server and every process it spawns then import
the engine from the export for the server's whole life. Committing is promoting: a server started
after a commit runs it; one already running keeps its own. Each server pins on its own, so a
reconnected MCP server can run a newer commit than the Language Server of the same session.

The search path decides because of how the engine is installed. In the engine's own environment it
is an editable install, whose finder runs after the ordinary path search; a `uvx` install sits in
`site-packages`, behind `PYTHONPATH`; Serena's environment has no install of the engine at all. In
each of them, with the export first, every module the commit holds was measured to come from the
export: in the server, in a child it spawns, and in a child of its process pool. Replaying both
recorded failures with the export in place, neither occurred; with the working tree in place, both
did.

The launcher hands the server what it pinned: `IVY_ENGINE_MODE` (`pinned`, `live-optin` or
`live-fallback`), `IVY_ENGINE_COMMIT`, `IVY_ENGINE_UNCOMMITTED` (the uncommitted changes under
`ivy_lsp` that a pinned server is not running, or `unknown`) and, after a failed export,
`IVY_ENGINE_SNAPSHOT_ERROR`. Its log says the same in one line.

## Considered options

**Detect instead of prevent.** The working tree stays, and each server records the commit it
started from and reports when the tree moves under it. Rejected: a warning would not have stopped a
single failed compile, and under a shared tree a commit recorded at start stops being true at the
first lazy import.

**Accept the hazard.** Document it and rely on the discipline of whoever edits the engine. Rejected
for the same reason, and because nothing would say what code a server runs.

**Pin the commit the parent repository records** for the engine, or **a ref moved by hand.**
Rejected: committing is promoting, as for the plugin's own session snapshot (ADR 0004). A private
engine worktree named by `IVY_LSP_DEV_ROOT` pins that worktree's commit.

**Pin once per session launch** rather than per server, with or without `/mcp` advancing it.
Rejected: per server, an `/mcp` reconnect serves the newest commit with no further rule.

**Refuse to start when the export fails**, with no way to run the working tree; or **fall back with
no switch** to run the working tree on purpose. Both rejected.

## Consequences

**A failed export runs the working tree and says so**: the launcher logs the failed call, its
stand-in and all of its error output, and prints one line on its standard error. **The working tree
can be run by choice**: a launch with `IVY_ENGINE_LIVE=1` (any of the plugin's spellings of "on")
runs it, so a session that lands engine code can see its own uncommitted edits. Otherwise an
uncommitted engine edit reaches no server; commit it, then restart the server (`/mcp` for the MCP
server, a fresh session for the Language Server).

**A snapshot is never removed under a running server.** Each start writes
`<snapshot>/.servers/<pid>.json`, holding the server's pid and its process start time as `ps` reads
it. A snapshot goes once nothing has started from it for 14 days, never when it is the current
commit's, and never while a marker names a live server; a pid that is gone, or one now running with
another start time, is dead. When `ps` cannot answer, every snapshot that has a marker is kept.
Pruning never stops a server from starting. A file that cannot be removed is passed over in silence,
and so is a hook library that cannot be loaded (a failed import, a syntax error, an unreadable
file). Any other error of that library fails the export, and the server then runs the working tree
and says so.

**Not covered:**

1. A module or subpackage that exists only in the working tree and sits directly under `ivy_lsp/`.
   The editable install's finder answers for the package's immediate children, so in the engine's
   own environment such a name resolves from the working tree. A deeper one does not resolve at all.
   The uncommitted count includes untracked files, so such a file is counted.
2. The engine's dependencies. A `uvx` launch builds its environment from the working tree's
   declared requirements; only the engine's own code is pinned.
3. The Ivy compiler package, which stays an editable install of its source tree.
4. Engine commands run by hand, and test-suite runs, which read the working tree.
5. A Language Server child that outlives Serena: the marker names Serena's pid.
6. The launcher tier with no local engine tree, which runs a published release.
7. `git clean -fdx` at the PANTHER worktree root. It deletes the code under every running server,
   as it deletes the plugin's session snapshots. **Never run it there.**
