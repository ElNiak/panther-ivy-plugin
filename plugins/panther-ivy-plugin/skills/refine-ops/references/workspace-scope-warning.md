# Refine-ops — responding to the post-Edit workspace-scope warning

What to do when the `workspace/scope.py` PreToolUse hook warns that a Phase 7 `Edit` / `Write` on a `.ivy` file falls outside the active workspace.

Until 2026-09-22 (hook-review ticket 21) this file was named and written as a recovery from a block, and its journal kind said "blocked". The hook has never blocked: ticket 18 ruled on 2026-09-21 that it warns permanently. The edit lands, so the menu below is a choice about what happens next, not a way to get an edit through.

## Detection

After every `Write` / `Edit` on a `.ivy` file during Phase 7 (fix application), look for the hook's warning. The user sees `[ivy-workspace-scope] WARNING: <file> is outside the active workspace`; your context carries the file's layer and workspace group, the active workspace, and the `ivy_workspace` call that would include the file. The hook compares the file's workspace **layer** with the active workspace's layers; it does not compare directory trees.

## Response

If the warning fired, the edit is already on disk:

1. Append a structured `progress` journal entry:
   ```
   ivy_workflow_state(
     action="append_journal",
     protocol="<protocol>",
     event_type="progress",
     state='{"kind": "workspace_edit_out_of_scope", "file": "<path>", "workspace_active": "<current>"}'
   )
   ```

2. Present `AskUserQuestion` with three options (per `.claude/rules/mcp-tool-reliability.md`'s escalation pattern):

   - **Switch workspace to the file's group**: run `/set-workspace <group>`, using the group the warning names, so later verification and coverage cover the file you edited. Nothing needs retrying.
   - **Clear workspace restrictions**: run `/clear-workspace`, for a fix that legitimately spans protocols.
   - **Abandon this edit**: revert the edit that landed; the fix loop continues with the change unapplied. Record an `escalation` progress row:
     ```
     progress{kind: "escalation", summary: "Edit reverted: outside the workspace scope", context: "<file> outside <workspace>"}
     ```

## Delivery

The warning reaches you through the PreToolUse envelope's `additionalContext`, which Claude Code delivers to the model. An earlier "Platform limitation" section here said the path never fires if the harness does not surface a block signal. That signal never existed: the hook warns, and the warning is the signal.
