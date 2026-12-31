# mcp/

Hooks that monitor MCP-tool health, suggest retries after failures, and surface MCP state to the user.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `health.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__.*` | The *liveness* link of the ivy-tools preflight chain: circuit breaker that denies after 3 consecutive definitive failures. |
| `indexing-ready.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__.*` | The *readiness* link: deny MCP tool calls until the index is ready, degrading to an advisory after 6 consecutive denials. Its module docstring holds the chain's contract table. |
| `unknown-params.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__.*` | The *well-formedness* link: warn, never deny, when a call carries a parameter the tool does not declare. |
| `plan-approved-watermark.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__.*` | Before this session appends a `plan_approved`, drop an ownership watermark in the side-state slot `PLAN_APPROVED` so G0b can tell its own plan from a concurrent session's. Observe-only; not part of the chain. |
| `activity.py` | PostToolUse | `mcp__plugin_panther-ivy-plugin_.*` | Mark per-session activity flag for any panther-ivy MCP tool call. On an ivy-tools call it also heals `mcp`: a cached `down` or `unknown` becomes `up` once a newer server of this session is alive (`lib/mcp_heal.py`; Statusline Repair ticket 62). |
| `retry.py` | PostToolUseFailure | `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_(status\|diagnostics\|model_info\|coverage\|index\|verify)` | Suggest one retry, in per-tool wording, and append `progress{kind: mcp_retry}` while a workflow is active. A refused call (`invalid_argument`, `file_not_found`, `unknown_action`) gets the row and no suggestion. It never re-invokes anything: a `type: "mcp_tool"` handler could, but it would repeat every failed call its matcher selects, with nobody judging the cause first, and the model would not see a successful reply, so the hook asks and the model decides. |
| `indexing-wait.py` | SessionStart | (none) | Wait for the ivy-lsp MCP server to be ready; skipped on the `compact` and `fork` sources, which inherit context. |

Until 2026-09-22 (hook-review ticket 21) this table omitted `unknown-params.py` and
`plan-approved-watermark.py`, gave the PreToolUse and `activity.py` matchers in forms that differed
from `hooks.json`, and described `retry.py` as an "Auto-retry" with no matcher.

See `.claude/rules/mcp-tool-reliability.md` for the canonical recovery pattern.
