# Hook Lifecycle Reference

How the tool-invocation pipeline behaves, and which tools arrive already rendered.

**This file carries no per-hook inventory, deliberately.** It used to list every registered script
event by event, duplicating `hooks/scripts/INDEX.md`, which is generated from `hooks.json` by
`scripts/render-hooks-index.py`. The hand-maintained copy rotted, as a second inventory always does:
by 2026-09-10 it claimed `prompt/style.py` "was removed" in one section while describing it running
in another, listed `run-gate.py --id g2` and `--id g3` as separate registrations after they had been
merged into one, and omitted — among others — `mcp/retry.py` (leaving `PostToolUseFailure` looking
like observability only), `record/return-shape.py` and `record/agent-dispatch.py` at `SubagentStop`,
`journaling/contract-inject.py` at `SubagentStart`, and **eight of the sixteen** `PostToolUse`
registrations.

**For "which hooks fire on event X", read `hooks/scripts/INDEX.md`.** It is regenerated from
`hooks.json` and pinned by `tests/test_hooks_index_is_current.py`, so it cannot drift for longer than
one test run. What stays here is what a generated inventory cannot express: what does and does not
constrain hook ordering, what can block a call, which events drop `additionalContext`, and the
rendering contract.

## Lifecycle

```
User prompt → UserPromptSubmit hooks → Claude selects tool
  → PreToolUse hooks → Tool execution → PostToolUse hooks → Result to Claude
```

`PostToolUseFailure` replaces `PostToolUse` when the tool itself returns an error; the two are
mutually exclusive, so a hook that must see every call has to register on both.

## There is no SessionStart env-var ordering dependency

This file asserted one until 2026-09-10: that `workspace/detect.py` must run before
`cleanup/stale-pids.py` and `mcp/indexing-wait.py` because it exports `IVY_WORKSPACE_ROOT` and
friends for them to consume. **The code explicitly denies it.** `workspace/detect.py` writes those
variables to `CLAUDE_ENV_FILE`, and Claude Code sources that file **before Bash *tool* invocations
only — never before hook subprocesses**. No downstream hook can read them from its own environment,
so there is nothing for an ordering to protect. Hooks that need the workspace root call
`lib.workspace_root.resolve_workspace_root()` in-process.

The cost of the false claim was concrete: `cleanup/stale-pids.py`'s Phase 2 once gated on exactly
those env-var-only helpers and therefore **silently no-op'd on every session**. The repair was to
resolve in-process, not to reorder anything.

**The real ordering hazard is a different one, and it has been removed.** `mcp/indexing-wait.py` used
to depend on `cleanup/stale-pids.py` having already cleaned up; it now consults the MCP PID and port
files itself, which eliminates the coupling rather than ordering around it. Prefer that shape: a hook
that reads the state it needs cannot be broken by a registration reshuffle.

**PostToolUse hooks fire in parallel** and their `hooks.json` order guarantees nothing — see
`.claude/rules/postuse-hook-ordering.md`. What keeps concurrent journal writers from clobbering each
other is the `flock` in `append_journal_event`, not registration order.

## Blocking

A PreToolUse hook blocks a tool call by emitting `permissionDecision: "deny"` via
`emit_hook_output(deny_reason=...)`. No other event can block: at PostToolUse the tool has already
run, and at SubagentStop the agent's work is already on disk. A subagent's own report is a tool call too:
`pretooluse/report-object.py` denies a specialist's `SubagentHandback` once when the report holds no JSON
object.

**`additionalContext` does not reach the model on every event, and the exceptions are not the ones
this file used to name.** Measured against the 2.1.267 runtime's own zod union — decompiled and then
confirmed on the wire — of the 12
events this plugin registers:

- **Nine accept it**: PreToolUse, PostToolUse, **PostToolUseFailure**, SessionStart, SubagentStart,
  UserPromptSubmit, Notification, Stop, SubagentStop.
- **`PreCompact` and `SessionEnd` are not in the union at all** — an envelope carrying
  `hookSpecificOutput` makes the whole hook log as `failed to run`.
- **`PermissionRequest` takes `decision{…}` only**; an `additionalContext` there validates and is
  silently dropped, because zod strips unknown keys.

Two of the nine deliver somewhere other than where you would guess, and this is the part that
matters for design. **`Stop` delivers to the main model as a continuation of the same turn** — the
payload's `stop_hook_active` is the loop guard, and an emitter that ignores it re-fires
indefinitely. **`SubagentStop` delivers to the ENDED SUBAGENT's own continuation; the parent
receives nothing.** So "a SubagentStop hook cannot tell the orchestrator anything" still holds, and
it is still why the 2-of-3 critic vote is aggregated by the orchestrator rather than by the hook
that sees all three verdicts — but the reason is the delivery target, not a rejected envelope.

Note also that this plugin's `lib/hook_utils/io.py` keeps its **own** allowlist, narrower than the
runtime's, and drops `additional_context` before the runtime ever sees it. An in-repo measurement of
"the runtime rejects this" may really be measuring that allowlist. One kind of `SubagentStop` is let
through beside it: the first stop of a run, whose input names the agent and says `stop_hook_active` false.
`record/return-shape.py` uses it to give a specialist that ended on plain text one more turn to send its
JSON object, and its own mark keeps that to once for each agent.

A hook also **cannot report its own timeout**: SIGTERM arrives, a handler runs, and neither stdout
nor stderr reaches anyone. The observable signature of a timeout is the *absence* of the hook's line.
See `.claude/rules/output-style.md`.

## Rendering rules

### Rule 1 — do NOT reformat hook-rendered tools

The server formats every reply itself, and `render/tool-result.py` (PostToolUse) adds one verdict line
(`ivy_verify`, `ivy_compile`, `ivy_iut_test`) or a one-line key/value digest for the user (the other five)
on these eight. A second formatting pass duplicates or corrupts them:

`ivy_verify` · `ivy_compile` · `ivy_iut_test` · `ivy_diagnostics` · `ivy_coverage` · `ivy_quality` ·
`ivy_assumptions` · `ivy_manifest`

### Rule 2 — read the reply header, then present

Every ivy-tools reply is markdown that opens with its reply header: `**Outcome**`, then `**Reason**`,
`**Detail**`, `**Evidence**` and the other outcome lines, the `> ` context banner, `**Preserved**`, and the
values hooks read, then a blank line and the tool's body. ivy-lsp sends no `structuredContent` on stdio,
so there is no JSON object to read a field from: read a value from its header line,
and the rest from the body's sections. Present what matters as prose or a table per
`output-styles/ivy-guided.md` § "Citation and formatting"; never paste a reply whole.

### Rule 3 — rendering style follows the workflow overlay

`render/tool-result.py` reads the active workflow overlay, composed by `prompt/style.py` on
UserPromptSubmit, to choose verbosity, structure and tone. The same verification failure renders as
diagnostic prose under `refine` and as a summary table under `review`.

### The authoritative list

The `rendering` field in `_TOOL_METADATA` (`ivy_lsp/mcp/tools/__init__.py`) decides which tools are
hook-rendered. Rule 1's eight names are reproduced above because they are short and load-bearing at
the point of use; **for anything else, read `_TOOL_METADATA`** rather than a table here. The
per-tool `raw`/`hook` table this file used to carry was a third inventory and is gone with the rest.
