---
status: accepted
date: 2026-10-03
---

# A plugin option and its environment variable: a non-default value from either wins

The plugin declares boolean options in `plugin.json` `userConfig` — `enable_serena`,
`force_reinstall`, `observability_enabled`, `injection_mirror`, `enable_knowledge_capture`,
`enable_ticket_claim`, `enable_rfc_offline`, `enable_prewarm_model`, `enable_prewarm_graph` — and
each one also has an older environment variable that developers and tests set
(`PANTHER_IVY_ENABLE_SERENA`, `IVY_LSP_FORCE_REINSTALL`, `IVY_OBSERVABILITY_ENABLED`,
`IVY_INJECTION_MIRROR`, `IVY_DISPATCH_G6`, `PANTHER_IVY_TICKET_CLAIM`, `IVY_LSP_RFC_OFFLINE`,
`IVY_LSP_PREWARM_MODEL`, `IVY_LSP_PREWARM_GRAPH`). Until this
decision the options reached almost nothing. The plugin's own `settings.json` mapped all eight onto
those variables through `${user_config.*}`, and Claude Code honours only `agent` and
`subagentStatusLine` in a plugin `settings.json`, so the block was inert. No consumer read
`CLAUDE_PLUGIN_OPTION_<KEY>`, the name Claude Code exports an option under to hook processes.
Most consumers also misread the spellings: they tested `== "1"` or `== "0"`, so a `false` the user
stored kept Serena running (measured 2026-09-23) and a `false` for observability was read as on.

We decided, in the Statusline Repair map's ticket 16 (user rulings, 2026-09-30), that every consumer
reads **both names**, and that **a value that moves the behaviour away from its default wins, from
either**. A default-off option is on if either name says on; a default-on option is off if either
says off. Both names parse through **one spelling set**: on `1`, `true`, `yes`, `on`; off `0`,
`false`, `no`, `off`; matched after stripping outer whitespace and lower-casing. Empty or any other
text is no opinion, and the key's default decides. The set has three implementations, because
ADR 0002 allows the hooks no import of the engine: `hooks/scripts/lib/plugin_option.py`
(`plugin_flag`), the `plugin_flag` shell function in `scripts/workspace-common.sh` (the launcher and
`start-serena.sh`), and the engine's `_Key` `bool` kind (ivy-lsp `8763117`). The test
`tests/test_plugin_options.py` holds the three equal.

The servers get the option by placeholder as well as by export. `.mcp.json` and `.lsp.json` set
`CLAUDE_PLUGIN_OPTION_<KEY>` from `${user_config.<key>}`, the route `log_level` was already
measured to ride. The engine applies one refinement of its own, ruled at ticket 24's plan time:
**a plugin option counts only off its default.** The engine has a third source, the
`.ivy-lsp.yaml` file. Once the placeholder always renders the option, an option sitting at its
default would otherwise hide the file. At its default the option is no opinion there, so the old
variable, then the file, then the default decide. For the hooks and the launcher, which have no
third source, the two readings coincide.

The two string options, `log_level` and `observability_log_level`, keep their placeholders into
the old names. An either-wins rule means nothing for a string.
A string option that is a closed choice, `performance_profile`, is expanded by the launcher
instead ([ADR 0009](0009-a-choice-option-is-a-preset-the-launcher-expands-into-the-old-variables.md)).
The two number options, `startup_wait_seconds` and `tool_timeout_scale`, have no twin either;
ADR 0009's section "Number options" gives their rules ([ADR 0009](0009-a-choice-option-is-a-preset-the-launcher-expands-into-the-old-variables.md#number-options)).

## Considered options

**A placeholder into the old name** (`"IVY_OBSERVABILITY_ENABLED": "${user_config.observability_enabled}"`
in the servers' `env`). Rejected: the rendered option would silently override a developer's own
variable on the servers, and the user would see a setting they had changed do nothing. That is the
shape behind `enable_serena`'s measured failure, where `.mcp.json` wrote the option into
`PANTHER_IVY_ENABLE_SERENA` and the gate honoured only `"0"`.

**The option's own name with no placeholder backup.** Every consumer would read only what Claude
Code exports. Rejected: the hook export is documented but was never measured, and without a
placeholder the server half would rest on the same unmeasured bet. The placeholder route was
already measured.

**One name, either wins, with the placeholder as the servers' backup.** Chosen. Every consumer reads
both names, so the old variable stays a working override for developers and tests, and no source
can silently undo the other's deliberate choice.

## Consequences

**The rule is asymmetric, and that is the point.** No source can veto a value off the default. A
developer cannot turn a default-off option back off with the old variable while the stored option
says on, and cannot turn observability back on with the old variable while the option says off.
To undo a choice you change the source that made it. One consequence is outside this map: the
optimisation harness's `PANTHER_IVY_ENABLE_SERENA: "0"` (`evals/optimize/schema.py:527`) cannot keep
Serena out of a probe once the user's stored option is `true`. It already could not, because
`.mcp.json` substituted the option over the variable. The GEPA map owns that harness.

**`force_reinstall` acts only on the local-source `uvx` branch.** Its description says so. A tree
with its own `.venv` runs `.venv/bin/ivy_lsp` directly, and the remote git URL is never refetched
on every start (ticket 16 ruling 5), so on a machine where `IVY_LSP_DEV_ROOT` has a `.venv`, the
option does nothing even when on.

**The statusline's two options are gone** (`statusline_mode`, `statusline_debug`). The renderer runs
as the user's own `statusLine` command, which no option reaches, so its environment variables are
its only configuration. The plugin's `settings.json` is deleted with them.

**What was measured.** The servers' placeholder route was measured before this decision. The
export a hook sees was measured at ticket 15's landing, on 2026-10-03 with Claude Code
2.1.288 (read from the probe stream's `init` event) and `--plugin-dir`. The wire probe case `plugin-option-reaches-hook` sets
`injection_mirror` through `--settings` `pluginConfigs` and nothing else. It failed on the
pre-landing tree, where the mirror stayed off, and passed on the landed tree, where the mirror
echo appeared in the hook's stdout. A one-off dump from a hook process recorded what arrives:

- every stored option of the plugin, as `CLAUDE_PLUGIN_OPTION_<KEY>` with the key upper-cased;
- booleans as the lower-case strings `true` and `false`, both in the spelling set;
- `--settings` options merged over the user's stored ones, not replacing them;
- **only stored values** — an option the user never set is absent, not its declared default,
  so absence means the default;
- keys the manifest no longer declares, too, if the user still has them stored.

This measures the export string, not the string a `${user_config.<key>}` placeholder renders for
a boolean. The spelling set makes the placeholder string harmless either way.
