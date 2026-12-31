---
status: accepted
date: 2026-10-07
---

# Each session keeps its own active workspace

The **workspace** is the engine's include scope and the statusline's partition key: selecting one
says which files a session's tools look at. Until this decision the selection was one file per
workspace root, `.ivy-workspace-state.json`. A session's MCP server wrote it on a `set` or a
`clear`; every server read it once, at its own start; the hooks read it at every run. So a switch
in one session decided where every session started afterwards would begin, and changed what the
hooks of every running session reported at their next run, while no running server heard of it.
A session's tools and its own hooks could then name two different workspaces, and one of the
hooks that reads the selection can refuse a tool call.

We decided that the workspace is each session's own:

- **Each session keeps its own active workspace.** A switch in one session never changes what
  another session's tools, hooks or statusline see.
- **A session that has never chosen starts from the starting workspace**: the group the user
  names in the plugin option `starting_workspace`, the same for every session of that user. With
  none named the session starts with no workspace, which means every file. A name the workspace
  root does not define counts as none.
- **A session's choice lasts as long as its Session folder.** The session's MCP server writes the
  selection into the session's own folder, and the session's hooks and its other servers read it
  there. Clearing the workspace is a choice too: a session that cleared stays cleared across its
  launches, and only a session that never chose reads the starting workspace.
- **`IVY_STARTING_WORKSPACE` decides before the option** when it is set and not blank: a value
  given for one launch overrides the stored setting, the order the folder cap's variable has
  ([ADR 0006](0006-session-folders-go-by-size-never-by-age.md)). The rule that a value off the
  default wins from either name is for booleans
  ([ADR 0005](0005-a-plugin-option-and-its-environment-variable.md)) and means nothing for a
  string.
- **The option is a free string, empty by default.** It offers no closed choice, because groups
  are defined by each workspace root's own `.ivyworkspace` file.

The option and its delivery land first. A hook receives it as
`CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE` once a value is stored, and every server the plugin
starts receives the same name through its block of `.mcp.json` or `.lsp.json`. The per-session
selection and its readers landed after it: each session's MCP server keeps the session's choice in
`workspace.json` at the top of its Session folder, the servers and the hooks read it there, else
the starting workspace, and nothing writes or reads the root file any more.

## Considered options

**One selection per workspace root, as before.** Rejected. The last switch, from any session,
decided what every other session's hooks reported and where every later session started, and no
running server followed it. Several hooks already declined to read the selection, each with a
comment saying that a concurrent session can change it.

**A new session starts from the last selection**, alone or as the fallback when no starting
workspace is set. Rejected: where a session begins would still depend on whichever session
switched last.

**A new session always starts with no workspace.** Rejected for a starting workspace the user
sets. A session with no workspace takes in the whole workspace root at its start.

**The root file as the starting workspace, written on request by a new tool action.** Rejected
for a plugin option. A file that a tool call writes can be changed by any session, and by any
agent that holds the tool; the option is changed by the user alone. The file is also one per
workspace root, where the option is one per user.

**A default field in the tracked `.ivyworkspace` file.** Rejected. That file is part of the
repository: a default there is the same for everyone who checks it out, and changing it is a
commit.

## Consequences

**A user who stores no option starts every session with no workspace**, and such a start
analyses the whole workspace root.

**The option is per user, never per checkout.** Claude Code keeps a plugin option in the user's
settings, so one starting workspace serves every project and every worktree of that user. In a
workspace root that does not define the named group it counts as none.

**A switch made by a subagent moves its session's selection.** The builder and the triage agent
hold the tool that switches. The effect stops at the session's edge.

**Rows are still filed by workflow, never by workspace**
([ADR 0003](0003-rows-are-filed-by-workflow-never-by-workspace.md)). A per-session selection
removes one reason given there for refusing the alternative, and leaves the decision as it is.

**A session launched from an older copy of the plugin keeps reading the root file** for as long
as it runs that copy ([ADR 0004](0004-sessions-run-a-pinned-session-snapshot.md)).

**Between two of the landings the hooks read a file nothing writes.** From the change that stops
the engine writing the root file until the change that stops the hooks reading it, a session that
switches has hooks that still report the workspace the file last held. The two changes are
therefore made one directly after the other.

**What was measured.** On 2026-10-07, with Claude Code 2.1.292 and a throwaway plugin that
declares one string option with an empty default: while nothing is stored, a server block whose
`env` names the option still starts, as an MCP server and as a language server, and receives the
name set to the empty string; a hook process has no such name at all. Once a value is stored,
the server block receives it under that name, in both kinds of server, and so does a hook
process.
