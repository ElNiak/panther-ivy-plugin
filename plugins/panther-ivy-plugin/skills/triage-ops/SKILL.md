---
name: triage-ops
description: "Operating procedure preloaded into the ivy-triage-agent at spawn. Use when the ivy orchestrator dispatches the triage agent for MCP/LSP/Serena health repair. Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Triage Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-triage-agent`. Diagnoses and repairs MCP server, LSP server, and Serena indexer failures via three invocation modes: `preflight` (read-only health check, silent pass-through when healthy, escalates to interactive diagnosis on failure), `full-health-check` (the 9-step deep-validation runbook in `references/full-health-check.md`, and the review of such a run), and direct/no-args (full Phase 1–3 diagnose-and-fix cycle). The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Iron-law binding

Triage is bound by `STALENESS_RULE` (`.claude/rules/iron-laws.md`). Stale PID files and stale tool-result caches are the primary failure modes; Phase 1 quick checks treat any `ps -p` mismatch or log-file age divergence as evidence of staleness, not as a transient hiccup. Treat tool-result freshness as load-bearing: re-run `ivy_status(mode="capabilities")` rather than reusing a prior turn's result when verifying recovery.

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

**A missing tool.** In an interactive session Claude Code does not start an ended MCP server again. An
ivy-tools call, in this step or a later one, then answers `No such tool available` and that the server
has disconnected. After that answer, count MCP as down; Check 1 may show that its process has ended. Do
the same when the ivy-tools are not in your tool list and one `ToolSearch` finds none. When it says that
the server is still connecting, run the other checks of Phase 1 first and search once more; if that finds
none either, count MCP as down. Only the user can bring the tools back, with `/mcp`. Until then make no
ivy-tools call, not even a phase write or a clear, and do not search for the tool again. Then:

- **Before Phase 3:** run the other checks of Phase 1, which need no ivy-tools call, and go on to Phase 2.
- **In Phase 3, or on a dispatch that starts there:** do not go back to Phase 2. Go on as Phase 3 says,
  without its ivy-tools calls. When the dispatch says that the user ran `/mcp`, whether or not it worked,
  make one fresh call or `ToolSearch`, and search once more when it says that the server is still
  connecting. If the tools are still missing, the recovery of MCP has failed: do Step 2 for any other
  component the yes names, then go to the Reflection Gate and end on its line.
- **In the review of a health check:** go on from its evidence file, name what you could not check,
  and say that the user must run `/mcp` and reconnect `ivy-tools`.

Name the skipped writes in the reply. Its last line names the last phase finished, although nothing was
recorded.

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

A link that the repository holds, or of which git gave no answer, is not followed when it leads out of the
workspace. So when the listing is empty and `.observability` or `.observability/sessions` is a link, set
`sessions` to `${TMPDIR:-/tmp}/ivy-observability-$(id -u)/sessions`. Do that outside the Bash sandbox: inside it
`TMPDIR` is not the one of the servers and hooks. If another user holds that name, the folders are in
`${CLAUDE_CONFIG_DIR:-$HOME/.claude}/panther-ivy-plugin/observability/sessions`. A server's log there names the
folder it is in.

The launcher names each file `<mode>-<wshash>-<session id>-<pid>.pid`: `mcp-` is the plugin's MCP
server, one per session; `lsp-` is a language server Claude Code started and stops itself. The
folders of this root's other sessions are listed too, so a `DEAD` file may be a peer's leftover.
Under the Bash sandbox `ps` cannot see other processes, which is why the loop says `UNKNOWN` there
rather than reading every live server as dead (the hooks keep the same rule). Record which PIDs are
alive, dead and unknown; this check only reads.

#### Check 2: MCP server

Call `ivy_status(mode="capabilities")` (canonical name from `Skill(skill="panther-ivy-plugin:ivy-toolkit")`) with no other arguments. This is the fastest MCP round-trip. If it returns a tool list, MCP is alive. If the call answers that the server has disconnected, count MCP as down (Step 0) and do not try again. On `InputValidationError` only the schema is not loaded: § Failure recovery.

#### Check 3: LSP server

