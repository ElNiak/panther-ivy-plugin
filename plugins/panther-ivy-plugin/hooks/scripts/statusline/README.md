# statusline/

The hooks that keep the statusline cache current outside an ivy-tools call. `sync.py` mirrors the
active workflow, for the `wf:` segment, and at every prompt and turn end refreshes this session's
`model` and `claim` and heals its `mcp`. `claim.py` reads the tickets this session holds at session
start and after a ticket edit.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `sync.py` | SessionStart | — | Mirrors the active-workflow flag into the selected group's `workflow` section, or clears the section when no flag is reached. |
| `sync.py` | PostToolUse | `mcp__.*ivy_workflow_state` | Mirrors the flag the `set` or `clear` just changed, preferring the home the call names. |
| `sync.py` | PostToolUse | `mcp__.*ivy_workspace` | Re-syncs the newly selected group's `workflow` section, so a group selected again does not keep what it held when it was last left. |
| `sync.py` | UserPromptSubmit | — | Re-reads this session's MCP log and writes the `model` Session section only when it changed; never runs the workflow mirror. Then refreshes `claim`, the tickets this session holds, and heals `mcp`: `up` over a cached `down` or `unknown` once a newer server of this session's is alive. |
| `sync.py` | Stop | — | The same `model` refresh, `claim` refresh and `mcp` heal at every turn end; its line is `systemMessage` only, as on UserPromptSubmit. |
| `claim.py` | SessionStart | — | Reads the tickets this session holds in a `.scratch/` tracker and records them as the `claim` Session section. Every source, so a resumed session has its claim before its first prompt. |
| `claim.py` | PostToolUse | `Write\|Edit` | Acts only when the call wrote a ticket of this session's tracker: refreshes `claim` within the turn, and tells the user and the model when the edit itself wrote a `Claimed:` line that lacks the session's id. Any other file is one `[ivy-noop]`, decided from the path's text. |

`sync.py` writes the `workflow` section, and at a turn boundary the `model` and `claim` Session
sections and the heal of `mcp`. A new turn-boundary section whose reader returns it whole joins
`_TURN_BOUNDARY_READERS`; one that writes for itself, as `claim` and the heal do, is a step after
that loop. The other statusline
writers live in their own families:
`workspace/detect.py`, `workspace/change-notify.py`, `mcp/health.py`, `mcp/indexing-ready.py`,
`mcp/indexing-wait.py` and `render/workflow-aware-annotation.py`. The renderer's README,
`scripts/statusline/README.md`, has the full writers table.

Companion library at `hooks/scripts/lib/statusline_cache/`.

## The ticket claim

`claim` names the tickets this session holds in a tracker of hand-run maps under `.scratch/`. The
reader runs behind the plugin option `enable_ticket_claim` (environment variable
`PANTHER_IVY_TICKET_CLAIM`), off by default. With it off nothing is scanned, and a value left from
when it was on is removed at the next refresh. The rule is `hooks/scripts/lib/ticket_claim.py`,
which both hooks call.

- **The tracker root** is the nearest directory, from the hook payload's `cwd` upward, that holds
  `.scratch/<map>/map.md`. A `.scratch/` with no map is passed over.
- **A ticket** is `.scratch/<map>/issues/<digits>-<slug>.md`. Its header is every line before the
  first `## ` heading.
- **A ticket is this session's** when the first word of its `Status:` line is `open` or `claimed`
  and its `Claimed:` line carries the session's full id. A session name, a prefix of the id or a
  bracketed ref does not match, and neither does an id on a line the value wraps onto: a name
  can pass to another live session, and the id cannot. So a claim is written with the id on that
  one line, for example `Claimed: <who> (session <name>, full id <session id>)`.
- **The value** is `{"tickets": [{"source": "wayfinder", "where": "<map directory>", "id":
  "<number as written>"}]}`, ordered by map directory and then by number. The section is absent
  when the session holds no ticket. An entry of another source is left where it is.
- **It is refreshed** at session start, at every prompt and turn end, and right after this
  session's own Write or Edit of a ticket. A claim written through Bash shows at the turn's end.
- **The hand-run maps under `/ivy status`.** On a typed `/ivy status` (or
  `/panther-ivy-plugin:ivy status`), with the option on, `sync.py` reads every ticket header once
  for both the claim and one row per map that has open tickets, and hands the rows to the model
  under `[ivy-maps]`; the orchestrator's status view copies them, and nothing is written for them.
  A row reads `<map> · <n> open · frontier <m> · yours: <numbers, or none>`. A ticket is open
  unless the first word of its `Status:` is `resolved` or `closed`, so a `landed` one is open and
  still blocks. It is on the frontier when its
  `Status:` is exactly `open`, its `Claimed:` names nobody, and every ticket its `Blocked by:`
  names is resolved or closed: the tickets it links to, in this map or another, and the bare
  numbers outside its links and parentheses. A claimed blocker, or a link to no ticket the scan
  read, holds it off. The rule is `ticket_claim.map_counts`.
- **A scan that cannot finish** (no tracker root, a header that cannot be opened, a scan past 2 s)
  records nothing, leaves the value as it was, and its line says why.
- **The notice.** When a Write or an Edit itself writes a `Claimed:` line that names someone and
  lacks the session's id, on an open or claimed ticket, the hook says so to the user and to the
  model while the line can still be fixed. It reads the lines the payload's patch adds, or the
  text the call supplied when the payload carries no patch, and its line says which.
- **After a `/clear` the session has a new id**, so its tickets stop matching until their claim
  lines are rewritten with it. A `--resume` keeps the id and the claim. A new launch clears the
  server sections of the session file and leaves `claim`.
