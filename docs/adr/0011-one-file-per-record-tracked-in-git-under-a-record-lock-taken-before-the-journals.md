---
status: accepted
date: 2026-10-11
---

# One file per record, tracked in git, under a record lock taken before the journal's

A home's directory, `protocol-testing/<protocol>/.panther-ivy/`, holds the journal, its archive, the
workflow flag and other per-home state, and the pattern `.panther-ivy/` in the panther_ivy
repository's `.gitignore` ignores all of it. A `git clean -fdx` or a removed worktree deletes
everything there. The journal is one YAML file rewritten under a sidecar `flock`, and the hook library
and the engine each carry a copy of that lock that must agree on its path; the lock is not re-entrant,
so a second `flock` from the same process deadlocks.

Determinations, tickets and efforts are a new kind of content in that directory. They are never
rotated, they are amended in place, and they are what a certification reader follows to see how a
specification was derived. Losing them to a clean, or rewriting all of them to change one, is the
failure they exist to prevent.

We decided three things together. **Each record is its own YAML file**, at
`determinations/<id>.yaml`, `tickets/<id>.yaml` and `efforts/<id>.yaml`, its id a kind prefix (`d-`,
`t-`, `e-`) plus 12 random hex characters; an amendment rewrites only that record's file, through a
temporary file and a rename. **Those three directories and the preserved-output store, `preserved/`,
are tracked in git**, exempted from the ignore rule, while lock sidecars, temporary files and dossier
exports stay ignored. **Each home has one record lock**, a sidecar with one fixed name derived
identically in both repositories, held for every record write and **always taken before the journal
lock**; the pointer row or a ticket's journal row is appended inside the record-lock hold, and a
writer holding the journal lock never takes the record lock.

## Considered options

**One file per kind per home, rewritten whole, as the journal is.** Rejected: every amendment would
rewrite every neighbour, the rewrite would grow without bound because nothing rotates, and one bad
write would put the whole home's record at risk.

**A per-home sequence for ids.** Rejected: two checkouts can each mint the same next number, and
their merge collides; random ids never do, and order comes from each record's timestamp.

**Keep the records ignored, or track the records but not the preserved outputs.** Rejected: an
ignored record is deleted by a clean without a trace, and a tracked record whose raw output was
deleted keeps a citation that no longer resolves.

**Reuse the journal lock.** Rejected: the pointer row could then not go through
`append_journal_event`, which takes the journal lock itself, so the journal module would need a second,
unlocked append.

## Consequences

- No lock spans two homes. A blocker in another home is read, never written, and every amendment
  stays within one home.
- Every commit of records is the human's act, and so is the parent repository's submodule bump that
  follows it.
- The ignore pattern changes form, because git cannot re-include a path under an excluded directory.
- Every existing sweep of `.panther-ivy/` leaves the four directories alone, and a directory read takes
  only id-shaped `*.yaml` names, never an orphan temporary file.
- A preserved output is written once without a lock (temporary file, rename to its digest name, skip
  if present); two writers of one name hold the same bytes.
- An uncommitted record never dirties a subject file's version stamp or the plugin's.
