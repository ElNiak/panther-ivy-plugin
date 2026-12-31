---
status: accepted
date: 2026-10-10
---

# A choice option is a preset the launcher expands into the old variables

The engine sizes its parallel work from five counts, each with its own environment variable:
`IVY_LSP_FAST_INDEX_WORKERS`, `IVY_LSP_PARSE_WORKERS`, `IVY_LSP_BULK_WORKERS`,
`IVY_LSP_COMPILE_WORKERS` and `IVY_LSP_MAX_CONCURRENT_TOOLS`. The plugin used to set them as
literals in its server blocks: 8, 8, 6 and 2 for the language server in `.lsp.json`, and 4, 4, 4,
2 and 4 for the MCP tool server in `.mcp.json`. The two rows differed by history, not by design.
Serena's engine child, which Serena starts with its own environment, got neither row and ran the
engine's defaults. And a user could change none of it: the engine reads the environment before its
`.ivy-lsp.yaml` file, and the blocks set the counts on every start, so the file could not reach
them.

We decided that the plugin has one option for this, `performance_profile`, a closed choice among
`low`, `balanced` and `high`, and that **the launcher expands the chosen member into the engine's
existing variables**. Each server block passes the option under its own name,
`CLAUDE_PLUGIN_OPTION_PERFORMANCE_PROFILE`, from `${user_config.performance_profile}`. One shell
function, `export_performance_profile` in `scripts/workspace-common.sh`, turns it into exports just
before `start-ivy-server.sh` and `start-serena.sh` start their server. A member means the same
counts for every server the plugin starts:

| Member | `IVY_LSP_FAST_INDEX_WORKERS` | `IVY_LSP_PARSE_WORKERS` | `IVY_LSP_BULK_WORKERS` | `IVY_LSP_COMPILE_WORKERS` | `IVY_LSP_MAX_CONCURRENT_TOOLS` |
|---|---|---|---|---|---|
| `low` | 2 | 2 | 2 | 1 | 2 |
| `balanced` | not exported | not exported | not exported | not exported | not exported |
| `high` | 8 | 8 | 6 | 2 | 6 |

**`balanced`, the default, exports nothing.** The engine then decides from a variable the user set,
then its file, then its own defaults: 4, half the machine's cores, 4, 2 and 4. This is the reading
ADR 0005 gives a boolean option at its default: no opinion. It is also what lets `.ivy-lsp.yaml`
set the counts at all.

**At `low` or `high` the order is: a count already in the environment, then the profile, then the
file, then the engine's default.** Each export keeps a value that is already set
(`export X="${X:-n}"`), so a developer's own variable wins for that one count and the profile fills
in the others.

**The option has no environment-variable twin.** ADR 0005's rule, that a value moving the behaviour
away from its default wins from either name, is defined for a switch and has no meaning among
three members. The per-count variables are the developer's and the tests' lever, and they are finer
than a second name for the profile would be.

Claude Code offers only the declared members, so a value outside them is expected only from a hand
run of a launcher. The launcher exports nothing for it and writes one line to its log that names
the value.

## Considered options

**Per-count number options**, five shared by every server or ten to keep a row per server.
Rejected: it moves five engine internals into the user's configuration dialog, and one number
option renders the same value into every server block, so two rows need ten options.

**A profile with per-count option overrides.** Rejected: the per-count environment variables
already are the override, without a second place to set them.

**Expanding the profile inside the engine**, as a new ivy-lsp configuration key. Rejected: the
engine's plugin-option route is built for a boolean that counts only off its default, and a choice
picked on purpose at its default would be ignored by it. Both servers and Serena already pass
through the launchers, so the engine stays unchanged.

**A lighter row for the MCP tool server inside each member**, keeping the difference the literals
had. Rejected: one row per member is what a user can hold in mind, and the old difference was not
a decision.

**An `auto` member derived from the core count.** Rejected: `balanced` already hands the choice to
the engine, whose parse default is derived from the core count.

