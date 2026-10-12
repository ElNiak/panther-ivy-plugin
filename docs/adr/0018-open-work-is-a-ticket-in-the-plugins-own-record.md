---
status: accepted
date: 2026-10-11
---

# Open work is a ticket in the plugin's own record

The plugin keeps open work in several hand-written places, none with a lifecycle. `build-state.yaml`
holds `tracks` with hand-written dependency orders, `open_items` as free strings the G1 critic reads
as prior-session blockers, and `layers` with a `status` per model file that a whole-file write can
change at will. `PROJECT.md` has a `deferred_layers` list that nothing fills. Work that outlives a
session had a journal hand-off pair, `pending_dispatch` and `workflow_resumed`, in a journal that
rotates; the loop has retired it, and nothing carries such work between sessions in its place. An UNSOUND gate's defects are tracked by
in-file `[GAP: #NN]` markers that nothing writes. Nothing in all of this can say "what is still
undecided here, and what is still to do" without reading every file by hand.

We decided that **open work is a ticket in the plugin's own lifecycle record**. An **effort** holds
session-sized **tickets** of three kinds (question, research, work), linked by **blockers** across any
home. A ticket is **claimed** explicitly before work and **closed** explicitly, by one closed word
(done, out of scope, abandoned) and citations; its standing (open, blocked, claimed, closed) and the
frontier are derived, never stored. In particular:

- **Every ticket closes by an explicit close**, even a question ticket whose determination already
  settled its question; the close cites that determination.
- **Work that outlives a session is a released ticket**: the departing session releases its claim
  with a note saying what landed and what is left, and the next session claims it. This replaces the
  retired journal hand-off for that case.
- **A scaffold's plan and progress are work tickets** in its build effort: each planned file is a
  ticket, build order is blockers, and a compiled file closes its ticket citing the compile.
  `build-state.yaml` keeps no `layers` going forward, `tracks` and `open_items` give way to tickets,
  and `PROJECT.md`'s `deferred_layers` goes. Existing blocks stay exactly as written, and `set_build`
  refuses to change them.
- **A gate's defects are GAP work tickets** the gate waits on until they close or the user defers
  them.
- **The record holds only efforts run through the plugin's own workflows.** Planning kept outside them
  is not imported and does not shape the record.

## Considered options

**Let a determination's existence close its question ticket.** Rejected: a close is an act with
who, when and why, and the record keeps it explicit even when a determination settled the question.

**Revive the journal hand-off pair.** Rejected: it is a crash-safe pair, but it lives in a rotating
journal, no hook reads it, and it cannot show a released, unclaimed piece of work to anyone who is not
draining that journal.

**Keep `layers` with a validated writer.** Rejected: scaffold progress would be kept in two places,
beside the tickets, and a whole-file write could still change the old one at will.

**Design the record to hold any outside planning as well.** Rejected: the record's scope is the
plugin's own workflows.

## Consequences

- A ticket follows ADR 0003's address: a ticket whose home is neither named nor owned is refused.
- A claim never expires; it ends at a release or a close, and a stale claim shows its age.
- The G1 critic and the scaffold's resume step read the effort's tickets instead of `open_items` and
  `layers`.
- Each ticket open, claim, release and close writes a journal row; an effort's open and close do not.
- Pending hand-written work is migrated once, by a question the landing session puts to the user;
  finished work is never migrated.
- The Standing report answers "what is still undecided, what is still to do, who decided the rest"
  from these tickets and the determinations.
