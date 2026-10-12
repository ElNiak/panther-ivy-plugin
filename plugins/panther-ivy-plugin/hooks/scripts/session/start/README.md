# session/start/

Event-folder residual: SessionStart hooks that didn't fit a cross-event family.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `check-hook-paths.py` | SessionStart | (none) | Two self-tests, both advisory, always exit 0. **Paths**: every `${CLAUDE_PLUGIN_ROOT}/hooks/scripts/...` path in `hooks.json` resolves on disk (`[ivy-meta]` on a miss). **The tree** (hook-review map #11 ticket 10, ruled by ticket 09 on 2026-09-21): every registered script imports and `pyflakes` finds no undefined name under `hooks/scripts` — `lib/hook_utils/tree_check.py`, 6 s budget inside a 10 s registration; `[ivy-tree] BROKEN (N): …` to the user and the finding list as `additionalContext` to the model, and a skipped check told to both, the clean case folded into the `[ivy-noop]` line. `lib.hook_utils` is imported lazily and a broken library is reported with the standard library alone. |
