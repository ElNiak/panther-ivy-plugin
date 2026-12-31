# posttooluse/lint/

PostToolUse linters for `.ivy` and `.py` files written / edited inside the workspace.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `ivy.py` | PostToolUse | `Write\|Edit` | Structural lint of `.ivy` files a subagent writes: three checks — a `#lang` header (after any leading whitespace, of any version), balanced braces outside native blocks, string literals and comments, a non-empty file. A main-session write gets an `[ivy-noop]` line, because the main session receives the Language Server's diagnostics. It runs no other check. |
| `python-format.py` | PostToolUse | `Write\|Edit` | Auto-fix `.py` files via ruff. |
| `tree-check.py` | PostToolUse | `Edit\|Write\|Bash\|NotebookEdit` | Static self-check of the hooks tree after an edit that touched it — every registered script imports, `pyflakes` finds no undefined name. Logic in `lib/hook_utils/tree_check.py`; the SessionStart half of the same check is `session/start/check-hook-paths.py`. |

`tree-check.py` is the odd one out of the three: it lints the plugin's own
`hooks/` tree rather than the user's workspace, and it is the only one here
that fires on `Bash` — a shell command that rewrites a hook script leaves the
same mid-edit crash window as an `Edit` does. It decides by text match on
`hooks/`, so a command that names no such path is missed and picked up at the
next SessionStart. It imports `lib.hook_utils` lazily and always exits 0; see
`.claude/rules/output-style.md`'s two `[ivy-tree]` rows for the full contract.
