# posttooluse/gates/

Parametric PostToolUse gate dispatcher for the G0b / G2 / G3 / G5 quality gates.
(This line named only G2 / G3 / G5 until 2026-09-22, hook-review ticket 21; the table below always
had the `g0b` row.)

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `registry.py` | (data) | — | Declarative `Gate` entries — id, watched_tools, workflow_required, handler refs. Adding a gate is one entry here plus matching handlers in `gate_handlers.py`. |
| `gate_handlers.py` | (data) | — | Per-gate `parse_<id>`, `predicate_<id>`, and `dispatch_<id>` handlers. `dispatch_<id>` owns the `additionalContext` directive prose, the `gate_dispatched` journal payload, and the T2 `systemMessage`. |
| `run-gate.py --id g2,g3` | PostToolUse | `Edit\|Write\|NotebookEdit` | G2 modeling + G3 test-spec gates (both fire under `build`, `refine` or `review`, on a file under the workflow's own protocol directory by its real path), in **one** process. A layer or test spec written outside that directory is owed to no gate: nothing is journalled, and one line for the user and one sentence for the model say so. Their predicates (`_is_layer_file` / `_is_test_spec`) are mutually exclusive, so at most one fires, and each still runs its own `dispatch_g<N>` — the journal's `gate_dispatched{gate: g2\|g3}` keeps the ids it always had. |
| `run-gate.py --id g0b` | PostToolUse | `Edit\|Write\|Bash\|NotebookEdit` | G0b plan-fidelity gate (no workflow constraint). **The only gate that wants `Bash`**, which is why it has its own matcher: g2/g3 declare `watched_tools` without Bash, so registering them on it spawned two Python processes per Bash event to no-op immediately — ~16,500 of them across 8,244 observed Bash events. |
| `run-gate.py --id g5` | PostToolUse | `ivy_iut_test` | G5 trace-analysis gate (no workflow constraint). |

The parametric runner threads a single `ctx` dict through the per-gate
handler pipeline: tool-name match → `parse_input` → `predicate` →
workflow gate (if `workflow_required`) → `protocol_dir` resolution →
`dispatch`. Each `dispatch_<id>` appends a `gate_dispatched` journal
event and emits a T2 `systemMessage` (`<event> appended to journal at
<path>`) so the per-file AST-discipline scanners
(`tests/test_hook_output_discipline.py`,
`tests/test_observability_write_discipline.py`) can verify path
construction goes through `journal_path(...)`.

See `.claude/rules/journaling-contract.md` §3 for the `gate_dispatched` event schema.
