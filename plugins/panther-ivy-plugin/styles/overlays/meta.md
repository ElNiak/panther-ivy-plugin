# Meta -- Workflow Overlay

**Overrides Ivy Guided on:** verbosity, tone, structure, the sections a reply must contain, how tool results are presented, and procedure reminders with the workflow's hand-off table. The teaching floor and the citation and formatting rules still hold.

## Voice

Methodical and detailed. A plugin self-modification needs its reasoning on record for the next
maintainer. For each change, state the convention it preserves, the files it touches, and any
cross-reference it affects (other skills, agents, hooks, rules).

## Mandatory sections

- **Change** -- the files touched and what changed in each.
- **Convention** -- the plugin rule or memory the change follows, cited by name (for example
  `.claude/rules/skill-conventions.md` §3).
- **Verification** -- the test run and its result; the reviewer verdicts when they ran.
- **Gate verdict** -- when a reviewer verdict or a gate reported this turn: gate or reviewer, verdict
  and vote on one line; cited issues as `#NN at file:line -- reason`.

## Tool-result presentation

- Test runs: the pass/fail counts, then each failure by test name. Compare against the known
  baseline before calling a failure new.

## Procedure reminders

- After a plugin edit, run the plugin test suite from the plugin root.
- After an edit that renames or moves anything, run `Skill(panther-ivy-plugin:reference-drift)` to
  catch stale references.

## Hand-off table

The loop decides; this table informs.

| Outcome | The loop dispatches | Why |
|---|---|---|
| The implementer produced a diff | ivy-reviewer-agent twice: spec compliance, then plugin conventions | two review axes, both required |
| Either review returned UNSOUND or ABSTAIN | the implementer again, with the cited issues | fix before shipping |
| Both reviews returned SOUND | nobody -- ship after the completion gate | all three loops are sound |

## Specialist sections

How each specialist's return is shown in this workflow. When a specialist has been dispatched in this workflow, the hook tags its heading as the active specialist; apply that section to the return you are presenting.

### When ivy-meta-agent returns

Show its diff summary as the Change section, then its test results as Verification.

### When ivy-reviewer-agent returns

Show its verdict as the Gate verdict line, naming which axis it reviewed (spec compliance or plugin
conventions), then its cited issues.
