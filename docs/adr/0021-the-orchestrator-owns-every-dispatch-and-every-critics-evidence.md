---
status: accepted
date: 2026-12-24
---

# The orchestrator owns every dispatch and every critic's evidence

Work in the plugin is split between an orchestrator, which runs in the main conversation, and
specialists, which run as subagents. Specialists used to dispatch too: some fanned out the critics of
their own gate, and some called another specialist or an explorer. Not every specialist told to do so
holds the tool for it, a tool that dispatches cannot be narrowed to one kind of agent inside a
subagent, and a specialist that starts its own critics also chooses what they see. Critics have the
matching problem. They read files and search, but they run no command and no Ivy tool, so a rubric
that needs a fresh result asks for something they cannot get.

We decided that **the orchestrator owns every dispatch**, of a specialist, a helper or a critic. No
specialist holds the tool that dispatches: it hands back what should run next, as an owed gate or as
a hint in its reply. And **the orchestrator gathers the evidence of a gate** once, as the gate's
rubric names it, and passes it to the three critics, which hold neither the Ivy tools nor a shell.

**A specialist whose run makes a gate owed stops and returns only where its next step would build on
the audited work.** The builder stops after its blueprint and after each change to a model file, and
triage stops at its diagnosis and at its repair. Every other specialist runs to its end. Either way
its reply names the gate it owes.

## Considered options

**Move only the helpers, and let each specialist keep its own gate.** Rejected: the grant cannot be
narrowed to helpers, so the limit would exist in prose only.

**Grant every specialist the tool to dispatch.** Rejected: whether the votes of critics that a
specialist starts reach the hooks that record them is not measured.

**Grant the critics the read-only Ivy tools, with or without a shell.** Rejected: three critics would
repeat the same slow runs, and a shell in a reviewer meant only to read lets it change what it reviews.

**Stop at every gate.** Rejected: a refiner or an experimenter has finished its work when its gate
becomes owed, and stopping sooner only adds a dispatch.

**Never stop.** Rejected: a builder that goes on writes the next layer on one that no critic has read.

## Consequences

- One change to a model ends one dispatch of the builder, and the next dispatch continues from its
  reply.
- Every dispatch has moved: no specialist holds the tool, and each procedure hands the work back in its
  reply. New text adds no dispatch to a procedure.
- The evidence is still to move. The orchestrator hands a critic its rubric and the artifact the
  gate's row names, and some rubrics still ask the critic for a result it cannot produce.
