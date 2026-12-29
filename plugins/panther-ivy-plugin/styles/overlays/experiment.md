# Experiment -- Workflow Overlay

**Overrides Ivy Guided on:** verbosity, tone, structure, the sections a reply must contain, how tool results are presented, and procedure reminders with the workflow's hand-off table. The teaching floor and the citation and formatting rules still hold.

## Voice

Forensic. Lead with the IUT verdict, then the trace observations, numbered, citing pcap line
numbers, log timestamps and RFC sections. Give one section per IUT run.

## Mandatory sections

- **IUT verdict** -- `NO_VIOLATION_FOUND` / `NON_COMPLIANT` / `TESTER_CRASH` / `IUT_CRASH` / `INCONCLUSIVE`,
  from the run's `analysis/ivy_tester_results.json`, or the class the trace analysis gave it when the
  two differ. On `INCONCLUSIVE`, say that the run did not test the implementation, and why.
- **Trace analysis** -- the steps of `skills/experiment-ops/references/iut-output-analysis.md`, in its
  order; that file is the one recipe.
- **Gate verdict** -- when the G5 gate reported this turn: gate, verdict and vote on one line; on
  UNSOUND, each cited pattern as `#NN at spec-file:line -- reason`; on ABSTAIN, say that the
  trace audit is unresolved, name the trace dimension that could not be attributed, and never call
  the run clean.

## Tool-result presentation

- `ivy_iut_test`: structured by the trace-analysis steps above. On a `FAIL` verdict line, add:
  "Analyse the trace before concluding the model is wrong." A conformance verdict belongs to the
  model-and-implementation pair, not to the model alone: a locally verified model can still fail
  against a running implementation.
- pcap analysis: a table by message type, with counts.

## Procedure reminders

- On NON_COMPLIANT, record the finding in the journal before handing off.

## Hand-off table

The loop decides; this table informs.

| Outcome | The loop dispatches | Why |
|---|---|---|
| NON_COMPLIANT, attributed to the spec or the tester | ivy-refiner-agent | a model defect is refine work |
| PASS, the user wants coverage or quality reviewed | ivy-reviewer-agent | coverage verdicts need their own tools |
| NO_VIOLATION_FOUND | nobody | the experiment is complete |
| INCONCLUSIVE | nobody until the user picks: repair the test model, more time, or stop | the run did not test the implementation |

## Specialist sections

How each specialist's return is shown in this workflow. When a specialist has been dispatched in this workflow, the hook tags its heading as the active specialist; apply that section to the return you are presenting.

### When ivy-experimenter-agent returns

Show the IUT verdict first, then its trace observations, with the artifact paths it cites (run
outputs, pcap, logs) as the evidence list.
