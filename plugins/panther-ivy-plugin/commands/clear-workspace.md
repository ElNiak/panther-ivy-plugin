---
description: "Clear the active Ivy workspace, so that the scope is every layer again"
arguments: []
---

<purpose>
Clear the active Ivy workspace. The scope is every layer again, and the `workspace/scope.py` PreToolUse hook stops warning
on edits to files outside the previously active protocol. (It warns and never
blocks; until 2026-09-22 this said it "stops blocking".)

To compare two `ivy_coverage` or `ivy_quality` results, give both calls the same
`protocol` or `relative_path`. The workspace alone does not settle what they
read: a Language Server that started with the same scope answers from the files
of that scope, and the session's own server from the whole workspace.
</purpose>

<journal-note>
This command writes no journal event, for the same reason as `/set-workspace`:
`ivy_workspace` manages the protocol scope, not workflow state. It does not
clear `.panther-ivy/active-workflow` either — that file belongs to
`ivy_workflow_state(action="clear", protocol="<protocol>", outcome=…)` and to the terminal-state HARD-GATE in
`.claude/rules/journaling-contract.md` §5. Clearing the workspace does not end a
workflow.
</journal-note>

<metadata mode="FAST" orchestrator="false" workspace-aware="true"/>

## Instructions

```
ivy_workspace(action="clear")
```

Confirm the clear in one line, and name what it did **not** do: any active
workflow is still active. If the user meant to end a workflow rather than widen
the scope, that is `ivy_workflow_state`, not this command.
