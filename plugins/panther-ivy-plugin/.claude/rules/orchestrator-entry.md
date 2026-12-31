<purpose>
**This is a maintainer reference. The operative copy is `skills/ivy/SKILL.md` § "The entry promise".**

Everything under `.claude/rules/` is delivered by a `paths:` glob, and a `paths:` glob fires on a
**Read of a matching file** — never at session entry, which is when an entry promise would have to be
read to be kept. Shipping the promise here alone would deliver a promise nobody reads, which is the
defect this plugin has already paid for three times (`plan-mode.md`, `gate-verdicts.md`,
`iron-laws.md` all claimed a delivery they did not have).

So this file states the promise for a maintainer settling an argument about what was owed; the
orchestrator body states it where it runs. Change both together.
</purpose>

# The orchestrator entry promise

Ruled on 2026-09-10 across eight user decisions. That record is not part of the published plugin.

## The promise

> **A session that touches Ivy loads the orchestrator body once, at entry, whichever door it came
> through — and loads it again when the SessionStart primer re-fires after a context loss.**

Four clauses, each of which was a live ambiguity before it was ruled:

| clause | ruling | why it is not the obvious reading |
|---|---|---|
| **"touches Ivy"** | an `ivy_*` MCP tool call **or** a `.ivy` file edit (D4). A scope command the user typed is not an entry: a typed `/set-workspace` or `/clear-workspace` runs without the body (Workflow Navigation Landing 33's R6, 2026-11-04); any other typed command that calls a tool from the main thread, `/nct-iut-test` included, is an entry (34's P5) | The antecedent is about *intent*, not about which tool opened the session. |
| **"whichever door"** | door-agnostic (D1, D3) | The promise is that the **body is loaded**, not that a particular tool was called. Half of the sessions that keep it were opened by another tool entirely. |
| **"once, at entry"** | once per session (D2) | A `Skill` invocation injects the body into context, where it **persists** — so entering once already satisfies `skills/ivy/SKILL.md`'s "load-bearing every turn". Measured: all 34 of 34 firing sessions invoked it exactly once, so the rival "every turn" reading has **zero** instances. |
| **"and again on re-fire"** | the SessionStart primer re-fire is the re-entry trigger (D2, D5) | The two readings diverge **only when context is lost**. The primer already re-fires after a compaction; ignoring it is now a named defect rather than acceptable behaviour. |

## What keeps it (Workflow Navigation Landing 34, 2026-11-04)

A request in context lost to a tool whose name matched the user's verb (33's R1), so the promise is
kept by hooks as well as by text:

- **The marker.** The side-state slot `ORCHESTRATOR_ENTERED`, set by `hooks/scripts/record/skill-invocation.py`
  when the main thread loads `panther-ivy-plugin:ivy` (a `Skill` call, bare or prefixed, or the user typing
  `/ivy`); a subagent's load sets nothing. `hooks/scripts/cleanup/orchestrator-entry.py` clears it at
  SessionStart `source: compact`, when the primer re-fires (the re-fire clause), and announces every other
  source it leaves alone. A `/clear` starts a new session; a resumed launch keeps it.
- **The prompt line.** `hooks/scripts/prompt/orchestrator-entry.py` (UserPromptSubmit) puts one line in front
  of the model at each prompt while the marker is absent, naming a schema search as well as a call. It is the
  half read before the first move. No line on a typed `/ivy` or a typed scope command.
- **The backstop.** `hooks/scripts/pretooluse/orchestrator-entry.py` (PreToolUse on ivy-tools and on a `.ivy`
  `Write` or `Edit`) denies a main-thread call while the marker is absent, its reason naming
  `Skill(skill="panther-ivy-plugin:ivy")`. A subagent's call passes, and so does every call in the turn of a
  typed scope command (the slot `SCOPE_COMMAND_TURN`, decided at UserPromptSubmit from the typed text, because
  UserPromptExpansion and UserPromptSubmit fire in no fixed order). It turns a miss into a late load. Its deny
  starts `[ivy-entry] Denied:`, as the classification backstop's does, and a route probe's `hook_says` item
  skips a call either one held, so a held call does not end that window (Workflow Navigation Landing 39, 37's R8;
  until then a denied call ended it).
