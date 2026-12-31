---
description: "Show what the plugin's hooks injected into the model this session — the injection ledger, with sizes and anything that was dropped"
argument-hint: '[session-id] [--agent <id | type | "main thread">]'
---

<purpose>
Render this session's **injection ledger**: every piece of `additionalContext` a
panther-ivy-plugin hook put in front of the model, how large it was, and whether
it actually arrived.

This is the only surface that answers "what did the model receive from the
hooks?". The two hook output channels never meet — `systemMessage` reaches the
user's terminal and never the model, `additionalContext` reaches the model and
never the user — so without the ledger the model's own briefing is invisible to
the person supervising it.
</purpose>

<procedure>
Run the renderer and show the user its output verbatim:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/render-injections.py"
```

The arguments, as the user typed them: `$ARGUMENTS`

With none, run the command as it stands. Otherwise add to it what they hold:

- a first word other than `--agent` is the session id: add `--session "<id>"`;
- after `--agent` stands a value of one word or more: add `--agent "<value>"`,
  in quotes, because a group's label holds spaces (`main thread`).

With both, it reads:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/render-injections.py" --session "<id>" --agent "<value>"
```

Do not summarise or re-format the table — sizes and counts are the content.
</procedure>

<interpretation>
Read the report against these facts, and say which applies rather than
restating the numbers:

- **A `DROPPED` row means the model never saw that text.** The parenthesis names
  what the *runtime* would have done with it, measured on the wire
  (hook-to-tool-contract ticket 01): `continuation-subagent` means the runtime
  would have delivered it only by re-opening the **ended subagent's** turn, so
  even without this plugin's own allowlist the parent orchestrator would have
  received nothing. `none` means the runtime rejects that event's envelope
  outright, so the hook is writing to a dead channel.
- **A large total is not automatically a problem.** The iron-law card (~1.6 KB
  per `.ivy` edit) and the skill-reference auto-load (up to 8 KB) are the two
  biggest contributors and both are doing their job. What is worth flagging is
  the same card arriving many times in one turn.
- **An empty ledger in a session that edited `.ivy` files is a finding**, not a
  clean bill: it means the hooks that should have briefed the model did not
  fire. Cross-check with a missing `[ivy-*]` line, which is the only observable
  signature of a hook that timed out.
- **The `agents:` line counts injections per agent**, over the whole ledger
  even when `--agent` narrows the table. `main thread` counts the injections
  whose hook's input named no agent, except a `Notification`'s; `no agent named
  (Notification)` counts those. A type is a subagent's, followed by how many
  agents of that type there were; `no type given (stop only)` is an agent seen
  only at its stop. `not recorded (written before rows named their agent)`
  counts the injections ledgered before rows carried their agent, which is most
  of an older session's ledger. `--agent` takes any of these labels, an agent's
  type, or its id.

To see the injected text itself rather than its size, set
`IVY_INJECTION_MIRROR=1` (or turn the `injection_mirror` plugin option on) and re-run
the work — the mirror echoes each injection into the terminal as it happens. It
is off by default because the largest injections would flood the scrollback.
</interpretation>
