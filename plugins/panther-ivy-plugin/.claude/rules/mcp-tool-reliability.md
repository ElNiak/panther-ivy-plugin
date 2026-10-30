---
description: "Recovery pattern for ivy-tools MCP failures (schema not loaded via InputValidationError, server dead, tool-specific error). Differentiates reliability failures from verification findings; specifies the ToolSearch retry + AskUserQuestion fallback chain."
paths:
  - "hooks/**"
# The old comment here claimed this rule was "not auto-injected". Measured 2026-09-09: with no
# `paths:` key it auto-loaded on the first Read of ANY plugin file. The runtime recovery pattern
# now ships as a card from hooks/scripts/mcp/retry.py on PostToolUseFailure, which fires at the
# moment of use -- edit the card and the pattern below together, or they drift.
---

# MCP Tool Reliability

The plugin's ivy-tools MCP server exposes 21 tools (counted from the engine
source 2026-09-10; `lib/hook_utils/tool_params.py` lists each one's declared
parameters). Schemas for deferred tools are loaded on demand via `ToolSearch`.
Tool schemas, or the MCP server itself, may become unavailable mid-session —
callers must not assume any given tool call succeeds.

**An undeclared parameter is not an error — it is silently dropped.** The
engine's argument model ignores unknown keys and Claude Code does not validate
a call against the tool's schema before sending it (measured on the wire
2026-09-10: an `ivy_workspace` call whose input was
`{"action": "get", "protocol": "minip"}` reached the server, lost the
undeclared key, and answered PASS on the workspace it already had). The
PreToolUse hook `mcp/unknown-params.py` names such keys in `[ivy-params]` and
suggests the declared parameter; the call itself proceeds with defaults. Read
that card before trusting the result.

**Every `ivy_workflow_state` write names its `protocol`.** Since 2026-09-22 (journal map
ticket 16) `set`, `clear`, `set_build` and `append_journal` are refused without one — a journal
row is filed in the home of the workflow it belongs to, never by the workspace setting, so the
tool no longer falls back to the active workspace on a write (reads still do). Pass the
workflow's protocol, or `plugin` for plugin-maintenance work, whose home is
`protocol-testing/.panther-ivy/`. Three refusals, told apart on purpose: no `protocol`; a name
that matches no directory under a root that exists; and no `protocol-testing/` under the
server's workspace root at all, where no name can resolve — the message names the root, so do
not correct the spelling of `plugin`. `ivy_verify` takes an optional `protocol` for the same
reason and writes no `verify_result` without it; the result's `warnings` say so.

## Canonical recovery pattern

1. **On `InputValidationError` from an MCP tool call** (the typical signal
   for a deferred-tool schema that is not loaded):
   - Append a `progress` journal event recording the failure:
     ```
     ivy_workflow_state(
       action="append_journal",
       protocol="<protocol>",
       event_type="progress",
       state='{"kind": "mcp_tool_unavailable", "tool": "<tool_name>", "reason": "schema_not_loaded"}'
     )
     ```
   - Call `ToolSearch({query: "select:<tool_name>"})` to re-load the schema.
   - Retry the tool call once. On success, continue.

2. **On second failure** (retry did not recover):
   - Append a second `progress` entry:
     ```
     progress{kind: "mcp_tool_unavailable", tool: "<tool_name>", reason: "retry_failed"}
     ```
   - Present `AskUserQuestion` with three options:
     - **Retry after fixing MCP server** — dispatch
       `Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent", prompt="Run the 9-step Ivy LSP + MCP health-check runbook and repair any failed steps.")`
       so the user sees the full diagnose-and-repair flow; when triage
       returns, continue at the current phase.
     - **Skip this step** — proceed without the tool's output; record an
       `escalation` progress row:
       ```
       progress{kind: "escalation", summary: "Skip <tool_name> due to unavailability", context: <why>}
       ```
     - **Abandon phase** — clear the active-workflow flag with
       `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned", detail="<tool_name> unavailable: <why>")`
       (the clear records `workflow_ended {abandoned}` itself) and append
       `progress{kind: "escalation", summary: "Abandon <workflow> phase after MCP tool unavailability", context: "<tool_name>: <why>"}`.
       The orchestrator's next turn starts cold, which is the intended
       outcome.

