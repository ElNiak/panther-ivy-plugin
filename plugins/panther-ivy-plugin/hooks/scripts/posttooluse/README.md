# posttooluse/

PostToolUse hooks split by purpose: structural linters under `lint/`,
adversarial gate dispatchers under `gates/`, and drift reporting under `drift/`.

| Subdir | Purpose |
|---|---|
| [`gates/`](gates/) | G0b / G2 / G3 / G5 adversarial gate dispatchers. `run-gate.py` runs three registrations — `--id g2,g3` (one process for both), `--id g0b` and `--id g5` — sharing the dispatcher logic in `gate_handlers.py` (PR3 deduped these from three separate scripts). |
| [`lint/`](lint/) | `ivy.py` — post-write `.ivy` structural lint. `python-format.py` — ruff auto-fix on `.py` writes. `tree-check.py` — static self-check of the plugin's own `hooks/` tree after an edit that touched it. |
| [`drift/`](drift/) | `ivy-edit.py` — says when a `.ivy` edit has just invalidated a recorded verdict. |

Until 2026-09-22 (hook-review ticket 21) this table did not list `drift/` or `tree-check.py`, and
described the gates as G2 / G3 / G5 run as `--id g2`, `--id g3` and `--id g5`, omitting G0b.

Direct files:

- `__init__.py` — empty namespace marker so `from posttooluse.gates.X import Y` resolves at import time.

See `.claude/rules/iron-laws.md` for the role of G2 / G3 / G5 gates in the
build and refine workflows, and `.claude/rules/output-style.md` for
the `[G2/G3/G5 ... gate]` systemMessage prefix table.