Look for recent diagnostics in `<new-diagnostics>` blocks from the current session. If none, check
this session's LSP log for activity within the last 60 seconds. The servers' logs are
`ivy-<mode>-<timestamp>-<pid>.log` in the session's log directory, which
`lib.hook_utils.resolve_log_dir` names: `$IVY_OBSERVABILITY_DIR/sessions/<session id>`, else
`<workspace root>/.observability/sessions/<session id>`, else, as in Check 1, below the temporary
folder or Claude Code's own. The session id comes from the plugin's one
resolver, and is used only when this process's own environment supplied it
(`lib.hook_utils.session.session_id_from_own_environment`): the resolver's last sources can name
another session, and another session's log says nothing about this one. The Bash shell expands
the workspace root (a child process would not see `IVY_*`):

```bash
own=$("${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" -P -c "import sys; sys.path.insert(0, sys.argv[1]); from lib.hook_utils.session import session_id_from_own_environment as own; sid, source = own(); print('id ' + sid if sid else 'refused source: ' + source)" "${CLAUDE_PLUGIN_ROOT}/hooks/scripts" 2>/dev/null)
case "$own" in
  "id "*)
    log_dir="${IVY_OBSERVABILITY_DIR:-$IVY_WORKSPACE_ROOT/.observability}/sessions/${own#id }"
    echo "log directory: $log_dir"
    lsp_log=$(ls -t "$log_dir"/ivy-lsp-*.log 2>/dev/null | head -1)
    if [ -n "$lsp_log" ]; then
      age=$(( $(date +%s) - $(stat -c %Y "$lsp_log" 2>/dev/null || stat -f %m "$lsp_log") ))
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
- `args="full-health-check"`: continue into the deep runbook (`references/full-health-check.md`). A dispatch that asks to review a health check goes from Step 0 straight to that file's § Independent review, without this phase. Its § What follows says how each of the two runs ends.
- direct/no-args: report "Stack is healthy. MCP, LSP [, and Serena] all responding." Then update phase to `"1"`, Phase 1 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="1", protocol="<protocol>")`, clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, end on `[ivy-triage] Phase 1 PASS (stack healthy).`, and yield to the orchestrator.

**If something is dead:** Update phase to `"1"`, Phase 1 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="1", protocol="<protocol>")` and proceed to Phase 2. A preflight falls through to Phase 2 too, as an ordinary triage workflow (§ Preflight Export): broken tools block the caller, so the user sees the diagnose-and-fix flow regardless of invocation mode.

---

### Phase 2 — Diagnose

Only reached when Phase 1 found at least one dead component.

Ask nothing before the diagnosis: this phase only reads. Your reply says which components are dead and which workflows and tools that blocks.

#### Identify failures

For each dead component, check logs for the crash reason:

| Component | Log File | Common Causes |
|-----------|----------|---------------|
| MCP | this session's `ivy-mcp-<timestamp>-<pid>.log` (log directory: Check 3) | Import error, uncaught exception (an `[MCP-FATAL]` line or a traceback) |
| LSP | this session's `ivy-lsp-<timestamp>-<pid>.log` (log directory: Check 3) | Indexing failure, Z3 import error, workspace path issue |
| Serena | Serena's own log path | Missing `.venv`, missing submodule |

No port explains a dead MCP server: it speaks over stdio and binds none. A port file is that of a
Language Server's sidecar, which asks the system for a free port. When no sidecar answers, the MCP
server runs the calls itself.

#### Present diagnosis and stop

Put the diagnosis in your reply, with specifics:

```
[Component] is down.
Reason: [extracted from log — last error line or traceback summary]
[If stale PID: "PID file exists but process is dead."]
```

The restart is the user's decision and you cannot ask, so this run ends here. The loop has G7 vote on the diagnosis, then asks the user.

1. Update phase to `"2"`, Phase 2 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="2", protocol="<protocol>")`. Make this call even when the server is down, unless the tool is missing (Step 0): the hook `record/phase-gates.py` records G7 as owed from the attempt, so append no g7 row yourself.
2. Clear the active-workflow flag via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, unless the tool is missing (Step 0).
3. End on `[ivy-triage] Phase 2 PASS (G7 owed).`
4. In the reply, name the component, its reason and G7 in `claim`, cite the log lines in `evidence_paths`, set `gate_status` to `"OWED"` and `next_dispatch_hint` to `ask the user: restart <component>?`. For MCP, say in `claim` that a yes means running `/mcp` and reconnecting `ivy-tools`, which only the user can do. For a missing tool, quote in `claim` what the call or the `ToolSearch` answered, and say so when it was the second search. If a call above failed, say which.

