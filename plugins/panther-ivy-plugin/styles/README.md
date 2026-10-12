# styles/

Plugin-internal rendering assets composed at runtime by hooks. **Not** user-facing
output styles — for those, see the sibling `output-styles/` directory.

## Subdirectories

| Subdir            | Consumer hook                                | Role |
|-------------------|----------------------------------------------|------|
| `overlays/`       | `hooks/scripts/prompt/style.py` (UserPromptSubmit) | One overlay per workflow (build, refine, review, triage, experiment, meta), composed on top of the Ivy Guided output style while this session's own workflow is active. Each opens by naming what it overrides and carries Voice, Mandatory sections, Tool-result presentation, Procedure reminders, a Hand-off table for the loop, and one `### When <agent> returns` section per specialist; the most recently dispatched specialist's section is tagged active. `tests/test_overlay_contract.py` holds the shape. |
| `summaries/`      | `hooks/scripts/render/summary/build.py`, for `record/turn-end.py` (Stop) and `render/summary/main.py` (SessionEnd) | The session summary's templates: one per workflow plus `none.md`, the general section. Markdown with `{field}` placeholders; a line whose fields are all empty is dropped. Rendered at each turn end of a session that touched Ivy, and a last time when it ends, from this session's own journal rows into `session-summary.md` in its observability directory. `tests/test_summary_templates.py` holds every placeholder to a field the hook computes. |

`tool-renderers/` was removed on 2026-09-23 (style-composition map, ticket 11). No code read it: it
described per-workflow wording that `hooks/scripts/render/tool-result.py` hardcoded, and it had
drifted from that code. The hook now emits one workflow-neutral verdict line, and its code and
tests are the spec.

## Why split from output-styles/

The harness owns the user-facing output style namespace; the plugin owns its
own internal rendering assets. Mixing them would conflate two ownership models:

- `output-styles/*.md` are loaded by the harness style picker and become part of
  the system prompt for the whole session.
- `styles/**/*.md` are loaded by the plugin's hooks at specific events; they do
  not enter the system prompt, only `additionalContext` for the relevant tool
  call or summary.

Future contributors must not consolidate the two directories; the split is a
deliberate ownership boundary.

## Adding a new overlay/summary/renderer

1. Drop the markdown file under the appropriate subdirectory using the existing
   per-workflow or per-tool naming convention.
2. The consumer hook discovers it on the next session (no `hooks.json` edit
   needed for the standard naming pattern).
3. Add a row to the table above so the new file is discoverable.
