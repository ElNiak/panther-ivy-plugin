---
status: accepted
date: 2026-09-23
---

# Sessions run a pinned session snapshot, never the live tree

The plugin is developed in a shared checkout that several Claude Code sessions load at once with
`--plugin-dir`, so until this decision every hook invocation ran whatever bytes were on disk at
that instant, including a peer's half-finished edit. We decided that a maintainer session is
launched through `scripts/launch/ivy-claude`, which exports the plugin repo's committed `HEAD`
(`HEAD:plugins/panther-ivy-plugin`) once per commit into `<PANTHER root>/.plugin-snapshots/<sha>/`
and passes that directory as `--plugin-dir`. The session runs that commit for its whole life, and
committing is promoting: the next launch takes the new commit. The hook-review map ruled it
(ticket 36, 2026-09-21) after three mid-edit crashes were measured and no committed tree was ever
found broken. One of those crashes, in `run-gate`, came 33 minutes into its session, and the
runtime logged it as a `success` because the crash guard exits 0.

This does **not** overturn the map's ruling that edits land in the live tree. They still do, and
sessions run a snapshot of what has been committed there. It complements the **tree check** of
ticket 09 (ADR-less; `lib/hook_utils/tree_check.py`) rather than replacing it: the tree check
*detects* a broken tree, at every session start and in the editing session, and the snapshot
*prevents* every other session from running one. Both were demonstrated on 2026-09-23 in one
window: `workspace/detect.py` was deliberately left with an undefined name. The editing session's
tree check flagged it at once, and a snapshot session started inside the window (debug
`e5014755`, `.plugin-snapshots/50462cd…`) rendered its card with no hook error.

## Considered options

**A promoted ref, advanced by hand.** Sessions would run a ref a maintainer moves deliberately.
Rejected: it adds a step to every change, and the step is the kind that gets skipped.

**Follow `HEAD` through a moving symlink.** Rejected: Claude Code reads `hooks.json` once, at
launch, so a session's manifest could name a script that a later commit deleted.

**Keep the live tree, rely on the tree check alone.** Rejected as insufficient. The tree check
tells every session that it is inside a broken window, but every session is still inside it
until the editor repairs the tree.

**A sourced shell function as the launcher.** This was the first landing (plugin `86ac027`).
Rejected by the user on 2026-09-23: nobody, maintainer or installer, is to edit `~/.zshrc`. It
also failed in practice, because the first snapshot attempt ran the live tree: the function was
not defined in the shell that started `claude`. The launcher is an executable run by path, with
no shell configuration (`66e93e4`). A symlink to it works.

## Consequences

**Landing sessions run live, by opt-in.** A session that lands hook changes starts as
`IVY_PLUGIN_LIVE=1 …/ivy-claude`. It is the only session exposed to its own mid-edit states,
which is what lets it see and repair them. The ruling gave a second reason: that a snapshot
session would not receive the maintainer rules, because plugin `paths:` globs resolve relative
to the plugin root. It was measured on 2026-09-23 and **retired**. A snapshot session that Reads
a live hook file receives the same twelve `.claude/rules/*.md` from the live tree as a
live-tree session does. They are delivered because the live directory is inside the project the
session works in, not because it is the plugin root.

**The card says which bytes a session runs.** `workspace/detect.py` adds a `Plugin:` line to the
`[ivy-workspace]` card for both the user and the model. A snapshot line names its commit and the
count of uncommitted plugin changes it is not running. A live line says `opt-in`,
`snapshot failed: <reason>`, or `not launched through the wrapper`. The case is decided by the
plugin root's path. The launcher's variables supply only the mode, the reason and the count.

**Someone who installs the plugin is outside all of this.** An installed plugin runs from Claude
Code's own versioned cache, which no edit reaches mid-session, so it already has what a snapshot
gives. It gets no `Plugin:` line, never meets the launcher, and is never asked for shell
configuration. The launcher and `scripts/session-snapshot.py` ship in the bundle's `scripts/`,
beside the other maintainer-only tools, and do nothing unless someone runs them.

**If the export fails, the session launches live and says so loudly**, on the terminal and on the
card. A snapshot is pruned once it has not been launched for 14 days, unless it is the current
`HEAD`. Snapshots live at the PANTHER worktree root, git-ignored there.

**Not covered:**

1. A malformed manifest in a live or fallback session. No hook can observe the manifest that
   registers it. The committed manifest is guarded by `tests/test_hooks_json_contract.py` and
   the tree check.
2. Sessions not launched through the launcher, and opt-in or fallback sessions. The tree check
   still covers them.
3. The `statusLine` command. It is configured in the user's settings and runs the live
   `scripts/statusline/main.sh` on every render.
4. The engine (ivy-lsp). Each server the plugin starts pins it on its own, to an engine snapshot
   of the engine tree's current commit (ADR 0008), whether or not the session runs a session
   snapshot. No hook reads `PANTHER_IVY_PLUGIN_DEV_ROOT`, so the hooks themselves do run from the
   snapshot.
5. `git clean -fdx` at the PANTHER worktree root. It deletes snapshots that running sessions
   execute, and every hook in those sessions then fails with "file not found", outside any
   guard, until relaunch. **Never run it there.**
6. Timeouts, which belong to hook-review ticket 12.
7. A session that outlives the 14-day prune of its own snapshot loses its hooks exactly as under
   item 5. Fourteen days is well past any measured session. The rule is stated rather than
   engineered around.
8. The snapshot carries the committed `evals/` tree. Unlike the GEPA harness's frozen copy, it
   holds committed bytes only, so it does not grow with runs.
