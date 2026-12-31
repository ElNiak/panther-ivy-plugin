# pretooluse/

Event-folder residual: PreToolUse hooks that didn't fit a cross-event family.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `block-direct-ivy.py` | PreToolUse | `Bash` | Advisory hint when the user invokes Ivy CLI tools directly; suggests MCP equivalents. |
| `drift-advisory.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_(verify\|compile)$` | State the drift situation (index and last-result freshness) just before a verdict-bearing call; warns, never denies; deduplicated per session and per subject, re-announcing when the drift worsens. One of three drift surfaces; the other two are `workspace/detect.py`'s SessionStart card and `posttooluse/drift/ivy-edit.py`. |
| `orchestrator-entry.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__.*`, and `Write\|Edit` | The entry promise's backstop: deny a main-thread ivy-tools call or `.ivy` write while this session has not loaded the orchestrator (`ORCHESTRATOR_ENTERED`), the reason naming `Skill(skill="panther-ivy-plugin:ivy")`. A subagent's call, a non-`.ivy` write and a typed scope command's turn pass. Workflow Navigation Landing 34. |
| `report-object.py` | PreToolUse | `SubagentHandback` | The report check: refuse a specialist's report that holds no JSON object, or only an empty `{}`, once for each agent (`REPORT_ASKED`), the reason naming the object's keys. A critic, the auditor and any other agent pass, and so do a wrong or partial object, an odd payload, and a report whose mark cannot be saved. `record/return-shape.py` asks a specialist that ends on plain text. |

`drift-advisory.py` was missing from this table until 2026-09-22 (hook-review ticket 21).

See `.claude/rules/iron-laws.md` (`NO_FIX_WITHOUT_VERIFY`) for context.
