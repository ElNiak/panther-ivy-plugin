---
description: "Failure-recovery contract for specialist agent dispatch (timeout, context exhaustion, partial output, malformed output, tool-not-found, explicit error). Also publishes the canonical <dispatch-context> schema that all specialist agents must implement."
paths:
  - "hooks/**"
  - "agents/**"
# The old comment here claimed this rule was "not auto-injected". Measured 2026-09-09: with no
# `paths:` key it auto-loaded on the first Read of ANY plugin file, all 1,878 words of it.
# The runtime half now ships as a card from hooks/scripts/record/agent-dispatch.py on
# PreToolUse:Agent -- edit the card and the "Failure recovery" section below together, or they
# drift. What stays here is the maintainer reference and the <dispatch-context> schema.
---

# Agent Dispatch — Failure Recovery

## Canonical `<dispatch-context>` schema

Every specialist agent (`ivy-refiner-agent`, `ivy-experimenter-agent`, `ivy-builder-agent`, `ivy-reviewer-agent`, `ivy-triage-agent`, `ivy-meta-agent`) must include a `<dispatch-context>` block in its body. The block is an agent capability contract: callers populate it when dispatching; the runtime uses it to verify correct dispatch. The schema specification lives here (meta-content, not duplication); the per-agent instances with specific values live in the agent files.

```xml
<!-- Canonical <dispatch-context> schema. Every specialist agent must include this block. -->
<dispatch-context>
  <!-- REQUIRED by all specialists -->
  <!-- target_files takes concrete paths when the request names them, and an unresolved scope
       when it does not: "The QUIC index-rebuild parse errors -- locate the affected files" is
       as complete a value as the path list below. Reading the example as the required shape is
       what makes a dispatch wait on an investigation the orchestrator should not be doing; see
       the semantics table under this block. `agents/ivy-triage-agent.md` already ships a
       scope-shaped value here. -->
  <field name="target_files" required="true"
         example="Focus on bgp_connection.ivy and bgp_frame.ivy"/>
  <field name="workspace" required="true"
         example="Workspace: bgp  (from ivy_workspace(action=&quot;get&quot;))"/>
  <field name="phase_context" required="true"
         example="Dispatched from refine Phase 4 — diagnosis"/>

  <!-- OPTIONAL: shared across specialists, populate when known -->
  <field name="prior_findings" required="false"
         example="G2 flagged missing invariant on quic_frame.ivy:78"/>

  <!-- OPTIONAL: ivy-refiner-agent only — required when dispatched for verification -->
  <field name="verification_target" required="false"
         example="Verify protocol-testing/bgp/bgp_stack/bgp_connection.ivy"/>
  <field name="failure_context" required="false"
         example="ivy_verify returned: invariant conn_established failed at line 45"/>

  <!-- OPTIONAL: ivy-experimenter-agent only — required when running an IUT experiment -->
  <field name="iut_target" required="false"
         example="Run protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy against picoquic"/>
  <field name="experiment_config" required="false"
         example="experiment-config/base/experiment_config_quic_picoquic.yaml"/>

  <!-- OPTIONAL: ivy-builder-agent only — required when scaffolding a new layer -->
  <field name="layer_target" required="false"
         example="Scaffold layer 8 (connection) on top of bgp_7_session.ivy"/>
  <field name="rfc_section" required="false"
         example="RFC 4271 §6.3 not covered: rfc4271:6.3:attribute_flags_error (MUST, layer error), …; statements linking to no requirement: 6, each quoted below"/>

  <!-- OPTIONAL: ivy-reviewer-agent only — coverage / quality / traceability paths -->
  <field name="review_scope" required="false"
         example="Coverage audit for RFC 4271 §6 (UPDATE message validation)"/>
  <field name="rfc_source" required="false"
         example="[rfc4271:6]"/>
  <field name="existing_manifest" required="false"
         example="protocol-testing/bgp/rfc4271_requirements.yaml"/>

  <!-- OPTIONAL: ivy-meta-agent only — plugin-source modification context -->
  <field name="plugin_paths" required="false"
         example="Edit skills/scaffold-ops/SKILL.md to add a HARD-GATE in Phase 3"/>
</dispatch-context>
```

