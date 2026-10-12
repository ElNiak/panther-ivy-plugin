# pretooluse/

Event-folder residual: PreToolUse hooks that didn't fit a cross-event family.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `block-direct-ivy.py` | PreToolUse | `Bash` | Advisory hint when the user invokes Ivy CLI tools directly; suggests MCP equivalents. |
| `drift-advisory.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_(verify\|compile)$` | State the drift situation (index and last-result freshness) just before a verdict-bearing call; warns, never denies; deduplicated per session and per subject, re-announcing when the drift worsens. One of three drift surfaces; the other two are `workspace/detect.py`'s SessionStart card and `posttooluse/drift/ivy-edit.py`. |

`drift-advisory.py` was missing from this table until 2026-09-22 (hook-review ticket 21).

See `.claude/rules/iron-laws.md` (`NO_FIX_WITHOUT_VERIFY`) for context.
