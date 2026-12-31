# prompt/

Hooks that shape the system prompt at session entry and per-turn boundaries.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `using-plugin.py` | SessionStart | (none) | Inject the panther-ivy-plugin overview into the session system prompt. |
| `style.py` | UserPromptSubmit | (none) | Compose / apply the active output style on every user turn. |
| `orchestrator-entry.py` | UserPromptSubmit | (none) | The entry promise's prompt line: while this session has not loaded the orchestrator, hand the model one line asking for `Skill(skill="panther-ivy-plugin:ivy")` before its first ivy-tools call or `.ivy` edit; record a typed scope command's turn (`SCOPE_COMMAND_TURN`) and another typed plugin command's turn (`PLUGIN_COMMAND_TURN`, which lifts nothing and silences the load line of `record/skill-invocation.py`), each ended at the next prompt that is no delivered notice (a background task's end, an agent's hand-back, another session gone idle). Workflow Navigation Landing 34 and 36. |

See `.claude/rules/output-style.md` for the systemMessage prefix table.