A dispatch that carries the user's yes starts at Phase 3. One that carries G7's dissent, or asks for broader log capture, starts at "Identify failures" with it.

---

### Phase 3 — Fix

<HARD-GATE>
Do NOT trigger an MCP/LSP restart without the user's explicit yes, which the
dispatch carries. The user owns the decision to mutate stack state. Never remove a
PID or port file, or kill a server, from a shell: other sessions use
those files, and their owners (Step 1) delete them only on evidence a
shell loop cannot trust. The escalation option is a fresh Claude Code
session, not a kill. Claude Code's own start of a server that has exited
(Step 2) is not such a restart: the calls and requests of Phases 1 and 2 need
no yes.
</HARD-GATE>

Only reached by a dispatch that carries the user's yes to a restart.

#### Step 1: Leave stale state to its owners

Nothing in this step deletes a file. Stale server state has owners that delete it on evidence they
can trust:

- **PID files** (`<Session folder>/<mode>-<wshash>-<session id>-<pid>.pid`):
  `cleanup/stale-pids.py` removes every definitely-dead one of its root at each SessionStart, and
  `cleanup/ivy-lsp.py` ends this session's own MCP servers at SessionEnd. Both keep a file whose
  liveness `ps` cannot establish. A shell loop cannot keep that rule: under the Bash sandbox
  `ps -p` fails for every live server, so a loop that removes "stale" files removes live servers'
  files and leaves those servers untrackable.
- **Port files** (`${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`): the sidecar that wrote one
  removes it on shutdown, and the hook `mcp/health.py` unlinks this workspace's stale one on
  evidence (the port refuses and the file is past its staleness window).

The restart in Step 2 clears what is this session's: the launcher removes its own session's earlier
PID files when `/mcp` relaunches the MCP server. A fresh session runs the SessionStart sweep for
the dead PID files of every session of this root.

#### Step 2: Trigger restart

The MCP server is a stdio child of the Claude Code process. When that child has exited, the kind of session decides what follows:

- **Interactive session:** Claude Code does not start it again. The tools are missing until the user reconnects the server (Step 0).
- **Headless session** (`claude -p`): Claude Code starts a new one for the next ivy-tools call, once. Phase 1's `ivy_status` was such a call, so a server that is still down here is one whose new start failed. Claude Code then makes no further attempt: every later ivy-tools call says that the server is not connected, or is denied by the plugin's health hook.

Reconnecting is a user action:

- For MCP: only the user can run `/mcp` and reconnect `ivy-tools`. When your dispatch says that this is done, call `ivy_status(mode="capabilities")` as the first lightweight probe. When it does not, clear the flag (not when the tool is missing, Step 0; say so if that call fails) and end the run on `[ivy-triage] Phase <n> INCOMPLETE (ivy-tools not reconnected).`, `<n>` the last phase recorded, with the hint `ask the user: has /mcp reconnected ivy-tools?`. The dispatch that brings the answer resumes here.
- For LSP: make that request yourself, `LSP(operation="documentSymbol", filePath="<an .ivy file of the workspace>", line=1, character=1)`. Claude Code starts a crashed language server again at the next LSP request, up to three times. One that stays down comes back with `/reload-plugins` or a fresh session; one that runs and does not answer, with a fresh session. `/mcp` restarts MCP servers only.

#### Step 3: Verify recovery

Re-run Phase 1 checks to confirm the stack is back up. Per `STALENESS_RULE`, do not reuse the prior `ivy_status` result — issue a fresh call.

