# Commands

## Overview

This directory contains the plugin's six slash commands: **`/nct-health`**, **`/nct-iut-test`**,
**`/set-workspace`**, **`/clear-workspace`**, **`/injections`** and **`/hook-outcomes`**. The four
that touch Ivy do so through the `ivy-tools` MCP surface or a dispatched specialist agent — none
invokes an Ivy CLI tool directly via Bash, which the iron laws forbid.

**`/injections` and `/hook-outcomes` are the exceptions, and deliberately so**: each reads one of
the plugin's own session records, the injection ledger and the outcome record. Their subject is the
*plugin*, not a protocol — what the hooks put in front of the model this session, and how each hook
run ended — so each runs a local script and makes no MCP call. The iron-law prohibition they must
still honour is the Bash one, which forbids Ivy CLI tools (`ivyc`, `ivy_check`, …), not scripts
under `scripts/`.

For guided multi-step work, invoke the orchestrator (`Skill(skill="panther-ivy-plugin:ivy")`) and let
it route to the owning workflow skill: `scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`,
`triage-ops`, or `meta-self-mod-ops`. Those six are `user-invocable: false` by design — they preload
into their specialist agent through the `skills:` frontmatter chain rather than being invoked
directly.

`/set-workspace` and `/clear-workspace` wrap `ivy_workspace`, which controls which protocol layers are
in scope for `ivy_verify`, `ivy_diagnostics` and `ivy_coverage`. Note the kwarg is `group=` for a
protocol-wide scope or `relative_path=` for a single test, never `protocol=` or `target=`. While a
workspace is active, edits outside it draw a warning from the `workspace/scope.py`
PreToolUse hook, which never blocks (this said "are blocked" until 2026-09-22). These two are distinct from `ivy_workflow_state`, which owns
`.panther-ivy/active-workflow` and the journal — clearing the workspace does not end a workflow.

## Command Reference

| Command | Description | Required Args | Optional Args |
|---------|-------------|---------------|---------------|
| `/nct-health` | Dispatch `ivy-triage-agent` to run the full 9-step LSP + MCP diagnostic runbook (content validation plus phase reviews) | (none) | (none) |
| `/nct-iut-test` | Run a compiled Ivy test against a real Implementation Under Test via PANTHER's experiment pipeline (`ivy_iut_test`) | `protocol` — e.g. `bgp`, `quic`; `test_name` — Ivy test file name without the `.ivy` extension; `iut_name` — registered IUT plugin name, e.g. `frr_bgp` | `version` — protocol version (defaults to the protocol's own default); `timeout` — total seconds (default 120) |
| `/set-workspace` | Scope verification, diagnostics and coverage to one protocol workspace. With no arguments it reports the current scope and available groups instead of changing anything | (none) | `target` — group name (`quic`, `apt`, `apt_quic`, `minip`, `bgp`, `coap`, `scaffolds`) or a `.ivy` file path; `roles` — comma-separated filter, e.g. `client,server` |
| `/clear-workspace` | Remove the workspace restriction, returning those tools to full scope | (none) | (none) |
| `/injections` | Render this session's injection ledger — what the hooks put in front of the model, how large each injection was, and anything the model never received | (none) | `session-id` — defaults to the current session |
| `/hook-outcomes` | Render this session's outcome record — which hook runs crashed, exited, went silent or never finished, and how long each hook takes | (none) | `session-id` — defaults to the current session |

## Mode Classification

Five are **FAST** — they execute immediately with no workflow activation:
`/nct-iut-test`, `/set-workspace`, `/clear-workspace`, `/injections`, `/hook-outcomes`. `/nct-health` is **SLOW**: a 9-step, 3-phase
diagnostic sequence with agent reviews.

| Command | Underlying surface |
|---------|--------------------|
| `/nct-health` | `ivy-triage-agent` + the `triage-ops` runbook (multi-tool) |
| `/nct-iut-test` | `ivy_iut_test` |
| `/set-workspace` | `ivy_workspace` (`list` / `get` / `set`) |
| `/clear-workspace` | `ivy_workspace` (`clear`) |
| `/injections` | `scripts/render-injections.py` over `.observability/sessions/<sid>/injections.jsonl` (no MCP call) |
| `/hook-outcomes` | `scripts/render-hook-outcomes.py` over `.observability/sessions/<sid>/hook-outcomes.jsonl`, with the registration timeouts read from `hooks/hooks.json` (no MCP call) |

## Journalling

`/set-workspace` and `/clear-workspace` write no journal event at all: `ivy_workspace` manages
verification scope, while the journal belongs to `ivy_workflow_state`. They do flip the per-session
activity flag through the `mcp/activity.py` hook (contract §11.2), which only gates Stop-hook output
and is not a journal event.

`/nct-health` and `/nct-iut-test` write the journal indirectly, through the ops-skill on their
execution path (`triage-ops` and `experiment-ops` respectively) rather than by writing it themselves — see
`.claude/rules/journaling-contract.md` §1. `/nct-iut-test` additionally triggers the
`posttooluse/gates/run-gate.py --id g5` PostToolUse hook, which appends `gate_dispatched` for G5
trace analysis (contract §3). The terminal-state HARD-GATE in contract §5 binds the dispatched agent,
not the command.
