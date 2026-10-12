---
status: accepted
date: 2026-10-11
---

# Determinations are their own record, and the `decision` event points at one

The plugin's journal records events under a lock, and one of its closed event types is
`decision{summary, context}`, which the ops-skills tell the model to append at procedure moments.
That row cannot carry a derivation chain. Nothing reads it back except a count in the session summary
and a dedup scan, and the journal rotates: past 200 entries the oldest half moves to
`journal-archive/`, which no reader opens, so a chain of reasoning that lives in journal rows
truncates without anyone noticing. The user's own rulings sit in the question record, which no code
reads, and which does not say which answers settled a specification question and which only steered
the loop. A certification process for AI-assisted specification asks, for each AI output, for the
tool and version, the prompt, the raw output, what a human changed and why it was accepted, and for
the outcome of five checks run on it; none of that has a home in an event row.

We decided that a settled specification or verification question is a **determination**, kept in a
**record of its own** under its home, never rotated, and that the journal's existing `decision` event
becomes its **pointer row**: a one-line gist plus the determination's id, with `context` optional.
The determination's writer writes the pointer in the same step, after the determination, so there is
never a pointer without its target. Rows written before the change keep their shape and read back as
free notes.

## Considered options

**Widen the `decision` event into the record.** Rejected: the journal rotates, and the record must
never truncate; the event's two registries and the rows already on disk would change meaning under
every reader at once.

**A new event type for the pointer, beside the old `decision` event.** Rejected: one decision would
leave two journal rows that nothing ties together, and the journal would gain a type for something an
existing type already names.

**Retire the `decision` event.** Rejected: an existing type with its two registries already names
the thing the pointer points from, and no new type is needed. Retiring it would also change the
ops-skills that tell the model to write it, which is a separate change from the record's.

**Call the record a "decision record".** Rejected: the plugin already uses that phrase for an ADR,
and a third sense of "decision" would make every instruction that mentions it ambiguous. "Ruling" was
rejected too, because it names a human's settlement and would erase the line between what a human and
what an AI settled, which the certification items need visible.

## Consequences

- One question makes one determination; a routing choice makes none, and a tool result alone is
  evidence until it settles a question someone posed.
- The pointer row's payload change lands in both journal registries, in `journaling-writers.md` § 3
  and in both schema tests, in the same change.
- A supersession is a new determination and gets its own pointer row; a withdrawal or a correction
  gets none.
- A reader reconstructs a derivation from the record, never from the journal: no record is reachable
  only through the journal or its archive.
- The design is in `docs/superpowers/specs/2026-10-11-decision-provenance-design.md`.