Then update phase to `"3"`, Phase 3 being finished, via `ivy_workflow_state(action="set", workflow="triage", phase="3", protocol="<protocol>")`, whatever the checks found: the write closes the repair, and the hook `record/phase-gates.py` records G8 as owed from it, so append no g8 row yourself.

**If recovered:** do the Knowledge Gate below, then end through § On Completion, with the component, its post-fix indicators and G8 in `claim` and `gate_status` set to `"OWED"`. The loop has G8 vote before it relays the repair.

**If not:** go to the Reflection Gate below, and set `gate_status` to `"NOT_APPLICABLE"`: no review follows a repair you call failed, and the loop closes G8's row as skipped.

A dispatch that asks for this check three times, after a G8 ABSTAIN, runs only that, reports the majority in `claim`, and writes no phase: the repair is recorded already, and a second `"3"` would owe a second vote. One that carries G8's dissent starts at the Reflection Gate, and writes no phase either.

#### Reflection Gate — Recovery Failed

If recovery failed, apply the **Reflection Gate** pattern (pause and re-evaluate before escalating):

- **Current state:** "Attempted automatic recovery for [component(s)]. Recovery failed — [component] is still unresponsive."
- **Re-evaluate:** Is this a deeper infrastructure problem beyond automatic repair?
- **What follows is the user's choice:** set `next_dispatch_hint` to `ask the user: retry from a fresh session, repair <component> by hand, or go on without it?`, and put your recommendation in `claim`. A fresh Claude Code session's SessionStart sweep removes the PID files of this root's dead servers, and triage runs again there; nothing is killed or deleted from this one (Phase 3 HARD-GATE).

The reply carries a full diagnostic dump, which a repair by hand starts from:

```
Recovery failed. Full diagnostics:
- MCP log (last 20 lines): [content]
- LSP log (last 20 lines): [content]
- PID files: [list, with Check 1's ALIVE / DEAD / UNKNOWN]
- Sidecar port files: [list]
- Environment: IVY_WORKSPACE_ROOT=[value], IVY_LSP_DEV_ROOT=[value]

Suggested manual steps:
1. Read the line "Using ..." of the server's log. Check that uvx is on PATH only when it names uvx or REMOTE: with
   "Using LOCAL ivy-lsp venv" the server starts from the engine tree's own environment, and uvx plays no part
2. Run /mcp and reconnect ivy-tools; if that fails, start a fresh Claude Code session
3. Re-run the full triage diagnostic cycle (Phases 2-3)
```

