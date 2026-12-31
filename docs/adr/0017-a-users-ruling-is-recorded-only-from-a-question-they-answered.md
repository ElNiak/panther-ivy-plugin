---
status: accepted
date: 2026-10-11
---

# A user's ruling is recorded only from a question they answered

The record names exactly one decider for each determination, and `user` is the value that matters
most to an auditor: it says a human, not an AI, settled the question. The plugin hears the user in two
ways. An answer to the question tool arrives as structured data a hook can read: the question, every
option with its argument, the choice, any typed notes, and the session. A ruling given in conversation
arrives as prose the model interprets.

Recording the model's reading of prose as the user's decision would attribute to the user a choice they
never confirmed in that form. The same holds for the user's acts on open work, such as opening an
effort, closing a ticket, deferring a defect or releasing another session's claim: if the model writes
them on its own reading, the record says the user did something the user only talked about.

We decided that **the record names the user as the one who acted only on the strength of an answered
question**:

- **A ruling given in prose is echoed back** as a framed confirmation question, with the alternatives
  the model sees; the question recorder hook writes the determination from the answer, and the user's
  click is the attribution.
- **The user's acts on efforts and tickets are put to the user as a plain question; after the answer the
  model writes the act** through the engine's record action, **citing the question record's id**. The
  engine refuses a user act that cites none, and the readers mark a citation that does not resolve or
  does not match.
- **A ruling found in history** enters the record only through a re-ask that reproduces the old
  question as the user saw it and cites the old row; the answer today is the settling moment.

## Considered options

**The model records the user's prose ruling through the engine, quoting the words.** Rejected: the
words are the user's, but the reading of them as an answer to a particular question is the model's.

**The question recorder writes the user's acts too, from a framing carried in the question tool's
`metadata`.** Rejected: the tool's schema declares `metadata` as one
string field, so whether a framing reaches the hook at all is unproven, and the acts would wait on that
probe. The citation route works with the question record as it exists today.

**No confirmation for prose rulings.** Rejected: a ruling given in passing would either be lost or be
recorded without the user ever seeing what was recorded.

## Consequences

- A question that records an act makes no determination; it is the act's evidence.
- The recorder hook writes `user` determinations; the engine writes user acts, and a `user`
  determination only when the framing's carrier is unavailable, in both cases only when it cites the
  answering question record. Any other writer claiming the user is refused with a warning.
- Every user act in the record is checkable against a question record row, and a reader can tell a
  citation removed with its session folder from one that never existed.
- The user clicks more often. That cost is chosen: the click is what makes "decided by the user" true.