**A launcher expansion with one preset per member.** Chosen.

## Consequences

**At the default the language server does less at once than it did.** It runs the engine's 4, half
the machine's cores, 4 and 2 where the block gave it 8, 8, 6 and 2, and the MCP tool server's parse
count is half the cores where the block gave it 4. `high` is the language server's former row, with
six concurrent tools.

**The config file loses to a non-default profile.** At `low` or `high` the launcher exports all
five counts, and the engine reads the environment before `.ivy-lsp.yaml`. A user who wants the file
to decide stays on `balanced`.

**A change applies when a server next starts.** A launcher reads the option once, at start, and a
running server keeps what it started with. The option's description promises the next session
start, which holds whatever Claude Code does to a running server when a value is stored.

**Serena's engine child follows the profile.** `start-serena.sh` exports the counts, and Serena
starts its `ivy_lsp` child with a copy of its own environment.

## Number options

Two options are numbers: `startup_wait_seconds`, how long a session start waits for its MCP
server, and `tool_timeout_scale`, how many times longer every ivy-tools call may run. They
follow the rules above where those apply, and these.

**Each number's bound moves one way.** `startup_wait_seconds` (0 to 10, default 10) can only
shorten the wait; a longer one, up to 25 s, is set with `IVY_LSP_INDEX_TIMEOUT`.
`tool_timeout_scale` (1 to 10, default 1) can only stretch the tool budgets; a shorter budget is
a `tool_timeouts` row in `.ivy-lsp.yaml` or a per-tool `IVY_LSP_TOOL_TIMEOUT_<TOOL>`. Both take
fractions. Claude Code's setters keep a stored value inside its bounds.

**A hook consumer reads the option itself; a server consumer goes through the launcher.** The
startup wait is a hook, so it reads `CLAUDE_PLUGIN_OPTION_STARTUP_WAIT_SECONDS` from its own
environment, `IVY_LSP_INDEX_TIMEOUT` decides before it when set, and 0 is a value: it switches
the wait off. The tool budgets live in each server, so each server block passes
`CLAUDE_PLUGIN_OPTION_TOOL_TIMEOUT_SCALE` from `${user_config.tool_timeout_scale}`, and
`export_tool_timeout_scale` in `scripts/workspace-common.sh` hands a value off the default to
the engine's `IVY_LSP_TOOL_TIMEOUT_SCALE` before each launcher's `exec`, as
`export_performance_profile` does for the counts. Every server gets it, the language server,
whose sidecar serves delegated calls, the MCP tool server and Serena's engine child, because
the engine warns when two processes hold different budgets.

**Neither has an environment-variable twin.** The engine's own variable is the developer's
lever and decides first, as a count does under a profile:
`export IVY_LSP_TOOL_TIMEOUT_SCALE="${IVY_LSP_TOOL_TIMEOUT_SCALE:-v}"`.

**At the default nothing is exported, and off it the file loses.** The scale is compared as a
number, so `1` and `1.0` are both the default, and at the default the variable, then
`.ivy-lsp.yaml`, then the engine's default decide. Off it the order is the variable, the option,
the file, the engine's default. A value the setters would refuse, one that is not a plain number
or lies outside 1 to 10, exports nothing, and the launcher logs one line naming it.

**Not chosen.** Raising the startup wait by option; keeping a 20 s wait; a floor of 5 s or 2 s
on it; a resumed session keeping a longer wait; an option for `ivy_verify`'s ceiling, alone or
beside the scale; no verification option at all; a scale ranging 1 to 5, or 0.1 to 10; the
option deciding before its variable; the file deciding before the option, which needs an engine
change; the name `tool_budget_scale`; a closed-choice scale, or the scale folded into the
profile's rows. `IVY_LSP_VERIFY_TIMEOUT` is no option either: only the language server's own
verify command reads it, never the `ivy_verify` tool.