Field semantics:

| Field | Required by | Notes |
|-------|-------------|-------|
| `target_files` | all specialists | Files or directories the agent should focus on, **or an unresolved scope the specialist can resolve for itself** — "the QUIC index-rebuild parse errors" is a complete value. Concrete paths are not required and must not be gone looking for: locating them is the specialist's first task, in its own context window with its own tools. Requiring them here is what turns a correctly routed request into an orchestrator-side investigation that never dispatches, which `skills/ivy/SKILL.md` § Dispatch decision forbids in prose but this field silently demanded. |
| `workspace` | all specialists | Active Ivy workspace name, obtained via `ivy_workspace(action="get")` |
| `phase_context` | all specialists | Dispatching workflow and phase (e.g., "refine Phase 4 — diagnosis") |
| `prior_findings` | all specialists (optional) | Findings from a preceding gate or phase that the agent should prioritize |
| `verification_target` | `ivy-refiner-agent` (conditionally required) | Ivy file path passed to `ivy_verify`; populate when dispatched for verification |
| `failure_context` | `ivy-refiner-agent` (optional) | `ivy_verify` / `ivy_compile` error output when dispatched for diagnosis |
| `iut_target` | `ivy-experimenter-agent` (conditionally required) | The implementation under test the experiment runs against; populate when running an IUT experiment |
| `experiment_config` | `ivy-experimenter-agent` (conditionally required) | Path to the experiment config YAML the run uses; populate when running an IUT experiment |
| `layer_target` | `ivy-builder-agent` (conditionally required) | Layer to scaffold or extend; cite the predecessor layer for `NO_LAYER_WITHOUT_SCAFFOLD` |
| `rfc_section` | `ivy-builder-agent` (optional) | Read from the model information of the RFC section a build names (`ivy_rfc(mode="section")`): the section's requirements not covered (id, level, layer) and its normative statements that link to no requirement; or one line saying why it was not read (`not read: no workspace set`) |
| `review_scope` | `ivy-reviewer-agent` (conditionally required) | Scoping for coverage / quality / traceability path |
| `rfc_source` | `ivy-reviewer-agent` (conditionally required) | RFC citation in `[rfcNNNN:X]` form; required for extraction mode |
| `existing_manifest` | `ivy-reviewer-agent` (optional) | Path to existing YAML requirements manifest; required for audit mode |
| `plugin_paths` | `ivy-meta-agent` (conditionally required) | Plugin-source paths the meta agent will modify (skills/, agents/, hooks/, .claude/rules/, commands/, output-styles/, plugin.json) |

The `required` attribute in each `<field>` element reflects the global default (false = optional for any caller). For conditionally-required fields, the agent's body documents when the caller must populate them.

`ivy-triage-agent` does not extend the schema beyond the universal fields — its dispatch context is the universal triple plus optional `prior_findings` from the failing tool. Its repair work is driven by the journal and the runbook in `triage-ops`, not by extra dispatch fields.

This schema enforces the rule from `feedback_agent_orchestrator_three_layer_split`: agent files own the per-agent `<dispatch-context>` instances (capability contracts); this rule owns the schema specification (fault-handling contract meta-content).

## Failure recovery

The orchestrator (`skills/ivy/SKILL.md`) dispatches specialist agents (`ivy-refiner-agent`, `ivy-experimenter-agent`, `ivy-builder-agent`, `ivy-reviewer-agent`, `ivy-triage-agent`, `ivy-meta-agent`) and generic `Explore` agents for Multi-Perspective Exploration (MPE). A specialist holds no `Agent` tool: it hands work back in `next_dispatch_hint`. The orchestrator additionally fans out the three gate critics (`g-plan-critic`, `g-fidelity-critic`, `g-knowledge-critic`) at G0 / G0b / G6. This rule codifies the failure-recovery contract so callers do not have to guess what to do on timeout, context exhaustion, malformed output, or tool-not-found.

