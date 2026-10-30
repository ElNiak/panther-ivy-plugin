---
name: triage-ops
description: "Operating procedure preloaded into the ivy-triage-agent at spawn. Use when the ivy orchestrator dispatches the triage agent for MCP/LSP/Serena health repair. Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Triage Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-triage-agent`. Diagnoses and repairs MCP server, LSP server, and Serena indexer failures via three invocation modes: `preflight` (read-only health check, silent pass-through when healthy, escalates to interactive diagnosis on failure), `full-health-check` (the 9-step deep-validation runbook in `references/full-health-check.md`), and direct/no-args (full Phase 1–3 diagnose-and-fix cycle). The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Iron-law binding

Triage is bound by `STALENESS_RULE` (`.claude/rules/iron-laws.md`). Stale PID files, stale port files, and stale tool-result caches are the primary failure modes; Phase 1 quick checks treat any `ps -p` mismatch, log-file age divergence, or unreachable port as evidence of staleness, not as a transient hiccup. Treat tool-result freshness as load-bearing: re-run `ivy_status(mode="capabilities")` rather than reusing a prior turn's result when verifying recovery.

The other iron laws (`NO_FIX_WITHOUT_VERIFY`, `NO_LAYER_WITHOUT_SCAFFOLD`, `NO_QUALITY_WITHOUT_COVERAGE`) bind the refine, build, and review workflows respectively; they do not apply to triage's stack-repair domain.

