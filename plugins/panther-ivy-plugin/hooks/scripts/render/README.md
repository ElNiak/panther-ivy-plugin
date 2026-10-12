# render/

Hooks that render Ivy tool results, project state, workflow-aware annotations, and session summaries.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `tool-result.py` | PostToolUse | `ivy_*` | Format MCP-tool output as user-facing prose / tables. |
| `project-md.py` | PostToolUse | `mcp__.*ivy_workflow_state` | Regenerate `protocol-testing/<protocol>/PROJECT.md` rolled-up view. |
| `workflow-aware-annotation.py` | PostToolUse | `Write\|Edit\|Agent` | Surface workflow-aware annotation + the session's statusline current-test write. |
| `summary/main.py` | SessionEnd | (none) | Write the Session summary a last time (entry point of the `summary/` package; `summary/build.py` builds and writes it, for this hook and for `record/turn-end.py` at each turn end). |

See `.claude/rules/output-style.md` for the systemMessage prefix conventions.
