# record/

Hooks that record events into the workflow journal and JSONL side-channels.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `askuserquestion.py` | PostToolUse | `AskUserQuestion` | Record question/answer payloads to JSONL + journal pointer. |
| `workflow-error.py` | PostToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_(verify\|compile\|diagnostics\|coverage\|iut_test\|quality)` | Record `error` and G4 `gate_dispatched` journal events. |
| `journal-stamp.py` | PostToolUse | `mcp__.*ivy_workflow_state`; and the `ivy_(verify\|compile\|diagnostics\|coverage\|iut_test\|quality)` block above | Stamp this session's id onto the journal rows the engine just wrote: the engine writes `session_id: null` and returns the `event_id`(s); this hook rewrites exactly those rows under `journal_lock` (journal map ticket 14). Of the tools it is registered on, only `ivy_workflow_state` and `ivy_verify` return ids; the rest are no-ops. |
| `workflow-session.py` | PostToolUse | `mcp__.*ivy_workflow_state` | On `action="set"` only, stamp the setting session onto the active-workflow file, so a consumer (`prompt/style.py`) can tell this session's workflow from another session's. |
| `g1-blueprint-done.py` | PostToolUse | `mcp__.*ivy_workflow_state` | On an accepted `set` that ends the builder's blueprint phase (`workflow="build"`, `phase="2"`), append `gate_dispatched{gate: g1}` (artifact: the protocol's `build-state.yaml`) to the home the call named, unless this session's g1 is already unpaired. G1's only writer since hook-review ticket 33; the orchestrator fans it out at Phase 1.4. |
| `caller-check.py` | PreToolUse | `mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state$` | The caller check: deny a `record` call's `release`, `close`, `note` or `amend_ticket` when the ticket's claim names a session other than the payload's. An act made for the user, an unclaimed ticket, a holder not yet stamped, the holder's own act and any input it cannot read all pass. Only the user releases another session's claim. |
| `clear-held-claims.py` | PostToolUse | `mcp__.*ivy_workflow_state` | On every `action="clear"`, list the ticket claims this session still holds in any home's `.panther-ivy/tickets/` (a claim naming this session, no close), with the record-action calls that release or close each, so the model settles them before its turn ends. Reads only; never refuses the clear. Claims with no recorded holder are counted, not named. |
| `skill-invocation.py` | PostToolUse | `Skill` | Surface the invoked skill and auto-load its `references/*.md`. |
| `agent-dispatch.py` | PreToolUse (`--event PreToolUse`); SubagentStop (`--event SubagentStop`) | `Agent`; (none) | Record `progress{kind: agent_dispatch_start\|agent_dispatch_complete}` for the six specialist agents. On a critic dispatch whose `description` names a gate, open that gate's verdict tally; on the first critic of a G0, G7 or G8 fan-out, also append `gate_dispatched` (the three gates no other hook records). Generic agents write nothing. |
| `return-shape.py` | SubagentStop | (none) | Read a plugin agent's reply back against `journaling-contract.md` §6. A non-conforming reply emits `[ivy-return]` and, when a workflow is active, appends `error{pattern: "return_shape_violation"}`; the third verdict of a gate fan-out is tallied 2-of-3 into the single `gate_verdict`. Reports, never blocks. |
| `turn-end.py` | Stop | (none) | Append `turn_end` event, then `gate_dispatched{gate: g6, candidate_count, since_ts, turn_end_ts}` when this turn's fresh knowledge-capture batch is non-empty and knowledge capture is on (G6's only writer since hook-review ticket 33), then rotate the journal, then rewrite the Session summary through `render/summary/build.py` and report it as the last clause of the line; with Ivy activity and no workflow the summary is the one thing it writes. Named `session-end.py` and wrote `session_end` until 2026-09-21 (journal map ticket 13): Stop fires on every turn end, so the row never meant "the session ended". |

There are eleven scripts since `clear-held-claims.py` was added; ten since `caller-check.py`; nine since hook-review ticket 33 added `g1-blueprint-done.py`. This table listed six of the eight scripts until 2026-09-22 (hook-review ticket 21). It omitted
`workflow-session.py` and `return-shape.py`, gave `agent-dispatch.py`'s events as "SubagentStart,
SubagentStop" (the start event is PreToolUse on `Agent`) and said critics write nothing, and gave
`workflow-error.py` and `journal-stamp.py` matchers that differed from `hooks.json`.

See `.claude/rules/journaling-contract.md` for the event payload schemas.
