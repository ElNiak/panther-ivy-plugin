# panther-ivy-plugin

NCT/NACT/NSCT methodology guidance for Ivy protocol testing via native Ivy LSP and ivy-tools MCP server. Provides agents, skills, and commands for formal protocol specification, attack modeling, and simulation-based testing using the 14-layer template architecture.

**Version:** 0.11.0 | **License:** MIT | **Author:** [ElNiak](https://github.com/ElNiak)

## Overview

This is a **Claude Code plugin** for the PANTHER-Ivy tester. It provides methodology guidance, domain knowledge, and interactive tooling for formal protocol testing using Microsoft's IVy language.

**What it does:**
- Guides users through three testing methodologies (NCT, NACT, NSCT) with interactive agents
- Provides domain knowledge via skills (Ivy language, 14-layer template, RFC mapping, tool catalogs)
- Offers slash commands for common operations (verify, compile, inspect, health, observability)
- Enforces MCP tool usage over direct CLI invocations via a PreToolUse hook

**What it does NOT do:**
- Install Ivy, Z3, or the Ivy toolchain (these live in Docker containers managed by PANTHER)
- Build Docker images or run experiments (use the PANTHER CLI for that)
- Replace the Ivy compiler or verifier (it wraps them via MCP)

### Three Methodologies

| Methodology | Full Name | Purpose |
|-------------|-----------|---------|
| **NCT** | Network-Centric Compositional Testing | Formal spec plays one protocol role against an Implementation Under Test (IUT) to verify RFC compliance |
| **NACT** | Network-Attack Compositional Testing | Extends NCT with the APT 6-stage lifecycle to model and test protocols from an attacker's perspective |
| **NSCT** | Network-Simulator Centric Compositional Testing | Runs the same Ivy specs inside Shadow Network Simulator for deterministic, large-scale, topology-controlled testing |

## Prerequisites

- **PANTHER framework** with the Ivy tester plugin installed (`panther/plugins/services/testers/panther_ivy/`)
- **Ivy toolchain** available (either locally or via Docker-based execution through PANTHER)
- **Native Ivy LSP** (configured automatically via `.lsp.json`) -- go-to-definition, find-references, hover, document symbols for `.ivy` files (diagnostics via MCP `ivy_diagnostics`)
- **ivy-tools MCP server** (configured automatically via `.mcp.json`):
  - [ivy-tools](https://github.com/ElNiak/ivy-lsp) -- Ivy verification, compilation, analysis, linting, and traceability tools

## Installation

Claude Code auto-discovers plugins via the `.claude-plugin/` directory. No `pip install` is needed for the plugin itself. Developing the plugin's hooks does need one package — `pip install pyflakes` — because the SessionStart tree check hard-requires it and reports the hooks tree BROKEN when it is absent rather than checking less.

1. Ensure the panther-ivy-plugin is present as a submodule (or cloned) at `panther/plugins/services/testers/panther_ivy/submodules/panther-ivy-plugin/`
2. The `.mcp.json` file configures the `ivy-tools` MCP server and the `.lsp.json` file configures the native Ivy LSP
3. Claude Code will automatically load the plugin's agents, skills, commands, and hooks

**Developing the plugin in a shared checkout (maintainers only).** Start sessions with
`plugins/panther-ivy-plugin/scripts/launch/ivy-claude [claude args]`, run by path, instead of
`claude --plugin-dir <live plugin dir>`. It exports the committed `HEAD` into
`<PANTHER root>/.plugin-snapshots/<sha>/` and runs the session from there, so a peer's half-finished
edit never reaches it. A session that lands hook changes uses `IVY_PLUGIN_LIVE=1 …/ivy-claude`. The
`[ivy-workspace]` card's `Plugin:` line says which one a session runs. It needs no shell
configuration, and an installed plugin never uses it. Never run `git clean -fdx` at the PANTHER
worktree root, because running sessions execute those snapshots. See
[ADR 0004](docs/adr/0004-sessions-run-a-pinned-session-snapshot.md).

**Engine code reaches a server only once it is committed (maintainers only).** With a local engine
tree, each server the plugin starts exports that tree's current commit to
`<PANTHER root>/.engine-snapshots/<sha>/` and runs the export for its whole life, so a peer's
uncommitted engine edit never reaches it. Commit an engine change, then restart the server (`/mcp`
for the MCP server, a fresh session for the Language Server). A session that lands engine code and
must run its own uncommitted edits starts with `IVY_ENGINE_LIVE=1`. Each server's log names the
commit it runs. The same rule about `git clean -fdx` holds: running servers execute those
snapshots. See [ADR 0008](docs/adr/0008-each-server-runs-an-engine-snapshot.md).

## Components

Counts below are computed by `plugins/panther-ivy-plugin/scripts/inventory_counts.py` and verified by `tests/test_readme_counts.py`. Update both the script's output and this table together when components change.

| Component | Count | Description | Details |
|-----------|-------|-------------|---------|
| Agents | 10 (7 specialist + 3 critic) | Specialists (`ivy-builder`, `ivy-experimenter`, `ivy-meta`, `ivy-refiner`, `ivy-reviewer`, `ivy-triage`) handle workflow execution, and `ivy-readback-auditor` renders blind read-backs of tagged assertions; critics (`g-plan`, `g-fidelity`, `g-knowledge`) run adversarial-vote gates | [agents/](plugins/panther-ivy-plugin/agents/) |
| Commands | 6 (shortcuts) | `/nct-health` (9-step diagnostic runbook), `/nct-iut-test` (IUT experiment via PANTHER), `/set-workspace` and `/clear-workspace` (verification scope), `/injections` (what the hooks put in front of the model), `/hook-outcomes` (how every hook run ended, and how long each takes) | [commands/](plugins/panther-ivy-plugin/commands/) |
| Skills | 15 (1 orchestrator + 6 ops + 8 knowledge) | Orchestrator (`ivy`) routes intent; ops skills (`scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`, `triage-ops`, `meta-self-mod-ops`) own workflow procedures; knowledge skills (`methodology`, `specification-patterns`, `propagation-patterns`, `ivy-syntax`, `ivy-toolkit`, `verification-failures`, `apt-attack-patterns`, `reference-drift`) provide domain references | [skills/](plugins/panther-ivy-plugin/skills/) |
| Hooks | 65 commands / 44 matchers across 12 events | PreToolUse, PostToolUse, PostToolUseFailure, SessionStart/End, Stop, SubagentStart/Stop, PreCompact, UserPromptSubmit, Notification, PermissionRequest | [hooks/](plugins/panther-ivy-plugin/hooks/) |
| Rules | 13 | Auto-loaded `.claude/rules/` files (iron-laws, agent-dispatch, journaling-contract, journaling-writers, journaling-internals, gate-verdicts, plan-mode, output-style, mcp-tool-reliability, postuse-hook-ordering, gap-markers, skill-conventions, orchestrator-entry) | [.claude/rules/](plugins/panther-ivy-plugin/.claude/rules/) |

## Tooling Architecture

The plugin relies on one MCP server plus native LSP support:

| Component | Role | Capabilities | Source |
|-----------|------|--------------|--------|
| **Native Ivy LSP** | Language intelligence for `.ivy` files | Diagnostics, go-to-definition, find-references, hover | [ivy-lsp](https://github.com/ElNiak/ivy-lsp) (configured via `.lsp.json`) |
| **ivy-tools MCP** | Verification, analysis, and visualization | `ivy_verify`, `ivy_compile`, `ivy_model_info`, `ivy_diagnostics`, `ivy_coverage`, `ivy_rfc`, `ivy_visualize`, `ivy_quality`, `ivy_patterns` | [ivy-lsp](https://github.com/ElNiak/ivy-lsp) (configured via `.mcp.json`) |
| **Claude's native tools** | Code navigation and editing | `Read`, `Edit`, `Write`, `Grep`, `Glob`, `Bash` | Built into Claude Code |

A **PreToolUse hook** (`hooks/scripts/pretooluse/block-direct-ivy.py`) intercepts Bash tool calls and warns about direct invocations of `ivy_check`, `ivyc`, `ivy_show`, and `ivy_to_cpp`, suggesting the corresponding MCP tool. This encourages all Ivy operations to go through the MCP server for consistent behavior and structured output.

A **PostToolUse hook** (`hooks/scripts/posttooluse/lint/ivy.py`) runs fast structural checks on `.ivy` files a subagent writes or edits, reporting missing `#lang` headers or unbalanced braces to that subagent, which receives no Language Server diagnostics for its own edits. The main session gets the Language Server's diagnostics instead.

A **SessionStart hook** (`hooks/scripts/workspace/detect.py`) detects the Ivy workspace root and injects context for Claude, including the path to protocol models and MCP server scope.

## Quick Start

Most work goes through the orchestrator rather than a command: ask Claude in plain language and it routes to the owning specialist. Earlier versions of this README advertised `nct-check`, `nct-compile`, `nct-model-info`, `nct-observability` and `nct-learn` as slash commands; none of them were ever defined, and the four that exist are listed under Components above.

**Explore an existing model:**
Ask Claude to describe a model's structure -- the orchestrator routes it to `ivy-reviewer-agent`, which reads the model through the `ivy_model_info` MCP tool.

**Verify a specification file:**
Ask Claude to verify the file -- the orchestrator routes it to `ivy-refiner-agent`, which owns the compile / `ivy_verify` / diagnose cycle.

**Build a new protocol model:**
Ask Claude "I need to write an Ivy specification for the CoAP protocol" to activate the `build` workflow, which scaffolds layers, generates templates, and guides you through the 14-layer architecture.

For interactive guidance, ask Claude directly -- workflow routing activates automatically:
- "Walk me through the QUIC protocol specification structure" (handled inline by the orchestrator; there is no separate `navigate` workflow)
- "I need to write an Ivy specification for the CoAP protocol" (activates `build`)
- "Which MUST requirements from RFC 9000 are we missing?" (activates `review`)

## Methodology Overview

| | NCT | NACT | NSCT |
|---|-----|------|------|
| **Description** | Formal spec plays one role against an IUT to verify RFC compliance | Extends NCT with APT lifecycle to model attacks | Runs specs in Shadow NS for deterministic, large-scale testing |
| **Entry Workflow** | `build` / `refine` | `build` / `refine` | `build` / `refine` |
| **Methodology Skill** | `methodology` | `methodology` | `methodology` |
| **Key Concepts** | Role inversion, before/after monitors, `_finalize`, Z3/SMT | APT 6-stage lifecycle, attack entities, protocol bindings | Shadow NS, topology control, deterministic replay, scale testing |
| **Typical Workflow** | 10-step: RFC analysis to compiled test binary | 9-step: threat model to attack test binary | NCT specs + Shadow NS config for simulated execution |

## Related Projects

| Project | Description | Relationship |
|---------|-------------|--------------|
| [ivy-lsp](https://github.com/ElNiak/ivy-lsp) | Ivy Language Server Protocol implementation and MCP tool server | Provides both the native Ivy LSP (`.lsp.json`) and the `ivy-tools` MCP server (`.mcp.json`) used by this plugin |
| [PANTHER](https://github.com/ElNiak/PANTHER) | Protocol Analysis and Testing Harness for Extensible Research | Parent framework; the Ivy tester plugin is a PANTHER service |
| PANTHER-Ivy | Ivy tester plugin for PANTHER (`panther_ms_ivy`) | The Docker-based tester that this Claude Code plugin provides guidance for |

## Directory Structure

```
panther-ivy-plugin/
├── .claude-plugin/
│   └── marketplace.json     # Marketplace metadata
├── plugins/
│   ├── ivy-lsp/
│   │   └── .lsp.json        # Native Ivy LSP configuration
│   └── panther-ivy-plugin/
│       ├── .claude-plugin/
│       │   └── plugin.json  # Plugin manifest (name, version, description)
│       ├── .mcp.json        # ivy-tools MCP server configuration
│       ├── .lsp.json        # LSP configuration (co-located)
│       ├── routing-rules.json # Smart routing rules for UserPromptSubmit hook
│       ├── settings.json    # Plugin settings
│       ├── agents/          # 10 agents: 7 specialist (ivy-*) + 3 critic (g-*)
│       │   ├── README.md
│       │   ├── ivy-builder-agent.md, ivy-experimenter-agent.md, ivy-meta-agent.md
│       │   ├── ivy-refiner-agent.md, ivy-reviewer-agent.md, ivy-triage-agent.md
│       │   ├── ivy-readback-auditor.md   # blind read-back; not a gate critic
│       │   └── g-plan-critic.md, g-fidelity-critic.md, g-knowledge-critic.md
│       ├── commands/        # 6 shortcut commands
│       │   ├── README.md
│       │   ├── nct-health.md        # /nct-health   -- 9-step diagnostic runbook
│       │   └── nct-iut-test.md      # /nct-iut-test -- IUT experiment via PANTHER
│       ├── hooks/
│       │   ├── hooks.json   # 65 commands / 44 matchers across 12 events
│       │   └── scripts/     # Hook implementations (Python; 40 entry points + shared libs)
│       ├── skills/          # 15 skills: 1 orchestrator + 6 ops + 8 knowledge
│       │   ├── README.md
│       │   ├── ivy/                     # ORCHESTRATOR — session entry, warm resume, intent routing, gate-critic dispatch
│       │   ├── scaffold-ops/            # OPS — protocol model construction (NCT/NACT/NSCT scaffolding)
│       │   ├── refine-ops/              # OPS — Ivy spec verification (compile -> verify -> diagnose -> fix loop)
│       │   ├── experiment-ops/          # OPS — IUT execution + 9-step trace analysis
│       │   ├── review-ops/              # OPS — RFC coverage audit, quality scoring, traceability
│       │   ├── triage-ops/              # OPS — MCP/LSP/Serena health repair (9-step runbook)
│       │   ├── meta-self-mod-ops/       # OPS — plugin source modifications (skills, agents, hooks, rules)
│       │   ├── methodology/             # KNOWLEDGE — NCT / NACT / NSCT methodology reference
│       │   ├── specification-patterns/  # KNOWLEDGE — 14-layer template + scaffolding patterns
│       │   ├── propagation-patterns/    # KNOWLEDGE — type-change impact analysis + Ivy-to-C++ encoding
│       │   ├── ivy-syntax/              # KNOWLEDGE — Ivy 1.7 syntax + module system + RFC annotation
│       │   ├── ivy-toolkit/             # KNOWLEDGE — 18-tool MCP catalog + Serena semantic tools
│       │   ├── verification-failures/   # KNOWLEDGE — verifier-pattern catalog + counterexample interpretation
│       │   ├── apt-attack-patterns/     # KNOWLEDGE — NACT 6-stage attack lifecycle + around-block monitors
│       │   └── reference-drift/         # KNOWLEDGE — cross-reference audit (Skill/Agent calls, _KNOWN_* sets)
│       ├── scripts/         # Server startup + inventory + migration scripts
│       └── tests/           # Plugin test suite
└── README.md                # This file
```

## License

MIT