## Phases

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="<protocol>")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="triage", phase="0", protocol="<protocol>")
```

If a workflow is already active, **leave it alone** — the orchestrator set it before dispatching and
a second opening write would move its phase back to `"0"`. A phase value is the number of the last
phase finished, written as a string; `"0"` means none is finished yet.

**This is an ESTABLISHING write, and it is not the same call as the phase updates below.** Every
other `action="set"` in this skill moves an *existing* workflow to a new phase. Until 2026-09-11 the
establishing write existed only in the orchestrator (`skills/ivy/SKILL.md`), so a specialist
dispatched **directly** — which the corpus shows happening — ran with no active-workflow file at
all. **G2, G3 and G4 then skipped silently**, because each requires that file and its only
production writer is this tool; they emit a filterable `[ivy-noop]` and exit 0, so a run with three
gates missing looked exactly like a clean one. This step is what makes those gates reachable without
adding any new enforcement surface.

### Phase 1 — Quick Check

Target: under 5 seconds. Run all checks before producing any output.

#### Check 1: Stale PID files

```bash
# This root's Session folders: $IVY_OBSERVABILITY_DIR/sessions, else <workspace root>/.observability/sessions
sessions="${IVY_OBSERVABILITY_DIR:-${IVY_WORKSPACE_ROOT:-<workspace root>}/.observability}/sessions"
if ps -p $$ > /dev/null 2>&1; then can_see=1; else can_see=0; fi
for f in "$sessions"/*/*.pid; do
  [ -f "$f" ] || continue
  pid=$(cat "$f" 2>/dev/null)
  if [ "$can_see" = 0 ]; then
    echo "UNKNOWN: $f (pid=$pid; ps cannot see processes here)"
  elif ps -p "$pid" > /dev/null 2>&1; then
    echo "ALIVE: $f (pid=$pid)"
  else
    echo "DEAD: $f (pid=$pid)"
  fi
done
```

The listing covers this workspace root's Session folders only. A server another root's session
launched is not on it; run the check from that root to list those.

The launcher names each file `<mode>-<wshash>-<session id>-<pid>.pid`: `mcp-` is the plugin's MCP
server, one per session; `lsp-` is a language server Claude Code started and stops itself. The
directory is shared by every session on the machine, so a `DEAD` file may be a peer's leftover.
Under the Bash sandbox `ps` cannot see other processes, which is why the loop says `UNKNOWN` there
rather than reading every live server as dead (the hooks keep the same rule). Record which PIDs are
alive, dead and unknown; this check only reads.

#### Check 2: MCP server

Call `ivy_status(mode="capabilities")` (canonical name from `Skill(skill="panther-ivy-plugin:ivy-toolkit")`) with no other arguments. This is the fastest MCP round-trip. If it returns a tool list, MCP is alive.

#### Check 3: LSP server

Look for recent diagnostics in `<new-diagnostics>` blocks from the current session. If none, check
this session's LSP log for activity within the last 60 seconds. The servers' logs are
`ivy-<mode>-<timestamp>-<pid>.log` in the session's log directory, which
`lib.hook_utils.resolve_log_dir` names: `$IVY_OBSERVABILITY_DIR/sessions/<session id>`, else
`<workspace root>/.observability/sessions/<session id>`. The session id comes from the plugin's one
resolver, and is used only when this process's own environment supplied it
(`lib.hook_utils.session.session_id_from_own_environment`): the resolver's last sources can name
another session, and another session's log says nothing about this one. The Bash shell expands
the workspace root (a child `python3` would not see `IVY_*`):

```bash
own=$(python3 -c "import sys; sys.path.insert(0, sys.argv[1]); from lib.hook_utils.session import session_id_from_own_environment as own; sid, source = own(); print('id ' + sid if sid else 'refused source: ' + source)" "${CLAUDE_PLUGIN_ROOT}/hooks/scripts" 2>/dev/null)
case "$own" in
  "id "*)
    log_dir="${IVY_OBSERVABILITY_DIR:-$IVY_WORKSPACE_ROOT/.observability}/sessions/${own#id }"
    echo "log directory: $log_dir"
    lsp_log=$(ls -t "$log_dir"/ivy-lsp-*.log 2>/dev/null | head -1)
    if [ -n "$lsp_log" ]; then
      age=$(( $(date +%s) - $(stat -f %m "$lsp_log") ))
      echo "LSP log age: ${age}s ($lsp_log)"
      tail -5 "$lsp_log"
    else
      echo "no Language Server log in $log_dir"
    fi
    ;;
  *)
    echo "could not name this session's log directory (${own:-the resolver did not load})"
    ;;
esac
```

Two of its answers are not a dead server. When it could not name this session's log directory,
read no log at all: the id the resolver had was not this session's own. When the directory holds
no Language Server log, that does not show that none is running: a server started before a
`/clear` keeps logging under the earlier session's folder. In both cases rest this check on the
diagnostics and on Check 2, and report which of the two the block printed.

An LSP log can carry a borrowed id even in this directory: Claude Code passes no session id to a
language server, so its launcher takes the workspace's last-written one, and the log's head says
`(source: session file)` when it did.

#### Check 4: Serena server (conditional)

Serena runs only when the `enable_serena` plugin option or `PANTHER_IVY_ENABLE_SERENA` is on
(`1`/`true`/`yes`/`on`, either one wins; ADR 0005). A plugin option reaches hooks and servers,
never a Bash command, so this check cannot read the option — check the process and judge it:

```bash
pgrep -f "serena" > /dev/null 2>&1 && echo "SERENA: ALIVE" || echo "SERENA: NOT RUNNING"
```

`NOT RUNNING` is a failure only when the user has Serena turned on; otherwise it is the default.

#### Evaluate Results

**If everything is healthy:**

- `args="preflight"`: return silently to the caller's turn. Do not produce user-facing output. Do not write the active-workflow file (preflight is read-only). The caller's skill body resumes immediately.
- `args="full-health-check"`: continue into the deep runbook (`references/full-health-check.md`).
- direct/no-args: report "Stack is healthy. MCP, LSP [, and Serena] all responding." Then clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")` and yield to the orchestrator.

**If something is dead:** Update phase to `"1"`, Phase 1 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="1", protocol="<protocol>")` and proceed to Phase 2. Preflight callers fall through to Phase 2 too — broken tools block the caller, so the user sees the diagnose-and-fix flow regardless of invocation mode.

---

### Phase 2 — Diagnose

Only reached when Phase 1 found at least one dead component.

#### Situation Briefing — Unhealthy Stack

Apply the **Situation Briefing** pattern (a structured pre-action context dump):

- **What happened:** "Phase 1 quick check found [N] dead component(s): [list with component names]."
- **What it means:** Explain the impact — which workflows are blocked, which tools won't work.
- **Options** (present via `AskUserQuestion`, per `feedback_askuserquestion_always` from memory):
  - "Diagnose and attempt automatic repair"
  - "Show me the logs first — I want to understand before fixing"
  - "Skip diagnostics — I know what's wrong and will fix manually"

If the user picks option 2, show the relevant log excerpts (from the log files listed below) before proceeding. If option 3, clear the active-workflow flag and return.

#### Identify failures

For each dead component, check logs for the crash reason:

| Component | Log File | Common Causes |
|-----------|----------|---------------|
| MCP | this session's `ivy-mcp-<timestamp>-<pid>.log` (log directory: Check 3) | Port conflict, import error, uncaught exception |
| LSP | this session's `ivy-lsp-<timestamp>-<pid>.log` (log directory: Check 3) | Indexing failure, Z3 import error, workspace path issue |
| Serena | Serena's own log path | Missing `.venv`, missing submodule |

```bash
# Check for port conflicts (read-only). One port file per workspace,
# ivy-mcp-<wshash>.port, written by the engine's sidecar.
for f in "${IVY_LSP_RUNTIME_DIR:-/tmp}"/ivy-mcp-*.port; do
  [ -f "$f" ] || continue
  port=$(cat "$f" 2>/dev/null)
  lsof -i :"$port" 2>/dev/null | head -5
done
```

#### Present diagnosis

Report to the user with specifics:

```
[Component] is down.
Reason: [extracted from log — last error line or traceback summary]
[If port conflict: "Port N is in use by another process."]
[If stale PID: "PID file exists but process is dead."]

Want me to restart it?
```

Wait for user confirmation before proceeding to Phase 3. Update phase to `"2"`, Phase 2 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="2", protocol="<protocol>")`.

#### G7 Diagnosis-Fidelity Gate (post-Phase-2, pre-Phase-3)

Before the user is asked "Want me to restart it?", dispatch `g-fidelity-critic` ×3 in parallel to vet the diagnosis. Use the verbatim G7 prompts at `skills/ivy/references/critic_prompts/g7_triage_diag.md`, and pass that path as `gate_rubric` with the diagnosed component as `artifact` in each critic's `<dispatch-context>`. Apply the standard 2-of-3 asymmetric vote per `skills/ivy/references/parallel-dispatch.md`.

**This dispatch is skill-authorized, not your own initiative.** The panther-ivy-plugin gate contract
owes it at this point in the workflow; spawning the three critics is the instructed action, not an
optional elaboration on it, and a general preference for avoiding unnecessary subagents does not
govern a gate the contract already owes. G7 and G8 dispatch here rather than at the orchestrator
boundary because this skill's host, `ivy-triage-agent`, does hold `Agent`.

If you genuinely cannot fan out, recording the skip is acceptable **only when labelled as a skip**:
record `tier: inline`, `vote: inline-1-of-1`, and an `abstain_reason` naming why no fan-out ran.
**That row is not a review** — it records that the gate was *skipped, and why*. An unlabelled inline
review is indistinguishable in the journal from three critics agreeing, and so claims evidence nobody
gathered.

- **VERDICT_SOUND** → continue to "Present diagnosis" + user confirmation flow above.
- **VERDICT_UNSOUND** → halt; do NOT present the diagnosis to the user; loop back to "Identify failures" with the critic's `CITATION_FAIL` evidence as the new starting hypothesis.
- **VERDICT_ABSTAIN** → the diagnosis is unverified, not refuted, and ABSTAIN is never a soft pass. Re-diagnose with broader log capture and re-dispatch. Cap at 2 consecutive ABSTAIN cycles; then escalate to the user, stating plainly that the diagnosis could not be verified and naming what the critics could not establish. Do not present it as a confirmed diagnosis — the next question the user is asked is whether to approve a repair based on it.

After aggregation, append a `gate_verdict` journal entry: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="gate_verdict", state='{"gate":"g7","verdict":"sound|unsound|abstain","vote":"2-of-3"}')`.

User override: if the user has prior context indicating the gate is wrong (e.g., observed the failure firsthand in this same session), they can override via `AskUserQuestion(retry-with-new-evidence | proceed-anyway | abandon)`. Default is to follow the gate verdict.

---

### Phase 3 — Fix

<HARD-GATE>
Do NOT trigger an MCP/LSP restart without explicit user confirmation from
Phase 2. The user owns the decision to mutate stack state. Never remove a
PID or port file, or kill a server, from a shell: those files are shared
with every session on the machine, and their owners (Step 1) delete them
only on evidence a shell loop cannot trust. The escalation option is a
fresh Claude Code session, not a kill.
</HARD-GATE>

Only reached after user confirms they want a restart.

#### Step 1: Leave stale state to its owners

Nothing in this step deletes a file. Stale server state has owners that delete it on evidence they
can trust:

- **PID files** (`<Session folder>/<mode>-<wshash>-<session id>-<pid>.pid`):
  `cleanup/stale-pids.py` removes every definitely-dead one of its root at each SessionStart, and
  `cleanup/ivy-lsp.py` ends this session's own MCP servers at SessionEnd. Both keep a file whose
  liveness `ps` cannot establish. A shell loop cannot keep that rule: under the Bash sandbox
  `ps -p` fails for every live server, so a loop that removes "stale" files removes live servers'
  files and leaves those servers untrackable.
- **Port files** (`${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`): the engine's. Its sidecar
  removes its own on shutdown, and a stale one is unlinked on evidence (the port refuses and the
  file is past its staleness window).

The restart in Step 2 clears what is this session's: the launcher removes its own session's earlier
PID files when `/mcp` relaunches the MCP server. A fresh session runs the SessionStart sweep for
every session's dead files.

#### Step 2: Trigger restart

The MCP server is a stdio child of the Claude Code process. Once that child has exited, Claude Code marks the server as failed to connect and does **not** respawn it on the next tool call; `ToolSearch` reports the tools as unavailable and stays that way (observed 2026-09-04: killed PID, waited 8 s, two `ToolSearch` attempts, no respawn). Reconnecting is a user action:

- For MCP: ask the user to run `/mcp` in their terminal and reconnect `ivy-tools`. Only after they confirm, call `ivy_status(mode="capabilities")` as the first lightweight probe. The agent cannot issue `/mcp` itself.
- For LSP: the next LSP-dependent operation triggers restart

#### Step 3: Verify recovery

Re-run Phase 1 checks to confirm the stack is back up. Per `STALENESS_RULE`, do not reuse the prior `ivy_status` result — issue a fresh call.

**If recovered:** continue to G8 below before reporting success.

#### G8 Repair-Verify Gate (post-fix, pre-return)

After Step 3 reports recovery successful, dispatch `g-fidelity-critic` ×3 in parallel to vet the post-fix indicators. Use the verbatim G8 prompts at `skills/ivy/references/critic_prompts/g8_triage_verify.md`, and pass that path as `gate_rubric` with the repaired component as `artifact` in each critic's `<dispatch-context>`. Apply the standard 2-of-3 asymmetric vote per `skills/ivy/references/parallel-dispatch.md`.

**This dispatch is skill-authorized, not your own initiative.** The panther-ivy-plugin gate contract
owes it at this point in the workflow; spawning the three critics is the instructed action, not an
optional elaboration on it, and a general preference for avoiding unnecessary subagents does not
govern a gate the contract already owes. G7 and G8 dispatch here rather than at the orchestrator
boundary because this skill's host, `ivy-triage-agent`, does hold `Agent`.

If you genuinely cannot fan out, recording the skip is acceptable **only when labelled as a skip**:
record `tier: inline`, `vote: inline-1-of-1`, and an `abstain_reason` naming why no fan-out ran.
**That row is not a review** — it records that the gate was *skipped, and why*. An unlabelled inline
review is indistinguishable in the journal from three critics agreeing, and so claims evidence nobody
gathered.

- **VERDICT_SOUND** → report success, proceed to Knowledge Gate, return remediation summary to orchestrator.
- **VERDICT_UNSOUND** → the repair did not take effect; route to "Reflection Gate — Recovery Failed" below with the critic's `CITATION_FAIL` evidence as the new diagnosis hypothesis.
- **VERDICT_ABSTAIN** → ABSTAIN is insufficient evidence, never a soft pass and never a WARN. Its stated cause here is an intermittent or environmental flake, which is the one condition where more evidence is cheaply available: **re-run the verification 3× and take the majority result.** Only if it is still ABSTAIN, return with a caveat in the digest naming the unverifiable post-fix indicator and let the user decide. (This tail used to stop at the caveat, contradicting `.claude/rules/gate-verdicts.md`'s G8 row; the re-run is the surviving procedure.)

After aggregation, append a `gate_verdict` journal entry: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="gate_verdict", state='{"gate":"g8","verdict":"sound|unsound|abstain","vote":"2-of-3"}')`.

#### Reflection Gate — Recovery Failed

If recovery failed, apply the **Reflection Gate** pattern (pause and re-evaluate before escalating):

- **Current state:** "Attempted automatic recovery for [component(s)]. Recovery failed — [component] is still unresponsive."
- **Re-evaluate:** Is this a deeper infrastructure problem beyond automatic repair?
- **Alternative options** (present via `AskUserQuestion`):
  - "Retry from a fresh Claude Code session (its SessionStart sweep collects every dead server's state)"
  - "Escalate — show full diagnostic dump and manual recovery steps"
  - "Abandon triage — work without the broken component"

If the user picks "Retry", ask them to start a fresh session and re-run triage there; nothing is killed or deleted from this one (Phase 3 HARD-GATE). If "Escalate", proceed to the diagnostic dump below. If "Abandon", clear the active-workflow flag and return.

**If still broken:** Escalate with a full diagnostic dump:

```
Recovery failed. Full diagnostics:
- MCP log (last 20 lines): [content]
- LSP log (last 20 lines): [content]
- PID files: [list, with Check 1's ALIVE / DEAD / UNKNOWN]
- Port files: [list]
- Environment: IVY_WORKSPACE_ROOT=[value], IVY_LSP_DEV_ROOT=[value]

Suggested manual steps:
1. Check if uvx is on PATH
2. Run /mcp and reconnect ivy-tools; if that fails, start a fresh Claude Code session
3. Re-run the full triage diagnostic cycle (Phases 2-3)
```

#### Knowledge Gate: Post-Fix

**KNOWLEDGE GATE (KG)**: Record what this phase taught as a candidate learning, without pausing: `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"kind": "candidate_learning", "summary": "<the lesson>", "context": "<why it is worth keeping>"}')`. Focus areas: debugging patterns from infrastructure troubleshooting and the diagnosis-to-fix sequence for future triage sessions. Skip the append when the phase taught nothing new. Knowledge capture judges candidates later and its vote is the loop's, so nothing here waits for it.

---

## Process Flow

```dot
digraph triage_ops {
  start [shape=doublecircle];
  quick [shape=box, label="Phase 1\nquick check (<=5s)"];
  healthy [shape=diamond, label="Stack healthy?"];
  diagnose [shape=box, label="Phase 2\ndiagnose"];
  confirm [shape=diamond, label="User confirms\nrestart?"];
  fix [shape=box, label="Phase 3\nfix"];
  recovered [shape=diamond, label="Recovered?"];
  escalate [shape=box, label="Diagnostic dump\n+ manual steps"];
  done [shape=doublecircle];
  start -> quick -> healthy;
  healthy -> done [label="yes (silent in preflight)"];
  healthy -> diagnose [label="no"];
  diagnose -> confirm;
  confirm -> fix [label="yes"];
  confirm -> done [label="abandon"];
  fix -> recovered;
  recovered -> done [label="yes"];
  recovered -> escalate [label="no"];
  escalate -> done;
}
```

## Invocation Modes

The orchestrator passes one of three invocation modes via `args`:

- `args="preflight"` — read-only stack-health check used by other workflows to confirm tools are responsive before dispatching. Runs Phase 1 only; on healthy, returns silently to the caller without mutating workflow state. On failure, escalates to Phase 2–3 inline.
- `args="full-health-check"` — the 9-step validation runbook in `references/full-health-check.md` (the `/nct-health` slash-command target). Deep diagnostic, user-facing.
- *(no args)* — direct invocation: runs the full Phase 1–3 cycle interactively, with user-facing summaries.

Read `.panther-ivy/active-workflow` on every turn to determine the current phase before proceeding.

## Red Flags

| Thought | Reality |
|---|---|
| "MCP timed out once, just retry" | Timeout is a triage signal. Run Phase 1 quick check (≤ 5 s) before retrying. Stale PIDs masquerade as transient timeouts. STALENESS_RULE binds: a stale tool result is not evidence of liveness. |
| "kill -9 the process to fix it" | Use `ps -p` for liveness; `pkill -9` is a last-resort Phase 3 escalation. Stale PID file removal first, restart trigger second. Per `feedback_no_kill_process` (memory): never use `kill -0` for process checks. |
| "Preflight passed, nothing to surface" | Silent pass-through is correct in preflight mode. But on failure, preflight escalates — do not suppress the diagnose-and-fix flow from the user. |
| "Restart everything to be safe" | Restart only the dead component. Aggressive cleanup is the Phase 3 escalation option, not the default — over-restarting churns workspace state. |
| "Skip user confirmation, just fix it" | Phase 3 enters only after explicit user confirmation. NEVER restart processes silently — the user owns the decision to mutate stack state. The HARD-GATE in Phase 3 enforces this. |
| "Capabilities returned a tool list, MCP is healthy" | Necessary but not sufficient. The `full-health-check` runbook enforces inline content validation: tool count, Ivy importability against the server's install record, layer-staging consistency. Liveness alone is not health. |
| "Recovery failed, escalate to a full restart of everything" | Apply the Reflection Gate (Phase 3). Present three options to the user (aggressive cleanup, manual diagnostic dump, abandon) instead of unilateral escalation. |

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.
- **Progress**: After completing a meaningful sub-step (e.g., "Phase 1 found 2 dead components", "Phase 3 cleaned 3 stale PID files"), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These entries enable warm session resume and decision traceability.

---

## Preflight Export

Other workflows (build, refine, review) silently call triage Phase 1 before their first MCP tool invocation by dispatching the `ivy-triage-agent` with `args="preflight"`. The orchestrator manages dispatch; this body documents the contract:

- Phase 1 only. No write to `active-workflow`.
- On healthy: returns to the caller's turn with no user interaction.
- On failure: proceeds to Phase 2–3 (user interaction required; broken tools block the calling workflow). Because preflight did not write `active-workflow`, the caller's flag remains intact while triage handles repair; upon completion triage returns to whoever dispatched it: a specialist that dispatched it continues at its own phase, and when the loop dispatched it triage names the caller in `next_dispatch_hint`.

---

## Failure recovery (sub-agent dispatches)

The deep `full-health-check` runbook dispatches `ivy-refiner-agent` for per-phase reviews (see `references/full-health-check.md` Phase 1/2/3 Review sections). Apply the canonical failure-recovery contract from `.claude/rules/agent-dispatch.md` for every dispatch:

- Agent-dispatch telemetry is written by `hooks/scripts/record/agent-dispatch.py` on SubagentStart/Stop. Do not append it manually.
- Use the per-tier timeout (Sonnet: 90 s).
- On `timeout`/`context_exhaustion`/`partial`/`malformed`: classify, append `agent_dispatch_failure`, auto-retry once. On second failure or `tool_not_found`/`explicit_error`: present `AskUserQuestion(retry-manually | skip | abandon)`. The "abandon" branch clears the active-workflow flag and appends `progress{kind: "escalation", summary: "Abandon triage phase after agent dispatch failure", context: "ivy-refiner-agent: <why>"}`, per `.claude/rules/agent-dispatch.md`, and proposes no next workflow.

For the underlying MCP tools (`ivy_status`, `ivy_diagnostics`, `ivy_coverage`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to direct triage (recursive call is forbidden — escalate to user instead).

---

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step completion procedure (IDENTIFY → RUN → READ → VERIFY → THEN-claim). For triage, the IDENTIFY claim is "stack health restored" and only the structural check (Step 1) is required — skip the anti-pattern checklist and coverage delta. The 5-step gate is otherwise unchanged.

Per the Terminal-state HARD-GATE in `.claude/rules/journaling-contract.md` §5: clear active-workflow via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, then emit the user-visible terminal-state line in the §8 format `[ivy-triage] {repair_outcome}.` — for example `[ivy-triage] Repair complete.` If the loop dispatched triage from another workflow's preflight, name that workflow in `next_dispatch_hint`; otherwise set it to `null`. END TURN.

---

## Terminal state

<HARD-GATE>
The terminal state of triage is one of:
- Clear active-workflow flag, emit the terminal-state line, and name the calling workflow in `next_dispatch_hint` (the loop dispatched triage from that workflow's preflight, and dispatches the caller's specialist again).
- Clear active-workflow flag → return silently to caller's turn (preflight-mode silent pass; no journal entry).
- Clear active-workflow flag → orchestrator re-activates next user turn (direct/no-args mode, or full-health-check completion).

Do NOT dispatch any workflow directly from triage. The loop owns dispatch
and reads the hint.
Aggressive cleanup actions (kill processes, remove all state files) are
escalation options gated by user confirmation in Phase 3, not default
behavior.
</HARD-GATE>

## Integration

- **Called by:** orchestrator on triage dispatch (preflight, full-health-check, or direct user-facing repair).
- **MCP tools:** `ivy_status`, `ivy_diagnostics`, `ivy_coverage`, `ivy_workflow_state` — canonical names from `Skill(skill="panther-ivy-plugin:ivy-toolkit")`.
- **Gate discipline:** `.claude/rules/gate-verdicts.md` (SB Phase 2, RG Phase 3); knowledge capture judges the candidate learning KG records at Phase 3, and its vote is the loop's; terminal verification is `skills/ivy/references/completion-gate.md`.
- **Log files:** this session's `ivy-<mode>-<timestamp>-<pid>.log` in `$IVY_OBSERVABILITY_DIR/sessions/<session id>/`, else `<workspace root>/.observability/sessions/<session id>/` (`lib.hook_utils.resolve_log_dir`).
- **PID files:** `<mode>-<wshash>-<session id>-<pid>.pid` in the session's own Session folder, beside its logs; a launch with no session of its own writes none; deleted only by `cleanup/stale-pids.py`, `cleanup/ivy-lsp.py` and the launcher's own sweep.
- **Port files:** `${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`, one per workspace; the engine's.
- **Iron law:** `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Failure-recovery contract:** `.claude/rules/agent-dispatch.md` for sub-agent dispatches; `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.

## References

- `references/full-health-check.md` — 9-step deep-validation runbook invoked when `args="full-health-check"`. Includes per-phase `ivy-refiner-agent` reviewer dispatches and content-validation procedures (CLI-tool PATH parity, layer-staging consistency, cross-layer goToDefinition).
