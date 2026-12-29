# Tool Invocation Examples

Single source of truth for ivy-tools MCP parameter shapes that exceed brief inline narrative. Other skills cite this file via the `Skill` tool when they need a multi-line invocation block or a long inline signature; brief mentions like `ivy_diagnostics(mode="structural")` in tables and narrative prose may stay in place.

## ivy_diagnostics

Modes: `structural` | `full` | `dashboard` | `collisions`.

Structural (fast pre-verification check; milliseconds):
```
mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_diagnostics(
  relative_path="<file>",
  mode="structural"
)
```
Catches missing `#lang`, unmatched braces, unresolved includes, parameter-name collisions, missing `init`. Run before every `ivy_verify` to short-circuit failure feedback in milliseconds.

Full (5-layer; tens of seconds), dashboard (Phase 4 reporting), collisions (cross-workspace symbol-collision scan) follow the same call shape with `mode="full"`, `mode="dashboard"`, or `mode="collisions"`.

## ivy_verify

```
mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify(
  relative_path="<file>",
  protocol="<protocol>"
)
```
Returns a structured verdict; on FAIL, populates a `diagnostics` array. `protocol` names the home
the `verify_result` row is filed in (the workflow's protocol, or `plugin`); without it the run is
not journalled and the result's `warnings` say so (journal map ticket 16). Timeout policy and the full output schema are in `references/timing-and-concurrency.md` (slow tier). The PreToolUse hook injects a tip recommending `ivy_diagnostics(mode="structural")` first; honour it.

## ivy_propagation

Modes: `variants` | `serdes` | `impact`.

Impact (canonical change-impact analysis):
```
mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_propagation(
  type_name="<type>",
  change_type="add_field|add_variant",
  mode="impact"
)
```
Returns the `auto_propagate` / `manual_review` / `unaffected` classification. Single source of truth for which files to edit on a type change; see the `propagation-patterns` skill (Authority Rule) for the full rule set. The skill must not independently classify files.

Variants and serdes modes use the same call shape with `mode="variants"` or `mode="serdes"`. Both have the tier `fast` and do not require the impact-mode arguments.

## ivy_iut_test

```
mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_iut_test(
  protocol="<protocol>",
  test_name="<test>",
  iut_name="<iut>"
)
```
The active workspace must be set via `ivy_workspace(action="set", group="<protocol>")` before invocation. Exit-code interpretation and the 9-step output analysis procedure are documented in `skills/experiment-ops/references/iut-output-analysis.md`.

## ivy_compile

```
mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile(
  relative_path="<file>",
  target="test"
)
```
Produces a test-mode binary. Compilation failures return `diagnostics`; consult `skills/verification-failures/references/debugging-methodology.md` for the pre-fix research.

## See also

- `references/tool-catalog.md` — per-tool parameters, errors, tiers, rendering.
- `references/timing-and-concurrency.md` — performance tiers, timeouts, concurrency model.
- `references/error-reference.md` — cross-cutting error patterns and recovery.
- `references/hook-lifecycle.md` — the hook pipeline wrapping these tools: what can block a call, and which results arrive already rendered. For the per-event registration list, `hooks/scripts/INDEX.md`.
