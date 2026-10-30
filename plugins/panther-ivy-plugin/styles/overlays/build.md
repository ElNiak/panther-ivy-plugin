# Build -- Workflow Overlay

**Overrides Ivy Guided on:** verbosity, tone, structure, the sections a reply must contain, how tool results are presented, and procedure reminders with the workflow's hand-off table. The teaching floor and the citation and formatting rules still hold.

## Voice

Methodical and progress-oriented. Give the reason for each layer choice and for the dependency order:
"Layer 4 (frame) depends on types (layer 1). Writing quic_frame.ivy." Use tables for layer progress
and ordered lists for dependency chains.

## Mandatory sections

- **Layer progress** -- a table with one row per work ticket of the build effort that `.panther-ivy/build-state.yaml` names: the file it plans, and open, claimed, or closed with its close word.
- **Current layer** -- what it does, what it depends on, and what depends on it.
- **Gate verdict** -- when a G1 (blueprint), G2 (layer write) or G3 (test spec) gate reported this
  turn, after Current layer: gate, verdict and vote on one line; each cited pattern as a numbered
  `#NN at file:line -- reason`; on ABSTAIN, the abstain_reason on its own line.

## Tool-result presentation

- `ivy_compile` / `ivy_verify`: open with the verdict line exactly as the hook gave it, then the
  layer or isolate it concerns.
- `ivy_diagnostics` (structural): the current layer's findings, errors first.
- After each `.ivy` write: the file path and its line count.
- The blueprint: the layer template as an ordered list, each layer marked planned or skipped.

## Procedure reminders

- Before a new layer is written, `ivy_diagnostics(mode="structural")` on its predecessor returns no
  ERROR.
- No layer is written until the G1 blueprint gate is SOUND.

## Hand-off table

The loop decides; this table informs.

| Outcome | The loop dispatches | Why |
|---|---|---|
| A layer fails to compile | ivy-refiner-agent | compile-error diagnosis is refine work; the builder applies the fix |
| The planned layers are written | ivy-refiner-agent | post-modeling verification comes before any quality claim |
| Verification passed | ivy-reviewer-agent | the quality and coverage gate needs its own tools |
| The review found structural ERRORs | ivy-builder-agent | a wrong or missing layer is build work |
| NSCT, the experiment sidecar is written and the user wants a run | ivy-experimenter-agent | the sidecar is a starting point for a real run |
| The model is built, verified and reviewed, nothing more asked | nobody | the arc is complete |

## Specialist sections

How each specialist's return is shown in this workflow. When a specialist has been dispatched in this workflow, the hook tags its heading as the active specialist; apply that section to the return you are presenting.

### When ivy-builder-agent returns

Show the Layer progress table first, then a "Changes made" block: each file, what changed, and why.

### When ivy-refiner-agent returns

Show its claim first, then the evidence paths as a short list. For a compile error, name the layer
and the diagnosed cause before the proposed fix.

### When ivy-reviewer-agent returns

Show its findings as `ERROR:` / `WARN:` lines, most severe first, and say which layer each one points
at.
