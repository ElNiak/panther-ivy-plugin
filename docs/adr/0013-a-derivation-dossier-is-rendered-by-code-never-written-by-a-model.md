---
status: accepted
date: 2026-10-11
---

# A derivation dossier is rendered by code, never written by a model

A certification evaluator who has never seen this harness needs to follow how a protocol's
specification choices were made: each question, its alternatives, the answer, who settled it and why,
and what evidence it rests on. That reader is handed a document, the **Derivation dossier**, which an
engine action produces on demand from one home's determinations.

The obvious way to make such a document readable is to have a model write it. But a model-written
overview or narrative is itself AI output. The same certification process would then require its own
tool and version, prompt, preserved raw output and five checks, and the document meant to evidence the
derivation would need evidence of its own.

We decided that **deterministic code renders the dossier and no model writes any sentence of it**. It
reproduces what the record holds word for word: each subject's current answer, then every
determination on its chain oldest first, what each one cites beside a Source caption, every gap marked
where it occurs and counted, and the home's open tickets and what the record cannot see as its
limitations. Every block is compared byte-exact with its source, and the result is written into the
dossier's header.

## Considered options

**A verbatim body with a model-written overview.** Rejected: the overview is AI output needing its own
checks, and it sits at the top of the document an evaluator reads first.

**Model-synthesised prose in a spec's usual shape** (problem, solution, decisions). Rejected: a
paraphrase breaks the verbatim standard the evaluator relies on, and the record's own wording is the
evidence.

**A whitespace-normalised substring check instead of byte-exact comparison.** Rejected: it tolerates
reflowed text but cannot prove the bytes are the ones cited. Normalising belongs only to a person's
later conversion of the dossier into another format.

## Consequences

- The dossier is not AI output and carries no certification checks of its own; a deliverable can cite
  it as such.
- It reads through the same code as the Standing report, so the session's view and the evaluator's
  view cannot disagree about a determination's standing or Contribution.
- Gaps are rendered and flagged, never refused, and every pointer is resolved again when the dossier is
  produced, so a commit or digest gone since reads "unresolvable now".
- Readability comes from layout (a table of subjects, one section per subject, captions), never from
  prose a model writes.
- The action runs on demand; the loop never runs it unasked.
