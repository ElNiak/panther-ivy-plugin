---
status: accepted
date: 2026-10-11
---

# Raw outputs and dossiers live in a never-rotated, content-addressed store

A determination's evidence often points at text far larger than the determination: the prompt sent to
the model, a generated `.ivy` diff, the three replies of a gate's critics, a verifier's full output.
No store the record can cite keeps it for good. The engine cuts `ivy_verify`'s returned output to
2,000 characters, or drops it in compact mode, before any hook sees it, so a hook cannot keep the
tail of a counterexample. Critic replies survive only in the Claude Code transcript, which is per machine and deleted
after `cleanupPeriodDays`. Every other store the plugin keeps rotates.

We decided that such text is a **preserved output**: kept whole, never rotated, in a store per home at
`preserved/<sub-kind>/<digest>`, named by its content digest. A citation carries the digest, the byte
size and the sub-kind, so the text it names cannot change underneath it, and identical outputs are
stored once within a home. The sub-kinds are closed: a prompt, an AI output, an agent's reply, a
tool's output, and a **Derivation dossier** (the document that reproduces a home's determinations
word for word for an evaluator), which is kept here by digest like any other output rather than in a
file tree. The engine preserves the full output of every `ivy_verify`, `ivy_compile`,
`ivy_iut_test` and `ivy_coverage` run and returns its digest, which also gives a tool result a stable
id.

## Considered options

**Inline the text in the determination.** Rejected: a verify output or a diff runs to tens of
kilobytes, and a record that inlines it stops being readable on its own.

**Point into the Claude Code transcript.** Rejected: transcripts are per machine, never shared, and
deleted on a timer.

**Keep the engine's truncated text, marked as truncated.** Rejected: the lost tail is often the end of
the counterexample, the part a reader needs.

**Write each dossier into a dated directory of its own, outside the store.** Rejected: a dossier is
cited by digest once it is handed to an evaluator, and only the store keeps a digest resolvable for
good. An export copy is still written on every run, into an ignored and disposable directory, so a
person can hand it over.

**One shared store in the plugin home.** Rejected: a citation names its store and home, and a shared
store would mix every protocol's outputs with the plugin's own.

## Consequences

- Nothing is deleted, so nothing bounds growth by deletion; each home's store size is stated in the
  Standing report's footer and in each dossier's limitations block.
- A run that names no protocol has no home and preserves nothing (ADR 0003).
- Listing a home's past dossiers is a directory listing of one sub-kind.
- Identical bytes under two sub-kinds are stored twice; that is the cost of grouping by sub-kind.
- A dossier cited as evidence has the basis "read", because it reproduces what the record holds.