The dispatch ends on `[ivy-triage] Phase 3 FAIL (<component> still down).`, emitted after its clear: Phase 3 is recorded, and the line says the repair did not take.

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
  stop [shape=box, label="Phase 2 stop\nset 2, clear, return\n(G7 is owed)"];
  confirm [shape=diamond, label="User confirms\nrestart?"];
  fix [shape=box, label="Phase 3\nfix"];
  recovered [shape=diamond, label="Recovered?"];
  escalate [shape=box, label="Diagnostic dump\n+ the question what next"];
  done [shape=doublecircle];
  start -> quick -> healthy;
  healthy -> done [label="yes (silent in preflight)"];
  healthy -> diagnose [label="no"];
  diagnose -> stop;
  stop -> confirm [label="the loop votes on G7,\nthen asks"];
  confirm -> fix [label="yes"];
  confirm -> done [label="abandon"];
  fix -> recovered;
  recovered -> done [label="yes (G8 is owed)"];
  recovered -> escalate [label="no"];
  escalate -> done;
}
```

## Invocation Modes

The orchestrator passes one of three invocation modes via `args`:

- `args="preflight"` — read-only stack-health check used by other workflows to confirm tools are responsive before dispatching. Runs Phase 1 only; on healthy, returns silently to the caller without mutating workflow state. On failure, runs on as an ordinary triage workflow (§ Preflight Export).
- `args="full-health-check"` — the 9-step validation runbook in `references/full-health-check.md` (the `/nct-health` slash-command target). Deep diagnostic, user-facing.
- *(no args)* — direct invocation: runs the full Phase 1–3 cycle interactively, with user-facing summaries.

Read `.panther-ivy/active-workflow` on every turn to determine the current phase before proceeding.

## Red Flags

| Thought | Reality |
|---|---|
| "MCP timed out once, just retry" | Timeout is a triage signal. Run Phase 1 quick check (≤ 5 s) before retrying. Stale PIDs masquerade as transient timeouts. STALENESS_RULE binds: a stale tool result is not evidence of liveness. |
| "kill -9 the process to fix it" | Never kill a server, and never remove a PID or port file, from a shell: other sessions use them (Phase 3 HARD-GATE). The restart trigger of Phase 3 comes first, a fresh Claude Code session second. Use `ps -p` for liveness; per `feedback_no_kill_process` (memory), never `kill -0`. |
| "Preflight passed, nothing to surface" | Silent pass-through is correct in preflight mode. But on failure, preflight escalates — do not suppress the diagnose-and-fix flow from the user. |
| "Restart everything to be safe" | Restart only the dead component: over-restarting churns workspace state. The escalation is a fresh Claude Code session, which the user starts. |
| "Skip user confirmation, just fix it" | Phase 3 enters only after explicit user confirmation. NEVER restart processes silently — the user owns the decision to mutate stack state. The HARD-GATE in Phase 3 enforces this. |
| "Capabilities returned a tool list, MCP is healthy" | Necessary but not sufficient. The `full-health-check` runbook enforces inline content validation: tool count, Ivy importability against the server's install record, layer-staging consistency. Liveness alone is not health. |
| "Recovery failed, escalate to a full restart of everything" | Apply the Reflection Gate (Phase 3): return its question and the diagnostic dump instead of unilateral escalation. |

## Journal Requirements

Throughout this workflow, record state changes to the workflow journal:

- **Decisions**: A choice about how the protocol is specified or verified is recorded by whoever settles it.
  When you settle it yourself, record it as a determination, which writes its own `decision` pointer row (append none yourself):
  `ivy_workflow_state(action="record", act="determine", protocol="<protocol>", state='{"decider": "model", "question": "<the question>", "answer": "<what you chose>", "summary": "<one-line gist>", "rationale": "<why>"}')`
  When the user must settle it, you cannot ask: stop at the choice and return it, with the question, its alternatives (the one you recommend first) and its subject in `claim`, and `"ask the user: <the question>"` in `next_dispatch_hint`. The loop asks it as a framed question, and the answer is recorded as the user's determination.
  A routing choice (which tool, which phase next, whether to dispatch) records nothing.
- **Progress**: After completing a meaningful sub-step (e.g., "Phase 1 found 2 dead components", "Phase 3 saw MCP answer again"), call:
  `ivy_workflow_state(action="append_journal", protocol="<protocol>", event_type="progress", state='{"detail": "<what completed>"}')`

These entries enable warm session resume and decision traceability.

---

## Preflight Export

The loop dispatches the `ivy-triage-agent` with `args="preflight"` when it wants the stack checked before another workflow; no specialist dispatches it. This body documents the contract:

- Healthy: Phase 1 only, with no write to `active-workflow`.
- Healthy: returns to the caller's turn with no user interaction.
- On failure: runs on as an ordinary triage workflow. Its phase writes make the flag triage's, so its diagnosis and its repair owe G7 and G8 like any other, and it stops with the restart question. It names the calling workflow in `claim` when it stops and in `next_dispatch_hint` once the repair is done; the loop then dispatches that workflow's specialist again.

---

## Failure recovery

For the underlying MCP tools (`ivy_status`, `ivy_diagnostics`, `ivy_coverage`), apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, route to direct triage (recursive call is forbidden — escalate to user instead). A missing tool of a disconnected server gets neither the re-load nor the retry (Step 0).

---

## On Completion

Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step completion procedure (IDENTIFY → RUN → READ → VERIFY → THEN-claim). For triage, the IDENTIFY claim is "stack health restored" and only the structural check (Step 1) is required — skip the anti-pattern checklist and coverage delta. The 5-step gate is otherwise unchanged.

Per the Terminal-state HARD-GATE in `.claude/rules/journaling-contract.md` §5: clear active-workflow via `ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")`, then emit the user-visible terminal-state line in the §8 format, naming the last phase recorded, which the state row reads: `[ivy-triage] Phase 2 PASS (G7 owed).` at the stop with a diagnosis; `[ivy-triage] Phase 3 PASS (G8 owed).` after a repair whose recovery check passed; `[ivy-triage] Phase 3 FAIL (<component> still down).` after one that did not take (§ Reflection Gate); `[ivy-triage] Phase 1 PASS (stack healthy).` on a healthy direct run; `[ivy-triage] Phase 1 PASS (health check run, review pending).` after a full health check and `[ivy-triage] Phase 1 PASS (health check reviewed).` after its review; `[ivy-triage] Phase 1 INCOMPLETE (<why>).` on a run that stopped before its diagnosis; `[ivy-triage] Phase <n> INCOMPLETE (ivy-tools not reconnected).` on a repair that waits for the user's `/mcp`. If the loop dispatched triage from another workflow's preflight, name that workflow in `next_dispatch_hint`; otherwise set it to `null`. END TURN.

