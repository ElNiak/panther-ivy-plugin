---
status: accepted
date: 2026-09-22
---

# Journal rows are filed by workflow, never by workspace

A workflow's flag and journal live in its home, `protocol-testing/<protocol>/.panther-ivy/`, and
several sessions write into several homes at once. We decided that a journal row is filed in the
home of the workflow it belongs to — the protocol a writer names explicitly, or the one home whose
flag the writing session owns — and never in a home derived from the shared workspace selection or
from the path of the artifact the row is about. Work that concerns no protocol has a home too: the
plugin home, `protocol-testing/.panther-ivy/`, addressed as `protocol="plugin"`. A session owns at
most one flag across every home, so "the flag this session owns" names one directory or none, and a
writer that resolves none writes nothing and says so. This was ruled by the Journal and
Observability Integrity map (ticket 06, 2026-09-21) after a census found a minip workflow's G3 gate
filed in bgp because the edited test file lived there, and gates filed against whichever protocol
a peer session had last selected as the workspace.

## Considered options

**Artifact first: file the row where the edited file lives.** This is what the hook resolver did
from 2026-09-10 until this decision, as the fix for the workspace-first defect below. Rejected: a
workflow edits files outside its own protocol — a shared shim, a sibling's test — and the row then
lands in a home whose `owed_gates` never reads it, so the gate is not lost but is invisible to the
workflow that owes it. The artifact is data inside the row (`gate_dispatched.artifact`), not its
address.

**Workspace first: file the row under the workspace's `active_group`.** The original design, and
the engine's fallback for every action until this decision. Rejected: `active_group` is one file
any session can repoint, and a critic fan-out was observed repointing it mid-turn; a row then lands
in a home that never ran the gate. The workspace scopes what the tools look at; it does not say
whose work a row is.

**One journal, partitioned on read.** A single file under the plugin root with a `protocol` key on
every row, so no writer ever has to choose a directory. Rejected: every reader, lock, rotation and
PROJECT.md renderer is per-home today, and the 1,171 rows already on disk are per-home; the
migration cost was judged larger than the defect, and the per-home layout is what lets a protocol's
journal travel with its models.

**Refuse ambiguity rather than resolve it.** Accepted as the tail of the chosen rule: a write with
no protocol and no owned flag is refused (engine) or skipped with a warning (hooks) instead of
being guessed at, because a row filed in the wrong home is worse than a row not written — the
former quietly corrupts the record two workflows read, the latter is reported on the line the hook
emits.

## Consequences

- Every engine write — `set`, `clear`, `set_build`, `append_journal` — requires `protocol`;
  `ivy_verify` takes an optional `protocol` and journals nothing without it. Reads keep the
  workspace fallback.
- Hook writers resolve through `journal_destination(protocol, session_id)` (explicit protocol,
  else own flag, else nothing). Readers — the stale sweep, the statusline mirror, the render
  hooks — sweep every home with `find_active_flags()`, the plugin home last. The style overlay
  stays strict to the session's own flag, since showing a peer's workflow was the founding bug of
  session ownership (`journaling-internals.md` §4.3).
- One session, one flag: a `set` in another home ends this session's earlier flag with
  `workflow_ended {superseded}` in that home before the new flag is stamped.
- `protocol_from_path` survives as a lexical helper for the drift hooks, which grade the protocol
  a call is *about*; it is no longer a destination input, and a test guards that no journal writer
  resolves its home bare.
- History stays as written: rows filed by the old rules are not moved.