### The named-dispatch trap (execution-debt row 9)

**Dispatch plugin specialists UNNAMED — by `subagent_type` alone.** An `Agent(name=…)` dispatch
creates a *teammate*, and a teammate inherits the agent's `tools` list but **not** its `mcpServers`.
The specialist therefore starts with every `ivy_*` MCP tool absent, and the failure presents as a
dead MCP server rather than as a malformed dispatch — so triage is pointed at infrastructure that is
working fine.

This is also why `lib/hook_utils/dispatch_registry.py` exists: a named dispatch reaches SubagentStart
with the *name* in `agent_type` and the specialist type absent from the payload entirely, so the
journaling-contract injection cannot identify it either (see §9's `Agent(name=...)` failure mode,
which is an absence, not a stub).

The operative copy of this rule is in `skills/ivy/SKILL.md` § "Dispatch decision", because that is
where dispatch happens and this file's `paths:` glob fires only on a Read.

### Canonical failure modes

1. **Timeout** — the agent did not return within the per-tier budget (see "Per-tier timeout defaults" below).
2. **Context exhaustion** — the agent hit its `maxTurns` limit without completing.
3. **Partial output** — the agent returned but the output is structurally incomplete (missing sections, truncated tables, incomplete enumerations).
4. **Malformed output** — the agent returned but the text cannot be parsed in the expected format.
5. **Tool-not-found** — one of the agent's allow-listed tools is unavailable (MCP server dead, schema not loaded, plugin infra issue).
6. **Explicit error** — the agent raised an error or emitted a failure message.

### Canonical recovery pattern

