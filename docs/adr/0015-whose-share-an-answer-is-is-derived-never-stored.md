---
status: accepted
date: 2026-10-11
---

# Whose share an answer is, is derived, never stored

An auditor of AI-assisted specification work asks one question of every settled choice: was this the
AI's contribution or a human's refinement? The natural answer is a stored field, "AI" or "human", set
when the determination is written.

A determination already holds everything that question needs. It has exactly one **decider** (the
user, a gate, the model or a tool: whoever's act settled it), its alternatives with the recommended one
marked, the answer, and, when the user typed their own answer, that text. A stored "AI versus human"
field would copy those facts, and a copy can drift from what it copies: a field set to "human" beside an
answer that is the model's recommendation, taken unchanged, says something the record's own fields
contradict.

We decided that **Contribution is derived** from the decider and from how the answer relates to the
alternative marked as recommended, by one table, and never stored:

| Contribution | Decider | Answer |
|---|---|---|
| human-authored | user | the user's own typed answer |
| human-chosen | user | an alternative not marked recommended, or any alternative when none was |
| human-ratified | user | the alternative marked recommended |
| AI-settled | model or gate | — |
| tool-settled | tool | — |

The same rule derives whether the decider took the recommendation, picked another alternative or
wrote their own answer, which is the "what a human changed" item.

## Considered options

**A stored class, computed by a hook at write time.** Rejected: it duplicates the decider and the
answer, and the record would then hold two statements of one fact that can disagree.

**A role-tagged list of parties (proposer, ratifier).** Rejected for the same reason: the proposer is
already read from the recommended mark and the AI stamp, which names every model whose output entered
the turn.

**No named classes, left to each reader.** Rejected: two readers would classify the same determination
differently, and the figure an auditor counts would depend on who counted.

## Consequences

- Contribution cannot disagree with the determination it describes, and it stays countable.
- A determination has exactly one decider; "who settled it" and "whose share the answer is" are
  separate facts.
- A specification choice settled by the model is visible as AI-settled, which makes an agent settling
  what it should have asked countable without a field declaring who should have decided.
- The Standing report and the Derivation dossier compute Contribution through one shared reader.
