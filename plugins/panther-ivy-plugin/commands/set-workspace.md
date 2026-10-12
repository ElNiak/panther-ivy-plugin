---
description: "Scope Ivy verification, diagnostics and coverage to one protocol workspace (or report the current scope when called with no arguments)"
argument-hint: "[group | path/to/test.ivy] [roles]"
arguments:
  - name: target
    description: Workspace group name (quic, apt, apt_quic, minip, bgp, coap, scaffolds) or a specific .ivy test file path. Omit to report current state instead of changing it.
    required: false
  - name: roles
    description: Comma-separated role filter (e.g. "client,server") narrowing scope to a role pair
    required: false
---

<purpose>
Set the active Ivy workspace, which controls which protocol layers are in
scope for `ivy_verify`, `ivy_diagnostics` and `ivy_coverage`. Scope the
workspace before running coverage or diagnostics, or those tools report
against the whole model rather than the part under test.

While a workspace is active, the `workspace/scope.py` PreToolUse hook warns on
edits to files outside it. It never blocks them (hook-review ticket 18), so this
command is how you stop that warning when work on another protocol is
legitimate. (Until 2026-09-22 this said the hook "blocks" such edits.)

Called with no `target`, this reports the current scope and the available
groups rather than changing anything.
</purpose>

<journal-note>
This command writes no journal event: `ivy_workspace` manages Ivy verification
scope, while the journal and `.panther-ivy/active-workflow` belong to
`ivy_workflow_state` (a separate MCP tool). It does flip the per-session
activity flag via the `mcp/activity.py` hook, whose matcher covers every
`mcp__plugin_panther-ivy-plugin_*` call — see `.claude/rules/journaling-contract.md`
§11.2. That flag only gates Stop-hook output; it is not a journal event.
</journal-note>

<metadata mode="FAST" orchestrator="false" workspace-aware="true"/>

## Instructions

**With no `target`** — report, do not change:

```
ivy_workspace(action="list")   # -> active_group, available_groups
ivy_workspace(action="get")    # -> active_group, active_layers, active_tests, granularity, set_by
```

Present the active group, how it was set (`set_by`), and the available groups.
Do not call `action="set"` in this branch.

**With a `target`** — set the scope:

```
ivy_workspace(action="set", group="<group>")
ivy_workspace(action="set", group="<group>", roles="<roles>")   # when roles given
ivy_workspace(action="set", relative_path="<path>.ivy")         # single test instead
```

The kwarg is `group=` for a protocol-wide scope or `relative_path=` for a single
test, never `protocol=` or `target=`; passing both is an error. Report
`active_layers` and `files_in_scope` from the result so the user can see what the
scope now covers. If the call fails, surface the error rather than retrying with a
different argument name — a rejected group is a real answer about what exists.