- **The text.** The primer's `## 1% rule` paragraph and the `description:` both name the trigger, "before the
  first ivy-tools call or .ivy edit of a session".
- **The line at the load** (Workflow Navigation Landing 36, 35's rulings; its text 39's P2). It keeps what follows
  the entry, not the entry itself. When the main thread loads `panther-ivy-plugin:ivy` through the `Skill` tool,
  `hooks/scripts/record/skill-invocation.py` puts `LOADED_LINE` (`lib/orchestrator_entry.py`) in front of the model
  in place of that load's references preload: the first ivy-tools call after the one schema fetch is this turn's
  classification row. A hook's line is read before the body, and the body restates the step as its last section,
  "Your next move on a prose turn". No line in plan mode, on a subagent's load (which keeps the preload), or in a
  turn the user opened by typing another of the plugin's commands: `prompt/orchestrator-entry.py` records that turn
  at UserPromptSubmit in the slot `PLUGIN_COMMAND_TURN`, which lifts no backstop (34's P5) and ends at the next
  prompt that is no delivered notice (see the next entry).
- **The row first, and the hook's twin** (Workflow Navigation Landing 39, 37's R1 to R5 and R8). A loaded
  orchestrator journalled the right twin in its classification row on 15's second round and printed it in no run,
  so the twin left the model's text. `prompt/orchestrator-entry.py` records a prose prompt (any prompt that is not a
  typed `/ivy`, scope command or plugin command) in the slot `CLASSIFICATION_OWED`, and a typed prompt ends it. A
  notice that Claude Code delivers as a prompt, `<task-notification>`, `<agent-message …>`,
  `[Cross-session idle notice] …` or `[Cross-session delivery notice] …`, often in the middle of a turn, opens no
  turn and ends none; a `<cross-session-message …>` is a prose prompt. While it is set,
  the backstop above, and `record/agent-dispatch.py` for a plugin specialist's or critic's dispatch, deny
  every other main-thread ivy-tools call, `.ivy` write and plugin agent dispatch with `CLASSIFICATION_DENY_REASON`,
  which names the append; the classification append itself passes, and so do plan mode (read at each call), a
  subagent's call and a payload naming no session. Only the ivy-tools server writes the row, so a `.ivy` write and
  a dispatch, the triage agent's among them, also pass while this session certainly has none running
  (`lib/server_evidence.py::mcp_server_gone`: no PID file of the session names a running one, and no such server is
  among the processes Claude Code started); where that cannot be told, the hold stands. The row stays owed, so the hold is
  back with the server. `hooks/scripts/record/typed-twin.py` (PostToolUse on
  `ivy_workflow_state`) ends the slot when the engine accepts the row and, on the turn's first row of a specialist
  route, shows `[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)` to the user, a twin that names no
  protocol taking the session's selected workspace. A route with no typed form shows no `[ivy-twin]` line.

## What this promise is NOT

- **Not a claim about activation.** How the harness *selects* this skill is a separate question, and
  `skills/ivy/SKILL.md`'s `description:` is the surface that governs it. Ticket 02 left that string
  unedited, keeping the promise (what is owed) apart from the activation surface (how selection
  happens) so that a later activation change stayed interpretable. **33's R2 lifted that freeze**
  (Workflow Navigation Landing 33, 2026-11-04): a prose request shaped like a tool ("extract
  requirements") reached for the tool and never loaded the body, so the description now names the
  promise's own trigger, "before the first ivy-tools call or .ivy edit", and GEPA's descriptions
  surface was told its `ivy` seed moved.
- **Not a compliance rate.** The promise is kept in 33 of 51 sessions that touch Ivy — **64.7 %**.
  Never quote 68.6 % as compliance, and never quote the 18.4 % firing rate as though it answered this
  question: they have different denominators and answer different questions. Ask which question is
  being asked before quoting a number.

## Known defect class

The SessionStart primer **re-fires after `/compact` and is ignored**. That is the re-entry trigger
this promise names, so an ignored re-fire is a broken promise rather than a cosmetic miss. The 18
historical sessions carrying it are a **regression check, not a fix list** (D8) — do not go back and
"fix" them.
