---
status: accepted
date: 2026-12-24
---

# A hook records an owed gate; the orchestrator dispatches its critics

A gate is a vote of three critics on one piece of work. Something has to notice that the work was
done, and something has to start the critics. For a time the hook that saw the work did both: it told
the model that was running to dispatch the critics at once. That instruction was not reliably
followed. The model it reached was often a specialist, which was in the middle of its own procedure
and in some cases held no tool to dispatch with. The orchestrator, on its own turns, does dispatch
reliably.

We decided that **a hook detects and records an owed gate and never asks the model to dispatch it**,
and that **the orchestrator fans out every owed gate**. In particular:

- **A gate is owed by the event that ends the work it judges.** G2 and G3 are owed by a write of a
  model or test file, G4 and G5 by the tool result they judge, and G1, G7 and G8 by the phase write
  that ends the blueprint, the diagnosis and the repair. G7 is owed by a failed phase write too,
  because a diagnosis is often made while the server that takes the write is down.
- **The orchestrator drains owed gates at two moments**: when a specialist returns, before its reply
  is relayed, and before a specialist is dispatched. It drains all of them, one fan-out at a time.
- **A verdict settles only the dispatch of the file it judged.** Two files that owe the same gate are
  two reviews.
- **A PreToolUse hook refuses a protocol specialist** while a gate of that protocol is owed or held.
  G7 and G8 refuse nothing, because they judge the tool stack and not a model.
- **Every finished test run gets its trace review.** A run that did not finish is skipped only when a
  later run of the same test on the same implementation finished.

## Considered options

**Let the hook direct the fan-out.** Rejected: it was tried, and the instruction was not reliably
followed.

**Let a verdict settle every earlier dispatch of its gate.** Rejected: a vote on one layer would
silently clear a layer that no critic read.

**Drain only before the next dispatch.** Rejected: a result would be relayed as finished before its
review, and with no next dispatch the review would never run.

**Let the orchestrator record G7 and G8 when it reads the triage reply.** Rejected: a record that
depends on the model remembering to write it is the weakness this decision removes. The orchestrator
still starts those critics from the reply when no row says that G7 is due, as a fallback only.

## Consequences

- A specialist's reply says that a gate is owed, never how it was voted.
- Every gate is recorded by a hook. G0's records it when the first critic is dispatched, since no other
  event ends the work it judges.
- G7 and G8 join no hold. A vote that is not SOUND sends the triage specialist out again.
- A repair that triage itself calls failed is not reviewed. Its row is closed as a labelled skip.
- A verdict that names no dispatch, as older journals hold, settles its gate on one file only: that of
  the gate's newest dispatch before it.