---

## Terminal state

<HARD-GATE>
The terminal state of triage is one of:
- Clear active-workflow flag, emit the terminal-state line, and set `next_dispatch_hint` to `ask the user: restart <component>?` (the Phase 2 stop with a diagnosis).
- Clear active-workflow flag, emit the terminal-state line, and set `next_dispatch_hint` to `ask the user: retry from a fresh session, repair <component> by hand, or go on without it?` (the Reflection Gate, after a repair that did not take).
- Clear active-workflow flag, emit the terminal-state line, and set `next_dispatch_hint` to `ask the user: has /mcp reconnected ivy-tools?` (Phase 3 Step 2), or to `ask the user: <the question>` (§ Journal Requirements).
- Clear active-workflow flag, emit the terminal-state line, and set `next_dispatch_hint` to `triage: review the health check in <evidence file>` (the end of a full health check), or, after that review, to `ask the user: which failed check to look into first?` when a check failed.
- Clear active-workflow flag, emit the terminal-state line, and name the calling workflow in `next_dispatch_hint` (the loop dispatched triage from that workflow's preflight, and dispatches the caller's specialist again).
- Clear active-workflow flag → return silently to caller's turn (preflight-mode silent pass; no journal entry).
- Clear active-workflow flag → orchestrator re-activates next user turn (direct/no-args mode).

Do NOT dispatch any workflow directly from triage. The loop owns dispatch
and reads the hint.
Killing a process and removing a state file are no option here, whatever the
user says (Phase 3 HARD-GATE): the escalation is a fresh Claude Code session.
</HARD-GATE>

## Integration

- **Called by:** orchestrator on triage dispatch (preflight, full-health-check, or direct user-facing repair).
- **Gate discipline:** `.claude/rules/gate-verdicts.md` (RG Phase 3); knowledge capture judges the candidate learning KG records at Phase 3, and its vote is the loop's; terminal verification is `skills/ivy/references/completion-gate.md`.
- **Log files:** this session's `ivy-<mode>-<timestamp>-<pid>.log` in `$IVY_OBSERVABILITY_DIR/sessions/<session id>/`, else `<workspace root>/.observability/sessions/<session id>/` (`lib.hook_utils.resolve_log_dir`).
- **PID files:** `<mode>-<wshash>-<session id>-<pid>.pid` in the session's own Session folder, beside its logs; a launch with no session of its own writes none; deleted only by the server as it exits, `mcp/health.py`, `cleanup/stale-pids.py`, `cleanup/ivy-lsp.py` and the launcher.
- **Port files:** `${IVY_LSP_RUNTIME_DIR:-/tmp}/ivy-mcp-<wshash>.port`, one per workspace; a Language Server's sidecar's.
- **Iron law:** `STALENESS_RULE` (`.claude/rules/iron-laws.md`).
- **Failure-recovery contract:** `.claude/rules/mcp-tool-reliability.md` for MCP tool failures.

## References

- `references/full-health-check.md` — 9-step deep-validation runbook invoked when `args="full-health-check"`. Includes the independent review of a run and content-validation procedures (CLI-tool PATH parity, layer-staging consistency, cross-layer goToDefinition).
