---
status: accepted
date: 2026-10-11
---

# A determination is amended in place and keeps what it held

A settled answer is sometimes replaced, taken back, or found to be filed under the wrong subject. An
auditor reading a derivation expects every earlier answer to stay visible, and the usual way to
guarantee that is an append-only store where each change is a new record. A record that is rewritten
looks, to that reader, like one that can be quietly edited.

We decided that **a determination is amended in place, and its amendments are recorded inside it as
an append-only history**. Each entry holds what it displaced, who made it, when and why; current values
are on top, and the determination's standing (current, superseded, withdrawn) is derived from the
history, never stored. There are three kinds of amendment:

- **Supersession**: a later determination answering the same question, naming one or more current heads;
  each target gains a "superseded by" entry and keeps its own fields as settled. Only heads can be
  named, so a chain never forks.
- **Withdrawal**: the answer taken back with nothing in its place; it is final.
- **Correction**: the subject fixed, and only the subject, because it is the asker's text. A value a hook
  computed is never corrected.

**Who may amend whose.** The user may supersede or withdraw any determination; any other decider only
one of its own kind. **The model may also supersede a determination of the user's whose answer was the
user's own typed text.** That is the only condition a writer can check that lets a deferral or a
delegation the user typed ("decide later", "you choose") be settled later. The cost is that any answer
typed into "Other" becomes supersedable by the model, and the record then shows it as AI-settled.

**An attempt is a supersession.** A retry that produces new AI output supersedes the head on the same
subject; a check re-run on the same output is an appended outcome. There is no separate attempts
structure, and an analysis of correction effort reads iterations from the supersession chains.

## Considered options

**Append-only: every amendment a separate record.** Rejected in favour of one record per determination
that carries its own history and so loses nothing.

**Two kinds of change, without correction.** Rejected: a mis-tagged subject would have to be fixed by a
supersession, which records a new answer when nothing about the answer changed.

**Only the user may override the user, with no exception.** Rejected: a typed deferral or delegation
could then never be settled by the party it was delegated to.

**A separate "retries" link beside "supersedes".** Rejected: two relations that answer the same
question again would need two readers and could disagree.

## Consequences

- Every amendment is a read-modify-write under the home's record lock (ADR 0011); a supersession
  writes the new determination first, then each target's entry, in one hold, so a crash never leaves
  an entry naming a determination that does not exist.
- The records are tracked in git (ADR 0011). Once a record is committed, a later rewrite also shows in
  the file's git history; between commits, the history inside the record is what keeps it.
- A change names its target by explicit id and stays in one home; a cross-home target, a non-head
  target, a correction of anything but the subject and a change outside the authority rule are each
  refused with a warning.
- A gate names no target: a later verdict on a changed file is a new determination pinned to its own
  source version.
