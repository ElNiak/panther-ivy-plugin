---
description: "Recovery pattern for ivy-tools MCP failures (schema not loaded via InputValidationError, server dead, tool-specific error). Differentiates reliability failures from verification findings; specifies the ToolSearch retry, then what a specialist and the main conversation each do."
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

**A call with an undeclared parameter is refused, and nothing runs.** Claude Code
does not validate a call against the tool's schema before sending it (measured on
the wire 2026-09-10). The server answers ERROR `invalid_argument` and names the
parameter, the declared one nearest to it, if any is near, and all declared ones.
The PreToolUse hook `mcp/unknown-params.py` says the same in `[ivy-params]` before
the call, since a server keeps the engine it was started with: one from before the
refusal drops the parameter and runs with defaults. A result that comes back for such
a call does not reflect the parameter, unless the engine is newer than the plugin and
has it; `/mcp` starts this session's MCP server on the current engine. A call that one
server passes on to another with a different engine runs without the parameters that
one lacks, and a warning in the reply names them. A passed-on call of `ivy_index` is
refused then too, because it could start a build nobody asked for.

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
   - **A specialist agent ends its run.** It cannot ask the user and dispatches
     nobody, so it sets `next_dispatch_hint` to `triage: <what the tool said>`, the
     `triage:` hint of its procedure's Terminal state, and the loop dispatches
     triage. A procedure that names another ending for this case, as triage's own
     does, is followed instead.
   - **The main conversation, and nobody else,** presents `AskUserQuestion` with
     three options:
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
- **Refused argument** (reason `invalid_argument`, `file_not_found` or
  `unknown_action`, or the server's own "validation error"): the call names a
  parameter or a value the tool does not take, a path that does not exist or an
  action Ivy does not export. Correct the argument the message names;
  the same call is refused again, so never retry it unchanged.
- **MCP server dead** — all tool calls fail consistently. Route to `triage`
  first rather than retrying individual tools. After `No such tool available …
  has disconnected`, the main conversation asks the user to run `/mcp` first.
- **Tool-specific error** (e.g., `ivy_verify` returning `status: FAIL`,
  `ivy_compile` returning a compile error with line numbers) — this is a
  verification / compilation finding, not a reliability issue. Handle per
  the owning workflow's failure-diagnosis procedure; do not apply this
  rule's recovery pattern.

## Automated retry for read-only tools

Six ivy_* MCP tools trigger a retry *suggestion* via the `mcp/retry.py` PostToolUseFailure hook: `ivy_status`, `ivy_diagnostics`, `ivy_model_info`, `ivy_coverage`, `ivy_index` and `ivy_verify`. The hook emits a `progress{kind: "mcp_retry", tool: "..."}` journal entry regardless of outcome, so these failures are visible in `ivy_workflow_state(action="get_journal")`. A refused call, whose reply reads `invalid_argument`, `file_not_found` or `unknown_action`, gets the journal entry and no suggestion: the same call would be refused again. A `timeout` above the tool's budget is such a refusal.

**"Automated retry" was never accurate and the allowlist was measured wrong** (both corrected 2026-09-10). The hook has no re-invoke primitive — it emits `additionalContext` asking the model to retry, which the model may decline. And the four read-only tools it originally guarded recorded **zero** failures across 643 PostToolUseFailure events, so it had never fired once; the tools that actually failed were `ivy_index` (4×) and `ivy_verify` (1×). The allowlist is now chosen from observed failures rather than from idempotence, which was reasoning about a re-invocation that does not happen.

Idempotence still governs the *wording*, so the suggestion is per-tool. `ivy_verify`'s is the one that matters: a long verification is **expected** (BGP's `this` isolate ran out of time on every entry point when it was measured) and an empty `raw_output` is not evidence of a solver hang, so its text tells the reader to retry only on an infrastructure fault, to retry a reply lost in flight that is recoverable unchanged within the window it names (narrowing the isolate would start a second run while the engine may still be finishing the first), to look at `ivy_status(mode="progress")` when that reply is lost too and call one last time only when it shows the call in flight or done, not to retry a reply that reads `Recoverable: false`, to make a call whose reason is `aborted` (the run died, or the Ivy engine ended) once more, unchanged, and then stop, unless the engine had ended and that second reply is lost but recoverable, which is looked up the same way before one last call, and otherwise to narrow the isolate or raise the timeout — never to re-run a timeout as though it were a flake. It also notes that `ivy_verify` writes a `verify_result` entry, so a retry that runs again adds a second one, while a retry answered from the earlier run (Recovered from) adds none. `ivy_index`'s text advises no new build after a timeout or a reply that reads `still_computing`: the build goes on as the job `index:<protocol>` or `index:all`, which `ivy_status(mode="progress")` shows and `ivy_index(protocol="<protocol>", action="stop")` ends.

`ivy_iut_test` is deliberately **not** covered: it runs a real implementation against a real network environment, so a re-run is expensive and its failures are findings rather than transients. Handle them in the owning workflow; when the tool itself is unavailable, step 2 above says who ends the run and who asks.

> **PROVEN 2026-09-10 — this note previously said "unproven, probe it before relying on it".**
> The runtime does honour `hookSpecificOutput.additionalContext` on **PostToolUseFailure**: the event
> is in the 2.1.267 zod union (read from the binary) and was observed delivering on the wire —
> `provided additionalContext (199 chars)` in the debug log, with the parent transcript carrying the
> three failures that produced it. So the retry suggestion does reach
> the model, and `io.py:48-56`'s assertion is correct. What remains unproven is only whether the
> model *acts* on it — the hook has no re-invoke primitive and asks rather than retries.

## Relationship to other rules

- `agent-dispatch` rule (cluster 10, `.claude/rules/agent-dispatch.md`):
  analogous pattern for agent-dispatch failures; this rule covers MCP
  tool calls specifically.
- Structured `progress` payloads (cluster 7): the `progress` events written
  by this rule reuse the `{kind, ...}` payload schema that the attempt-
  counter persistence uses, so they stay greppable in the journal alongside the other structured `progress` kinds.
