---
description: Maintainer reference for plan-mode detection and the 5-step authoring procedure. The runtime copy lives in the orchestrator body; this is where a maintainer checks the two against each other.
paths: ["skills/**/SKILL.md", "hooks/**"]
---

# Plan mode handling

When the Claude Code harness activates plan mode, state-mutating tools are blocked and the active workflow must switch to plan authoring. This file codifies the shared detection-and-authoring protocol so each workflow skill (`build`, `refine`, `experiment`, `review`, `triage`, `meta`) only needs to express its own caller-specific option framings.

> **This is a maintainer reference. The runtime copy is `skills/ivy/SKILL.md` § "Plan-mode skip".**
>
> Its `paths:` used to be `["**/skills/*/SKILL.md", "**/*.ivy", "**/*.spec"]`. Both halves failed:
> a `paths:` glob fires on a **Read**, and plan mode must be detected at the **start of a turn**,
> which no Read precedes; and plugin globs resolve **plugin-root-relative**, so `**/*.ivy` matched
> the three in-plugin test fixtures rather than the 674 models four directories above. The
> orchestrator body meanwhile said "drops to plan authoring per that rule's 5-step procedure" — a
> pointer to content that was never in context when it was needed.
>
> Detection signals and the five steps are now inlined in the orchestrator, which loads on `Skill()`.
> Change both together. The globs above are retargeted at the surfaces a maintainer actually reads.

## Detection signals

Any single indicator is sufficient. Inspect system-reminder messages and `additionalContext` blocks accumulated since session start:

1. The literal phrase `Plan mode is active` in a system-reminder.
2. The edit-restriction phrase `You MUST NOT make any edits`.
3. A plan file path of the form `/Users/*/plans/*.md` named in a plan-mode system-reminder (e.g. `"No plan file exists yet. You should create your plan at /Users/<user>/.claude/plans/<name>.md"`).

The three exist because plan-mode activation surfaces at different places depending on whether it was set via CLI flag, keybinding, or `EnterPlanMode` mid-session.

## 5-step plan-authoring procedure

If any indicator is present, switch to plan authoring instead of the normal workflow cycle:

1. **Read-only context gathering.** Check the workflow journal for recent `error`, `gate_verdict`, and `decision` entries; inspect `build-state.yaml` if present; skip any step that would change protocol or model state — an `.ivy` edit, a compile, a verification run, an IUT experiment.

   This prohibition is about *protocol and model* state, not about every byte on disk. Step 4's `plan_approved` journal append is a deliberate, named exception: it is the hand-off signal the whole re-entry chain below is built on, so a reading of Step 1 that forbids it would leave a plan-mode session unable to hand off at all. No other write is exempt.

2. **Situation briefing via `AskUserQuestion`**, framed for plan-mode options. The option set is workflow-specific — each calling skill's Phase 0 block provides its own concrete framings.

3. **Help the user draft the plan** at the path named in the plan-mode system-reminder. If the plan covers a non-trivial implementation, invoke `Skill(skill="superpowers:writing-plans")`. Present option-level decisions via `AskUserQuestion` throughout (per `feedback_askuserquestion_always`); implementation-plan tasks present 2–3 options per modification task (per `feedback_plan_task_options`).

4. **Append a `plan_approved` journal entry** before `ExitPlanMode`:
   ```
   ivy_workflow_state(
     action="append_journal",
     protocol="<protocol>",
     event_type="plan_approved",
     state='{"workflow":"<caller workflow, e.g. build, refine, experiment, review>","phase_before_plan":"<phase name the caller was in>","plan_file":"<absolute path to the plan file>","supersedes":["<optional list of build-state decisions the plan reverses>"]}'
   )
   ```
   The `supersedes` array is populated from a `## Supersedes` block in the plan file, if present.

   The keyword is `state`, not `payload`. `ivy_workflow_state` has no `payload` parameter — this block named one until 2026-09-07, which is the sort of defect that surfaces only when the call is actually made, and this is the one call the entire re-entry chain below depends on. Every other documented `append_journal` call in the plugin already used `state`; this was the single outlier. The parameter accepts a JSON string or an object; the string form above matches the orchestrator and `journaling-contract.md` §3.

5. **Call `ExitPlanMode`** to return control to the harness.

## Plan-mode tool surface

During plan mode, restrict yourself to read-only MCP tools and plan-file edits. The plan file named in the plan-mode system-reminder is the one file to edit freely; `Write`/`Edit` on `.ivy` files is out.

Do not run `ivy_compile`, `ivy_verify` or `ivy_iut_test`. These build, verify or execute — they write artifacts and leave the session in an ambiguous state, and `ivy_verify` now also appends a `verify_result` journal entry of its own (`journaling-contract.md` §3), so it is a writer twice over.

**`ivy_coverage`, `ivy_quality` and `ivy_extract_requirements` were listed here as state-mutating and rejected; that classification is unverified and probably wrong for at least the first two.** They are analysis tools, and a plan-authoring session that refuses them cannot gather the coverage evidence a review plan is built on. Treat them as permitted-but-unconfirmed, and prefer `output="structured"` over `output="manifest"` for `ivy_extract_requirements`, whose manifest path is the one that plausibly writes.

What *is* measured: read-only MCP calls pass in plan mode — `ivy_workspace(action="get")` returned normally from a plan-mode session on 2026-09-07. **What is NOT measured is the Step 4 write.** Confirming it means appending a real `plan_approved` entry from a real plan-mode session, and the journal is shared with concurrent sessions, so it needs either a quiet window or a scratch protocol. Until someone runs it, treat Step 4 as specified-but-unproven: if the harness does reject that append, the `plan_approved → G0 → dispatch` chain never starts from a plan-mode session, and the failure is silent.

## Re-entry on the next turn

The orchestrator's Phase 1.5 (in `skills/ivy/SKILL.md`) handles re-entry on the invocation after `ExitPlanMode`. The `plan_approved` journal entry is the hand-off signal; Phase 1.5 dispatches the G0 plan-gate and, on SOUND, sets the plan's workflow at `plan_approved`'s `phase_before_plan` and dispatches its specialist in the same turn.

Full Phase 1.5 procedure (G0 plan-gate dispatch, parallel critic aggregation per `skills/ivy/references/parallel-dispatch.md`, 2-of-3 vote, same-turn dispatch on SOUND, UNSOUND/ABSTAIN handling) lives in `skills/ivy/SKILL.md` § "Phase 1.5 — Resume hand-off".
