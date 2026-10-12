# Hooks

<purpose>
Hook registrations for the panther-ivy-plugin live in `hooks.json`.
Individual script files live under `hooks/scripts/` (see
`hooks/scripts/README.md` for the language and naming conventions —
every hook is Python 3 and goes through `hook_utils.emit_hook_output`).
**Which hooks fire on which event, with their matchers, is
`hooks/scripts/INDEX.md`** — generated from `hooks.json` by
`scripts/render-hooks-index.py` and pinned by
`tests/test_hooks_index_is_current.py`. Never hand-edit it, and never
start a second inventory beside it: the one that used to live in
`hook-lifecycle.md` rotted precisely because nothing failed when it did.
`skills/ivy-toolkit/references/hook-lifecycle.md` now carries only what a
generated table cannot — what does and does not constrain hook ordering
(it asserted an env-var dependency the code denies), what can block a
call, and the rendering contract.
</purpose>

## Related References

- `hooks/scripts/README.md` — script-naming convention (kebab vs. snake case).
- `hooks/scripts/INDEX.md` — the generated per-event registration inventory (all 12 events).
- `skills/ivy-toolkit/references/hook-lifecycle.md` — SessionStart ordering, what can block, which events drop `additionalContext`, and the tool-rendering rules.
- `.claude/rules/gap-markers.md` — the `[GAP: #NN]` marker contract that the G2/G3/G4/G5 adversarial hooks write.

<integration
  related-skills="ivy-toolkit (hook-lifecycle reference), ivy (orchestrator; aggregates the critic fan-outs these gates dispatch)"
  related-rules=".claude/rules/gap-markers.md"
  state-files=".panther-ivy/active-workflow, .panther-ivy/workflow-journal"
  observability="JSONL events under $IVY_OBSERVABILITY_DIR/sessions/"/>
