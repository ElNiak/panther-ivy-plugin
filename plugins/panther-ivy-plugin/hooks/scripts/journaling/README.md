# journaling/

Hooks that maintain the workflow-journal contract.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `contract-check.py` | SessionStart | (none) | Verify the journaling contract and its two companions are readable and declare every required section; report `[ivy-contract] BROKEN: …` to the user and the model if not. Exits 0 on every path, so it never blocks anything (hook-review tickets 25 and 32). |
| `contract-inject.py` | SubagentStart | (none) | Inject the journaling contract into a dispatched plugin specialist's context. |

See `.claude/rules/journaling-contract.md` for the contract specification.