## Differentiating tool-call failures

Not every error from an MCP tool is a reliability failure — handle each
class differently:

- **Schema not loaded** (`InputValidationError`) — deferred-tool schema was
  not fetched. Auto-retry via `ToolSearch` usually fixes.
- **MCP server dead** — all tool calls fail consistently. Route to `triage`
  first rather than retrying individual tools.
- **Tool-specific error** (e.g., `ivy_verify` returning `status: FAIL`,
  `ivy_compile` returning a compile error with line numbers) — this is a
  verification / compilation finding, not a reliability issue. Handle per
  the owning workflow's failure-diagnosis procedure; do not apply this
  rule's recovery pattern.

## Automated retry for read-only tools

Six ivy_* MCP tools trigger a retry *suggestion* via the `mcp/retry.py` PostToolUseFailure hook: `ivy_status`, `ivy_diagnostics`, `ivy_model_info`, `ivy_coverage`, `ivy_index` and `ivy_verify`. The hook emits a `progress{kind: "mcp_retry", tool: "..."}` journal entry regardless of outcome, so these failures are visible in `ivy_workflow_state(action="get_journal")`.

**"Automated retry" was never accurate and the allowlist was measured wrong** (both corrected 2026-09-10). The hook has no re-invoke primitive — it emits `additionalContext` asking the model to retry, which the model may decline. And the four read-only tools it originally guarded recorded **zero** failures across 643 PostToolUseFailure events, so it had never fired once; the tools that actually failed were `ivy_index` (4×) and `ivy_verify` (1×). The allowlist is now chosen from observed failures rather than from idempotence, which was reasoning about a re-invocation that does not happen.

Idempotence still governs the *wording*, so the suggestion is per-tool. `ivy_verify`'s is the one that matters: a long verification is **expected** (BGP's `this` isolate hits the 600 s wall on every entry point) and an empty `raw_output` is not evidence of a solver hang, so its text tells the reader to retry only on an infrastructure fault and to narrow the isolate or raise the timeout otherwise — never to re-run a timeout as though it were a flake. It also notes that `ivy_verify` writes a `verify_result` entry, so a retry adds a second one.

`ivy_iut_test` is deliberately **not** covered: it runs a real implementation against a real network environment, so a re-run is expensive and its failures are findings rather than transients. Handle them in the owning workflow via the manual AskUserQuestion pattern documented above.

> **PROVEN 2026-09-10 — this note previously said "unproven, probe it before relying on it".**
> The runtime does honour `hookSpecificOutput.additionalContext` on **PostToolUseFailure**: the event
> is in the 2.1.267 zod union (read from the binary) and was observed delivering on the wire —
> `provided additionalContext (199 chars)` in the debug log, with the parent transcript carrying the
> three failures that produced it. Evidence:
> `.scratch/hook-tool-contract/research/01-delivery-by-event.md`. So the retry suggestion does reach
> the model, and `io.py:48-56`'s assertion is correct. What remains unproven is only whether the
> model *acts* on it — the hook has no re-invoke primitive and asks rather than retries.

## Relationship to other rules

- `agent-dispatch` rule (cluster 10, `.claude/rules/agent-dispatch.md`):
  analogous pattern for agent-dispatch failures; this rule covers MCP
  tool calls specifically.
- Structured `progress` payloads (cluster 7): the `progress` events written
  by this rule reuse the `{kind, ...}` payload schema that the attempt-
  counter persistence uses, so they stay greppable in the journal alongside the other structured `progress` kinds.
