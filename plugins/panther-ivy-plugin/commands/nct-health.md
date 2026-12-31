---
description: "Run the full 9-step Ivy LSP + MCP diagnostic runbook (content validation + one independent review)"
arguments: []
---

<purpose>
Run the deep 9-step health-check runbook for the Ivy LSP + MCP
integration stack by dispatching the ivy-triage-agent for the full
9-step diagnostic, then a second, fresh one to review it. The runbook lives in the agent's preloaded
`triage-ops` operating procedure (`skills/triage-ops/references/`).
For quick preflight liveness checks, dispatch the agent with a
preflight intent instead.
</purpose>

<journal-note>
Per `.claude/rules/journaling-contract.md` §1, this command writes the
journal via the underlying `triage-ops` skill (the agent invokes it).
The terminal-state HARD-GATE in contract §5 binds the dispatched agent.
</journal-note>

<metadata mode="FAST" orchestrator="false" workspace-aware="false"/>

<dispatch target="ivy-triage-agent" via="agent" mode="full-health-check"
          reason="/nct-health — deep 9-step health-check runbook"/>

```
Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent",
      description="Full 9-step Ivy LSP + MCP health check",
      prompt="Run the full 9-step Ivy LSP + MCP health-check runbook (full-health-check mode). Walk through every diagnostic step, report PASS/FAIL/WARN per step, and flag any repair actions that require user confirmation. Return under 800 words; JSON output per <output_schema>.")
```

The agent runs in the background, so its return may arrive in a later turn. When its return arrives with
the hint `triage: review the health check in <evidence file>`, dispatch the review at once, with that path
and none of the first run's verdicts:

```
Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent",
      description="Review the Ivy LSP + MCP health check",
      prompt="Review the health check in <evidence file>, as § Independent review of the full-health-check runbook says. Do not run the health check again. Return under 800 words; JSON output per <output_schema>.")
```

Show the reviewer's table: its verdicts replace the first run's, so name each step whose verdict
changed, and from what to what. When its hint is a question, ask it. A first run that returns without the
review hint has nothing to review: show its reply as it is.
