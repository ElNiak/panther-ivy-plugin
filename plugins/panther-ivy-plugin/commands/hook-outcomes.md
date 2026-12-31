---
description: "Show how every plugin hook run ended this session — the outcome record: which runs crashed, exited, went silent or never finished, and how long each hook takes"
argument-hint: '[session-id] [--agent <id | type | "main thread">]'
---

<purpose>
Render this session's **outcome record**: for every panther-ivy-plugin hook run, a
start row and an end row saying which hook ran, on which event, how it ended and
how long it took.

This is the only surface that can tell a hook that died from one that passed. A
crashed hook exits 0 by design (a crashed gate fails open, hook-review ticket 09),
so the runtime records it as a success; a hook killed at its timeout writes
nothing that reaches anyone, so the transcript simply lacks its line. The record
holds the difference: a `crash` end row, an `exit` with its code, a `silent` run
that emitted no envelope at all, or a start row whose end never came.
</purpose>

<procedure>
Run the renderer and show the user its output verbatim:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/render-hook-outcomes.py"
```

The arguments, as the user typed them: `$ARGUMENTS`

With none, run the command as it stands. Otherwise add to it what they hold:

- a first word other than `--agent` is the session id: add `--session "<id>"`;
- after `--agent` stands a value of one word or more: add `--agent "<value>"`,
  in quotes, because a group's label holds spaces (`main thread`).

With both, it reads:

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/render-hook-outcomes.py" --session "<id>" --agent "<value>"
```

Do not summarise or re-format the two tables — the names, codes and durations are
the content.
</procedure>

<interpretation>
Read the report against these facts, and say which applies rather than restating
the numbers:

- **A `CRASH` row is a gate or effect that did not happen.** The hook's user line
  said `[ivy-hook] ERROR`; the model was told once per session per hook and
  exception type, on the events whose envelope can carry it. The `at` value is
  the frame that raised; the fix is there, not in the guard.
- **`UNFINISHED` means killed at its timeout.** A start row with no end row,
  older than the registration's `timeout` in `hooks/hooks.json`, is the only
  evidence a timeout leaves: the runtime sends SIGTERM before any `finally` can
  run. A run still inside its budget is counted as running, not unfinished, and
  "now" is the newest row's timestamp unless `--now` is given. A run with an
  `overdue` row between its start and end was late, not lost.
- **`SILENT` is ticket 28's defect, now measurable.** The hook exited 0 and
  emitted nothing, so the user saw no `[ivy-*]` line for it. Every exit path is
  supposed to emit; a silent row names the hook that does not.
- **`EXIT code 2` on SessionStart blocks nothing on this runtime** (ticket 25):
  the runtime records `hook_non_blocking_error` and carries on. It is listed so
  the deliberate exits stay visible, not because they failed the session.
- **A `deny` is a normal outcome.** It is not in the first table; the second
  table's outcome column shows it beside the hook's other outcomes.
- **`UNREAD WRITE` is a statusline write its line could not mention**
  (Statusline Repair ticket 39). The run wrote through `lib/statusline_cache`
  after its emit, or never emitted, and never read the result; the end row's
  `unread_writes` names the sections (`rebuilt` when the write replaced an
  unreadable file). A result left unread *before* the emit is said on the
  hook's own line as `WARN: … write result unread` instead, and is not listed.
- **`warned` counts the runs that pushed a warning.** The header's `N warned`
  (shown only when it is not zero) and the second table's `warned` column count
  the runs whose end row carries a `warnings` count, one per run however many it
  pushed, under the same `--agent` filter as the other counts. A
  `WARN: … write result unread` on a hook's own line is such a warning, so that
  run is counted. Three warnings are never counted: one pushed while the end
  row is being written; the no-session warning, whose run writes no row at all;
  and, on a crash, any warning the crash guard's own line pushes. The record
  keeps how many warnings a run pushed, never which: their words are only in
  the transcript. A record written before runs counted their warnings shows
  none.
- **The second table is per `(hook, argv)`**, because `observe.py` is one script
  registered under twelve events and its `--event` argument is what tells the
  runs apart. Median and max are wall-clock milliseconds from start row to end
  row; compare the max against the registration's timeout before raising a
  budget.
- **The `agents:` line counts runs per agent**, over the whole record even when
  `--agent` narrows the tables, which are then judged as they are without it.
  `main thread` counts the runs whose input named no agent, except a
  `Notification`'s; `no agent named (Notification)` counts those, because a
  `Notification` names no agent even when a subagent drew it. A type is a
  subagent's, followed by how many agents of that type ran; `no type given
  (stop only)` is an agent seen only at its stop. `not recorded (written before
  rows named their agent)` counts the runs recorded before rows carried their
  agent, which is most of an older session's record. `--agent` takes any of
  these labels, an agent's type, or its id.

The record honours `IVY_OBSERVABILITY_ENABLED=0` (nothing is written) and writes
nothing for a session it cannot attribute, so an empty record in a session that
ran hooks means one of those two, not that no hook ran. An import-time failure
leaves no rows either: it happens before the guard exists, and the SessionStart
tree check (`[ivy-tree]`) is the surface for it. A hook that
`scripts/start-python.sh` could not start leaves none either: the
`[ivy-hook] ERROR start-python.sh` line at the start of the session, or at
the prompt where it began, is.
</interpretation>
