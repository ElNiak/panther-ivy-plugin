---
status: accepted
date: 2026-12-26
---

# The plugin's own Python starts through one script

Every hook of the plugin is a Python program, and `hooks.json` used to start each one with the
`python3` it found on the user's `PATH`. That could be any version, with or without the two packages
the hooks import. A version older than the code expects, or a missing package, stopped a hook before
its first line, and a hook that does not start is a check that is absent without a word. The code
carries workarounds for the oldest version a user might have, which can now go.

We decided that **every start of the plugin's own Python goes through one script**,
`scripts/start-python.sh`: each hook command, each call in the launchers, and each command that a
skill or a command file gives. The script names one Python version, 3.11, and the packages PyYAML and
pyflakes, and nothing else in the plugin names them. At each start it asks `uv` for the Python of an
environment that holds them, then replaces itself with that Python.

The reasons are three:

- **One supported Python.** The hooks are written for one version, and the tests that start a hook
  start it under the Python the script names.
- **A user needs nothing new.** `uv` already starts the plugin's language server and MCP server. The
  installation gains one command, `uv python install 3.11`.
- **The cost is small.** Over 20 starts of each kind in random order, on a heavily loaded machine, the
  median was 93 to 102 ms through the script, depending on the uv version, and 47 ms for the
  `python3` it replaces, called directly. Where that `python3` is pyenv's wrapper, as on the machine
  measured, it took 412 ms.

**When uv cannot name a Python, no hook runs.** The script does not fall back to the `python3` on the
`PATH`, never downloads a Python, and gives a hook no exit code 2 of its own, which Claude Code would
read as the refusal of a tool call or of the user's prompt. That holds for a hook file that is gone and
for a script that an update has half written, once its first command is there. Two hook commands, one
at the start of a session and one at each prompt, tell the user and the model what is missing and which
command puts it right. Every other hook command exits 1 and prints nothing.

## Considered options

**Keep `python3`, state its lowest version and its package, and check both at the start of a session.**
Rejected: it adds a requirement that most of the interpreters tried did not meet, and the check only
says what is wrong.

**Keep `python3`, and make the hooks need nothing.** The code would be written for the oldest Python a
system ships, with a copy of PyYAML inside the plugin. Rejected: the copy has to be kept current, and
two Pythons have to be supported.

**Prepare an environment once and start its Python directly.** Rejected: it saves the question to uv at
each start, and it needs a step that builds the environment, a place to keep it and a check that it is
still the right one.

## Consequences

- Claude Code waits for the Python itself: the script is replaced by it. A hook keeps its parent, its
  streams, its exit code and its signals.
- The first start on a machine lets uv use the network for up to four seconds. If that is not enough,
  the hook does not run, and a later start tries again. Where uv finds no Python 3.11 the network is
  left alone, because uv never downloads one here.
- uv stops in places where a `python3` ran: in a folder that was deleted, or with a setting of the
  user's project or shell that means nothing to a hook. The script takes those it knows out of uv's
  way, and the program keeps its folder. `UV_CONSTRAINT`, `UV_OVERRIDE` and `UV_BUILD_CONSTRAINT` are
  among them: they speak of the user's own project, and a relative path in one would stop every hook as
  soon as the session's folder changed. A setting such as a package index or an age limit stays in
  force. `no-cache = true` in a `uv.toml` stops every hook under an older uv such as 0.7.12, which
  deletes the environment before Python starts; a newer uv reads the script's own setting first. The
  message names both ways out: take the line out, or update uv.
- What breaks in the middle of a session is told at the next prompt, and at each one after it until uv
  answers again. No record is kept of what was said, so a cause that lasts gives the same line each
  time. Every start asks uv again, so the hooks come back without a new session, except where a setting
  of the session's own shell is the cause. The hooks of a session's start do not run later, so where that
  start failed too the line asks for a new session; without a record it can only say so as a condition.
  That prompt hook may last ten seconds where most hooks have five, and an answer from uv that is only
  slow gives the line too.
- A session can break so when the disk is full, when another uv holds the lock on the cache, when the
  cache was emptied and there is no network, or when `UV_CONFIG_FILE` or `UV_FIND_LINKS` holds a relative
  path and the session's folder has changed.
- uv needs a cache folder it can write. A command that runs in a sandbox without one uses the Python
  that uv named last. A hook gets no such stand-in, and neither do the plugin's own tests.
- A new third-party import in a hook needs its package in the script. A test compares the two.
- A session that was open before this change keeps its old hook commands until it ends, because Claude
  Code reads `hooks.json` when a session starts. They still work, as long as the hooks still run under
  the user's `python3`.
