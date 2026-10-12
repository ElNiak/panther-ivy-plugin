# session/

SessionStart hooks not covered by another family. The `start/` subdir
hosts the self-test that runs early in the SessionStart sequence.

| Subdir | Purpose |
|---|---|
| [`start/`](start/) | `check-hook-paths.py` — two self-tests over the hooks tree. **Paths**: every `${CLAUDE_PLUGIN_ROOT}/hooks/scripts/...` path in `hooks.json` resolves on disk. **The tree** (hook-review map #11 ticket 10, from ticket 09's ruling of 2026-09-21): every registered script imports and `pyflakes` finds no undefined name under `hooks/scripts`, via `lib/hook_utils/tree_check.py` under a 6 s budget inside a 10 s registration; a skipped check is told to the user and the model. Both are advisory and the script **always exits 0** — the runtime skips a missing hook and continues, and a crashed gate fails open by ruling. |

The bulk of session-lifecycle work lives elsewhere: workspace detection
in `workspace/detect.py`, stale-state cleanup in `cleanup/`, contract
injection in `journaling/contract-inject.py`. This folder is reserved
for early self-tests that gate the rest of the SessionStart cascade.

See `.claude/rules/journaling-contract.md` §1 for the SessionStart
ordering and `start/README.md` for the self-test details.
