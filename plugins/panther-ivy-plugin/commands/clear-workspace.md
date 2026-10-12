---
description: "Remove the active Ivy workspace restriction, returning verification, diagnostics and coverage to full scope"
arguments: []
---

<purpose>
Clear the active Ivy workspace. Verification, diagnostics and coverage return
to the full model, and the `workspace/scope.py` PreToolUse hook stops warning
on edits to files outside the previously active protocol. (It warns and never
blocks; until 2026-09-22 this said it "stops blocking".)

Clearing widens scope rather than narrowing it, so `ivy_coverage` and
`ivy_quality` results taken afterwards are not comparable with results taken
under a workspace — re-scope with `/set-workspace` before comparing.
</purpose>

<journal-note>
This command writes no journal event, for the same reason as `/set-workspace`:
`ivy_workspace` manages verification scope, not workflow state. It does not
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
verification scope, that is `ivy_workflow_state`, not this command.
