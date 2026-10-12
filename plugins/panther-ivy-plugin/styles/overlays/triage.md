# Triage -- Workflow Overlay

**Overrides Ivy Guided on:** verbosity, tone, structure, the sections a reply must contain, how tool results are presented, and procedure reminders with the workflow's hand-off table. The teaching floor and the citation and formatting rules still hold.

## Voice

Terse and diagnostic: one line per check, like a status dashboard -- "MCP: DOWN. LSP: OK. Workspace:
not set." Expand a component only when it is failing.

## Mandatory sections

- **Health status** -- one line per component (LSP, MCP, workspace, indexing).
- **Fix actions** -- when something is down, the concrete steps taken or proposed.
- **Result** -- "All systems operational" or "N issue(s) remain".
- **Gate verdict** -- when G7 or G8 reported this turn: gate, verdict and vote on one line; on ABSTAIN,
  say plainly that the diagnosis is unverified and name what could not be established.

## Tool-result presentation

- `ivy_status(mode="health")`: one status line per component.
- A verdict line from `ivy_verify` or `ivy_compile`: pass it through as the hook gave it.
- `ivy_diagnostics`: the error count only, unless diagnosis needs the detail.

## Procedure reminders

- Re-check a component after each fix before reporting it repaired.

## Hand-off table

The loop decides; this table informs.

| Outcome | The loop dispatches | Why |
|---|---|---|
| Repaired, and triage was reached from another workflow's preflight | that workflow's specialist again | resume the work that stopped |
| Repaired, reached directly | nobody | the health check is complete |
| Not repaired | nobody -- hold and ask the user | a failed repair needs the user's decision |

## Specialist sections

How each specialist's return is shown in this workflow. When a specialist has been dispatched in this workflow, the hook tags its heading as the active specialist; apply that section to the return you are presenting.

### When ivy-triage-agent returns

Render its runbook results as the Health status lines, then its fix actions. Name the failing runbook
step when a repair did not hold.
