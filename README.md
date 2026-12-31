# panther-ivy-plugin

A Claude Code plugin for writing and verifying formal Ivy models of network protocols with the PANTHER framework. You say what you want in plain language; the plugin sends it to the agent that builds, verifies, reviews, runs or repairs, and tells you after every turn where the work stands and what comes next.

**Version:** 0.12.0 | **License:** MIT | **Author:** [ElNiak](https://github.com/ElNiak)

## Overview

This is a **Claude Code plugin** for the PANTHER-Ivy tester. It provides methodology guidance, domain knowledge, and interactive tooling for formal protocol testing using Microsoft's IVy language.

**What it does:**
- Builds and extends Ivy models of a protocol from its standard's requirements, layer by layer
- Compiles and verifies Ivy tests, and explains a counterexample state by state
- Reviews which requirements a model covers
- Runs a test against an implementation through PANTHER, and analyses the trace
- Checks each piece of work with gates, in which three critic agents vote on the result

**What it does NOT do:**
- Need Ivy or Z3 installed by hand (its servers start through `uv`, which fetches both into their own environment; the tester that runs against an implementation lives in a Docker container managed by PANTHER)
- Build Docker images or run an implementation itself (it hands the test to PANTHER, which does both)
- Replace the Ivy compiler or verifier (it wraps them via MCP)

### Three Methodologies

| Methodology | Full Name | Purpose |
|-------------|-----------|---------|
| **NCT** | Network-Centric Compositional Testing | Formal spec plays one protocol role against an Implementation Under Test (IUT) to verify RFC compliance |
| **NACT** | Network-Attack Compositional Testing | Extends NCT with the APT 6-stage lifecycle to model and test protocols from an attacker's perspective |
| **NSCT** | Network-Simulator Centric Compositional Testing | Runs the same Ivy specs inside Shadow Network Simulator, on a simulated clock and with set network conditions |

## Prerequisites

- **Claude Code 2.1.271 or later.** An older one cannot load the plugin.
- **A PANTHER checkout with its submodules** (`git submodule update --init --recursive` in a checkout made without them). The protocol models are part of PANTHER's Ivy tester, and this plugin is one of its submodules.
- **`uv`**, which starts the plugin's language server, MCP server and hooks.
- **Docker and an installed PANTHER**, only to run a test against an implementation. Writing and verifying models needs neither. (Compiling a test yourself needs a C++ compiler and, for tests that use the network, Linux.)

## Installation

From a shell, with `<PANTHER>` standing for the path of your PANTHER checkout:

```bash
uv python install 3.11
claude plugin marketplace add <PANTHER>/panther/plugins/services/testers/panther_ivy/submodules/panther-ivy-plugin
claude plugin install panther-ivy-plugin@panther-ivy-plugin
```

The first command gives the plugin's hooks their Python: they never download it themselves. The plugin is then the version your PANTHER checkout records, so the plugin, the models and the language server agree. Start Claude Code in your PANTHER checkout to use it.

## A first prompt

Start Claude Code in your PANTHER checkout and type:

```text
I want to add a keepalive timeout rule to the minip ping protocol
```

The [user guide's tutorial](plugins/panther-ivy-plugin/docs/user-guide.md#tutorial-your-first-run) takes that request through to a verified, reviewed rule, step by step.

## User guide

The [user guide](plugins/panther-ivy-plugin/docs/user-guide.md) ships with the plugin. It holds the tutorial, how-to guides starting with troubleshooting, the reference (the forms you can type, the commands, the lines the plugin prints, the gates and the plugin options) and an explanation of how the plugin decides what happens next.

## Methodology Overview

| | NCT | NACT | NSCT |
|---|-----|------|------|
| **Description** | Formal spec plays one role against an IUT to verify RFC compliance | Extends NCT with APT lifecycle to model attacks | Runs specs in Shadow NS on a simulated clock |
| **Entry Workflow** | `build` / `refine` | `build` / `refine` | `build` / `refine` |
| **Methodology Skill** | `methodology` | `methodology` | `methodology` |
| **Key Concepts** | Role inversion, before/after monitors, `_finalize`, Z3/SMT | APT 6-stage lifecycle, attack entities, protocol bindings | Shadow NS, network conditions, repeatable random draws |
| **Typical Workflow** | 10-step: RFC analysis to compiled test binary | 9-step: threat model to attack test binary | NCT specs + Shadow NS config for simulated execution |

## Related Projects

| Project | Description | Relationship |
|---------|-------------|--------------|
| [ivy-lsp](https://github.com/ElNiak/ivy-lsp) | Ivy Language Server Protocol implementation and MCP tool server | Provides both the native Ivy LSP (`.lsp.json`) and the `ivy-tools` MCP server (`.mcp.json`) used by this plugin |
| [PANTHER](https://github.com/ElNiak/PANTHER) | Protocol Analysis and Testing Harness for Extensible Research | Parent framework; the Ivy tester plugin is a PANTHER service |
| [PANTHER-Ivy](https://github.com/ElNiak/PANTHER-Ivy) | Ivy tester plugin for PANTHER (`panther_ms_ivy`) | The Docker-based tester that this Claude Code plugin provides guidance for |

## For maintainers

The developer reference is the plugin's own [README](plugins/panther-ivy-plugin/README.md): its components, its tooling, its directory structure, and how to develop the plugin in a shared checkout. The glossary is [CONTEXT.md](CONTEXT.md), and the decision records are under [docs/adr/](docs/adr/).

## License

MIT
