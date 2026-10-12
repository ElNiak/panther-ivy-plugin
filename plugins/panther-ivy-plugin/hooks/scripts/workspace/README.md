# workspace/

Hooks that detect, scope, and notify changes to the active Ivy workspace.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `detect.py` | SessionStart | (none) | Detect the workspace by the launcher's rule (`scripts/workspace-common.sh::detect_ivy_workspace`, Statusline Repair ticket 41): a PANTHER root, else a `.ivyworkspace` root (standalone), else the cwd — no `.ivy`-file walk; write `IVY_WORKSPACE_ROOT` env file and seed the statusline cache. |
| `scope.py` | PreToolUse | `Write\|Edit` | On a `.ivy` edit, resolve the file's workspace **layer** (from `.ivyworkspace`'s `workspace_layers[].include_paths`) and warn — never block — when that layer is unregistered or is not among the active workspace's layers (`[ivy-workspace-scope] WARNING: <file> is outside the active workspace`). Every `.ivy` edit outside `ivy/include` also carries the iron-law card, the laws' only live delivery. |
| `change-notify.py` | PostToolUse | `mcp__.*ivy_workspace` | Surface a status-line banner when `ivy_workspace(action="set"\|"clear")` fires. |

Until 2026-09-22 (hook-review ticket 21) the `scope.py` row said the hook blocks edits outside the
active workspace's `protocol-testing/<name>/` tree. It has never blocked (ticket 18 ruled on
2026-09-21 that it warns permanently), and scope is layer membership, not a directory tree. The
`change-notify.py` matcher also differed from `hooks.json`.

No dedicated rule; see `skills/ivy/SKILL.md` for workspace context.
