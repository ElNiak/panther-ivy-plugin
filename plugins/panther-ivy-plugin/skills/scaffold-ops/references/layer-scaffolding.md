# Scaffold Workflow — Layer Scaffolding Reference

Detailed per-layer writing procedure for Phase 3 of the build workflow.

---

## Phase 3 — Write

### Step 1: Load writing guidance

Load `Skill(skill="panther-ivy-plugin:ivy-syntax")`.

### Step 2: Generate specs incrementally

Write spec files ONE layer at a time, in dependency order (Types first, then Frame, Packet, etc.).

After writing EACH layer:

1. **Attempt-counter gate** (before each compile attempt):
   - Compute the attempt key as the file's stem, the name its work ticket's path ends in without `.ivy` (e.g., `bgp_open`, not the file path).
   - Read the journal: `ivy_workflow_state(action="get_journal", protocol="<protocol>", last_n=200)`.
   - Walk backward to the most recent `progress{kind: "override_attempt_cap", key: <same layer>}` (index `override_idx`, or `-1` if absent).
   - Count `progress{kind: "compile_attempt", key: <same layer>}` entries after `override_idx`.
   - If `count >= 5`, ESCALATE via `AskUserQuestion`:
     - **Continue anyway** — append `progress{kind: "override_attempt_cap", key: "<layer>"}`; the cap re-engages after 5 more attempts. (A `progress` row: its whole point is the `key` field the attempt-counter gate reads back.)
     - **Abandon this layer** — close the file's work ticket `abandoned`, `ivy_workflow_state(action="record", act="close", protocol="<protocol>", state='{"ticket_id": "<ticket id>", "word": "abandoned", "detail": "<N> compile attempts"}')`, append `progress{kind: "escalation", summary: "Abandon <layer> after N attempts"}`, move to the next layer in dependency order.
     - **Switch workflow** — clear the active-workflow flag, end on the terminal-state line, and name `refine` in `next_dispatch_hint` with "compile loop capped on <layer>" (or `build` if a structural rethink is needed).
   - Otherwise, append `progress{kind: "compile_attempt", key: "<layer>", protocol: "<protocol>"}` and proceed to step 2.
2. Run `ivy_compile(relative_path="protocol-testing/<protocol>/<protocol>_stack/<file>.ivy", protocol="<protocol>")` for a compile check on the new file. The `protocol` is what keeps the compile's output whole, for the ticket's close to cite.
3. **On compile error:**
   - Dispatch the `ivy-refiner-agent` agent with the full error output.
   - If the error involves counterexample interpretation, load `Skill(skill="panther-ivy-plugin:verification-failures")`.
   - Fix inline. Loop back to step 1 (re-evaluate the attempt cap, then recompile).
4. **On compile success:**
   - Close the file's work ticket done, citing the compile. A compile run with `protocol` names its kept output on the reply header's `**Preserved**` line, ``**Preserved**: `<path>` (digest <digest>, <size> bytes, <sub_kind>, protocol <protocol>)``; cite it by its path in the home, `.panther-ivy/preserved/<sub_kind>/<digest>`:
     ```
     ivy_workflow_state(action="record", act="close", protocol="<protocol>", state='{"ticket_id": "<ticket id>", "word": "done", "cites": [".panther-ivy/preserved/<sub_kind>/<digest>"]}')
     ```
     When the line reads ``**Preserved**: not preserved: …``, it says why nothing was kept: close done with no `cites`, and put that reason in `"detail"`.

### Inform-and-continue checkpoint between layers

After each layer compiles successfully, give a brief status update: "[N/M] layers complete. Moving to [next layer]." Continue unless the user stops you.

### Reflection Gate — Every 3 Layers

After every 3rd completed layer, apply the **Reflection Gate** pattern (pause and re-evaluate before escalating):

- **Current state:** "[N/M] layers complete. Layers built so far: [list]. Remaining: [list]."
- **Re-evaluate:** Is the approach working? Did compile errors in the last 3 layers suggest a pattern problem? Has the user's understanding changed?
- **Alternative workflows:**
  - `refine`: "Run verification on what we have so far before continuing"
  - Stay in `build`: "Continue writing the next 3 layers"
  - `review`: "Check coverage of the layers built so far"

### Step 3: Handle type propagation

If the user mentions a type change that affects other layers, load `Skill(skill="panther-ivy-plugin:propagation-patterns")` for impact analysis before making changes.

### Step 4: Update state

After all layers are written and compile, update phase to `"3"` via `ivy_workflow_state(action="set", workflow="build", phase="3", protocol="<protocol>")`.

### Knowledge Gate: Post-Write

**KNOWLEDGE GATE (KG)**: Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: Ivy patterns discovered while writing layers, and any non-obvious constructs, anti-patterns or verification feedback. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

---

## Post-Edit Workspace-Scope Warning Response

After every `Write` / `Edit` on a `.ivy` file during Phase 3 (layer writes), check whether it drew the `workspace/scope.py` PreToolUse hook's `[ivy-workspace-scope] WARNING: <file> is outside the active workspace`. The hook warns and never blocks, so the layer **was** written to disk; its `additionalContext` names the file's layer and workspace group and the `ivy_workspace` call that would include it. If the warning fired:

1. Append `progress{kind: "workspace_edit_out_of_scope", file: "<path>", workspace_active: "<current>"}` to the journal.
2. Present `AskUserQuestion` with three options (per `.claude/rules/mcp-tool-reliability.md`):
   - **Switch workspace to the file's group**: run `/set-workspace <group>`, using the group the warning names. Nothing needs retrying. If the workspace shift reflects a scope change, note it on the build effort: `ivy_workflow_state(action="record", act="amend_effort", protocol="<protocol>", state='{"effort_id": "<effort id>", "note": "<the scope change>"}')`.
   - **Clear workspace restrictions**: run `/clear-workspace`. Appropriate for multi-protocol builds where the layer spans protocols.
   - **Abandon this layer**: revert the write that landed, close the file's work ticket `abandoned` as Step 2's cap menu shows, append `progress{kind: "escalation", summary: "Abandon <layer>: <why>"}`, and move to the next layer in dependency order.

Until 2026-09-22 (hook-review ticket 21) this section was titled as a recovery from a block, said the layer "was not written to disk", told you to retry the Edit, and carried a platform note about block signals the harness might not propagate. The hook has never blocked (ticket 18 ruled on 2026-09-21 that it warns permanently), and PreToolUse `additionalContext` does reach the model.