1. **Dispatch telemetry is hook-enforced, not appended by the caller.** `hooks/scripts/record/agent-dispatch.py` fires on PreToolUse (matcher `Agent`) and appends `progress{kind: "agent_dispatch_start", agent: "<name>", workflow: "<workflow>", phase: "<phase>"}` automatically, for the six specialist agents (`ivy-refiner-agent`, `ivy-experimenter-agent`, `ivy-builder-agent`, `ivy-reviewer-agent`, `ivy-triage-agent`, `ivy-meta-agent`), and only inside a workflow this session owns: a journal belongs to a workflow's home, so a dispatch with no such workflow is not journalled, and the hook's line names the agent and says so. Do not append `agent_dispatch_start` manually — the caller-side instruction this replaced fired 6 times across a ~2.5 GB session corpus (a request to a language model competes with everything else in context; a hook fires every time).

   The start event is PreToolUse, not SubagentStart, because only the tool-level event carries `tool_input.subagent_type`. An `Agent(name=..., subagent_type=...)` dispatch reaches SubagentStart with the *name* in `agent_type` and the specialist type absent from the payload entirely (`lib/hook_utils/agent_identity.py`), so such dispatches were journalled as "not a plugin specialist" until 2026-09-07. `lib/hook_utils/dispatch_registry.py` closes the gap: PreToolUse records `name -> subagent_type` under the session id, and SubagentStop (plus `journaling/contract-inject.py`) recovers the type by name. A missing registry entry degrades to the prior behaviour rather than failing the dispatch — and be precise about what that behaviour is, because it is easy to over-read: `contract-inject.py` emits an **`[ivy-journal] ERROR ... contract NOT injected`** message and injects **no contract and no stub**. It does not fall back to the critic stub. Neither does the *prefixed but unrecognised* agent name, a different branch that got the critic stub as a "fail-safe" until 2026-09-23: it now emits `[ivy-journal] ERROR: unknown panther-ivy-plugin agent <name>; contract NOT injected` and injects nothing either (hook-review ticket 27's R3, landed by ticket 42). So a specialist dispatched by name with no registry entry runs without the journaling contract, and the only sign is that ERROR line. Expect an absence, not a stub.

   Critics (`g-*-critic`) are **not** recorded by this hook. Their fan-out is already journalled as `gate_dispatched` by `posttooluse/gates/run-gate.py`, and `record/return-shape.py` (`PostToolUse:Agent`, or `SubagentStop` for a critic in the background) tallies their returns and writes the `gate_verdict` (contract §1, §6.2); until 2026-09-23 this sentence assigned that verdict to the orchestrator. Generic agents (`Explore`, `general-purpose`, `Plan`) are not recorded either.

   The hook is also registered on SubagentStop, where it writes no row: its line names the specialist that returned, and the identity diagnostics run there. A stop row could be written only while a workflow was still active at the stop, and a specialist's ops-skill usually clears the flag first (the Terminal HARD-GATE in `journaling-contract.md` §5), so its absence said nothing.

   The hook also keeps the status bar's specialist, inside a workflow or not, in the `specialist` Session section of this session's statusline file (`journaling-internals.md` §12): a specialist's dispatch names it there, after any refusal; its SubagentStart, where the hook is registered for this alone, adds the agent's id to the running list; and the SubagentStop carrying that id removes it. A line that recorded such a write is an `[ivy-dispatch]` line ending `specialist: <now> (was: <before>) recorded to <path>`.

2. **Dispatch** with a per-tier timeout. Sonnet agents get 90 s by default; Opus agents get 180 s. Per-agent Failure Modes sections may override.

3. **On failure**: append an `agent_dispatch_failure` progress entry with the classified reason. This step stays caller-written — `SubagentStop` cannot always tell *why* an agent failed (timeout vs. malformed output vs. explicit error look identical from the hook's vantage point), so the hook records only the dispatch and leaves failure classification to the dispatching caller:
   ```
   progress{kind: "agent_dispatch_failure", agent: "<name>", reason: "timeout" | "context_exhaustion" | "partial" | "malformed" | "tool_not_found" | "explicit_error"}
   ```

4. **Auto-retry once** if the failure is transient (`timeout`, `context_exhaustion`, `partial`, `malformed`). Do NOT auto-retry for `tool_not_found` or `explicit_error` — those need user input. Per-agent Failure Modes sections may narrow the transient set (e.g., `ivy-reviewer-agent` disables auto-retry on `context_exhaustion` — prefer partial output rather than re-dispatch given the Opus-tier budget). The retry itself is not journalled: `agent_dispatch_retry` was documented here as caller-written on this step, but grepping every ops-skill (2026-09-05) found zero producers — no skill actually appends it. Removed rather than kept as an aspirational, unproduced kind (per `feedback_no_backward_compat_shims`'s sibling principle: don't document what nothing writes).

   **A specialist's missing JSON object is asked for before you see the report.** Where they can, the plugin's hooks ask the agent itself, once, to send its report again with the object (`journaling-contract.md` §6). That is the same agent finishing its report, not this step's retry. So a report that reaches you without an object is one the agent did not repair, or one the hooks let through: it is `malformed`, and this step's one retry applies to it as to any other.

   **Gate critics are never retried one at a time.** A critic in a gate fan-out that errors, does not complete, returns malformed output or returns nothing has already cast its vote: `record/return-shape.py` tallies its reply as `UNREADABLE`, which counts as ABSTAIN, and the gate closes on the third return; a critic in the background that stops with no report gives no vote, and the gate stays owed. A retry of that one critic starts a new round, which drops the votes already in and waits for two more. **A resumption is not a retry**: a critic resumed with `SendMessage` is the same agent finishing the one vote it was dispatched to cast, so once its fan-out has closed, the verdict it hands back fills its own `UNREADABLE` vote and nothing else, and the gate closes again (`PostToolUse:SendMessage`, `journaling-contract.md` §6.2). The recovery for a fan-out is its gate's ABSTAIN routing — re-dispatch all three, within the gate's cycle cap — never this step (hook-review ticket 27's R4, landed by ticket 42, 2026-09-23; `skills/ivy/references/parallel-dispatch.md` § "Failure recovery").

5. **If retry also fails** (or was skipped), present `AskUserQuestion` with three options:
   - **Retry manually** — user re-dispatches after intervention (e.g., trimming scope, fixing the prompt, restarting tools).
   - **Skip this agent** — proceed with sibling-agent output if any. Append `progress{kind: "escalation", summary: "Skip agent <name> after dispatch failure", context: "<why>"}`.
   - **Abandon workflow phase** — clear the active-workflow flag with `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="abandoned", detail="agent <name> dispatch failure: <why>")` (the orchestrator's next-turn cold-start branch re-classifies user intent). Append `progress{kind: "escalation", summary: "Abandon <workflow> phase after agent dispatch failure", context: "<why>"}` so the journal preserves the causal chain — the `workflow_ended {abandoned}` the clear writes says *that* the workflow ended, the escalation says why in full.

### Per-tier timeout defaults

| Tier | Default timeout | Agents at this tier |
|------|-----------------|---------------------|
| Sonnet | 90 s | `g-fidelity-critic`, `g-knowledge-critic`, generic `Explore` for MPE |
| Opus | 180 s | `ivy-refiner-agent`, `ivy-experimenter-agent`, `ivy-builder-agent`, `ivy-reviewer-agent`, `ivy-triage-agent`, `ivy-meta-agent`, `g-plan-critic` |

Per-agent Failure Modes sections may override these defaults.

### Wall-clock vs. turn-count

Claude Code's `Agent` tool does not expose a hard wall-clock timeout. The "timeout" above is a caller patience threshold: run a long dispatch in a background agent with completion notification, or monitor your own wait time before falling through to step 5.

### Worked recovery — ivy-refiner-agent timeout at refine Phase 6

A concrete sequence of journal events showing the recovery pattern in flight, so the abstract steps above have a recognisable shape.

```text
[PreToolUse:Agent fires -> hooks/scripts/record/agent-dispatch.py appends
  progress{kind:"agent_dispatch_start", agent:"ivy-refiner-agent",
           workflow:"refine", phase:"4"}
  automatically -- the caller does not append this]

Agent.ivy-refiner-agent(<dispatch-context>…</dispatch-context>)   # 180 s budget (Opus)
[no return at 185 s — caller patience exceeded]

ivy_workflow_state(append_journal, progress,
  '{"kind":"agent_dispatch_failure","agent":"ivy-refiner-agent",
    "reason":"timeout"}')

Agent.ivy-refiner-agent(...)   # retry (not itself journalled); returns at 124 s with diagnosis.

→ continue refine Phase 6 with the diagnosis.
```

If the retry also fails, the workflow falls through to `AskUserQuestion(retry-manually | skip | abandon)`. The "abandon" branch clears the active-workflow flag and appends a `progress{kind: "escalation", summary: "Abandon refine diagnose after agent dispatch failure"}`; the orchestrator's next-turn cold-start branch re-classifies user intent.

### Relationship to other rules

- **Cluster 7** (structured `progress` events): `agent_dispatch_start` / `agent_dispatch_failure` reuse the cluster-7 `progress` payload schema (`{kind, ...}`), so they stay greppable in the journal alongside `fix_attempt` and `compile_attempt` counters.
- **Cluster 12** (`mcp-tool-reliability.md`): an analogous pattern covers MCP tool call failures. The two rules overlap at the `tool_not_found` failure mode — if an agent's failure is traceable to its MCP tool, the MCP-tool-reliability retry-via-ToolSearch step may precede the agent-dispatch retry.
