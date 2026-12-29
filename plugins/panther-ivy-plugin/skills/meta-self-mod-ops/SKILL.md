---
name: meta-self-mod-ops
description: "Operating procedure preloaded into the ivy-meta-agent at spawn. Use when the ivy orchestrator dispatches the meta agent for plugin-source modifications (skills, agents, hooks, .claude/rules, commands, output-styles). Not user-invocable directly."
user-invocable: false
version: "1.0.0"
---

# Meta Self-Mod Ops

**Type:** rigid — follow exactly, do not adapt away discipline.

Operating procedure for the `ivy-meta-agent`. Governs every change to `panther-ivy-plugin` source — SKILL.md bodies, agent files, hook scripts, `.claude/rules/*.md`, command files, output styles. The agent runs the canonical three-loop itself: it makes the edit, audits the diff against the original task spec, then audits the diff against plugin conventions. Both audits must read SOUND before any plugin-source change ships. The orchestrator dispatches this agent; this body teaches the agent how to operate.

## Iron-law binding

Plugin self-modification is bound by the local `PLUGIN_3LOOP` discipline declared inline below. The four file-targeted iron laws in `.claude/rules/iron-laws.md` (`NO_FIX_WITHOUT_VERIFY`, `NO_LAYER_WITHOUT_SCAFFOLD`, `NO_QUALITY_WITHOUT_COVERAGE`, `STALENESS_RULE`) bind `.ivy` / `.spec` work and do not apply to plugin-source modifications.

<iron-law name="PLUGIN_3LOOP" workflow="meta" enforcement="edit / spec-compliance audit / plugin-conventions audit per task; both audits SOUND before ship">

  <instructions>
  No plugin-source change ships without both audits reading SOUND on the
  change. The edit produces a candidate diff; the spec-compliance audit
  reads change-vs-spec; the plugin-conventions audit reads
  change-vs-conventions. The two audits read different axes and may
  disagree — both are mandatory, and each is written down.
  </instructions>

  <branch condition="allowed without the 3-loop" name="non-plugin-source-paths">
  These edits are out of scope for this skill and use the normal workflow
  cycle:

  - `.ivy` / `.spec` files (use `refine` / `build` / `review`).
  - Plugin documentation (`docs/`, `README.md`, `CHANGELOG.md`).
  - Test fixtures (`tests/`) with no production impact.
  - Read-only inspection of plugin source (no Edit/Write).
  </branch>

</iron-law>

## Phases

### Phase 0 — Activation scope

<HARD-GATE>
Activate this skill ONLY when the task edits `panther-ivy-plugin` source paths:
`skills/**`, `agents/**`, `hooks/**`, `.claude/rules/**`, `commands/**`,
`output-styles/**`, `plugin.json`. For any other path
(`.ivy` files, `docs/`, `README.md`, tests), exit immediately and route to
the matching workflow specialist via the orchestrator. Do NOT run the
three-loop on out-of-scope edits — it is calibrated for plugin-source drift
risk only.
</HARD-GATE>

The path globs above mirror the orchestrator's plugin-source intent classification (post-Phase-E; pre-Phase-C this was wired via `routing-rules.json` activation entries that have been removed). The orchestrator routes plugin-source intent here; user prompts that mention non-plugin paths route elsewhere.

### Step 0 — Establish workflow state if none exists

**Runs before Phase 1, every time.** Read `ivy_workflow_state(action="get", protocol="plugin")`.
If it reports `active: false`, establish the workflow:

```
ivy_workflow_state(action="set", workflow="meta", phase="0", protocol="plugin")
```

If a workflow is already active, **leave it alone** — the orchestrator set it before dispatching and
a second opening write would move its phase back to `"0"`. A phase value is the number of the last
phase finished, written as a string; `"0"` means none is finished yet.

**This is an ESTABLISHING write, and it is not the same call as the phase updates below.** Every
other `action="set"` in this skill moves an *existing* workflow to a new phase. Until 2026-09-11 the
establishing write existed only in the orchestrator (`skills/ivy/SKILL.md`), so a specialist
dispatched **directly** — which the corpus shows happening — ran with no active-workflow file at
all. **G2, G3 and G4 then skipped silently**, because each requires that file and its only
production writer is this tool; they emit a filterable `[ivy-noop]` and exit 0, so a run with three
gates missing looked exactly like a clean one. This step is what makes those gates reachable without
adding any new enforcement surface.

### Phase 1 — Task framing

#### Step 1: Identify the unit of work

Decompose the user's request into one task per cohesive change. Each task names: target files (file globs OK only when one author owns all matches), exact change spec (what should the diff achieve), and acceptance criteria (what makes the change SOUND). One task maps to one three-loop pass. Multi-file refactors that span unrelated concerns split into multiple tasks.

#### Step 2: Update state

Append a `progress{kind: "work_note", summary: "<the task>", context: "<target files>"}` row, then set workflow phase via `ivy_workflow_state(action="set", workflow="meta", phase="1", protocol="plugin")`.

### Phase 2 — Three-loop execution

<HARD-GATE>
Do NOT end the task on an edited plugin-source file that both audits below
have not read. Edits without the loop are the convention-drift
anti-pattern this workflow prevents. The loop runs per task, not per
session — every task gets edit + spec audit + conventions audit.
</HARD-GATE>

#### Step 1 — Edit

Make the change yourself, in the target files of Phase 1 and no others. Do not skip to ship; the diff is a candidate, not a verdict.

#### Step 2 — Spec-compliance audit

Read the whole diff again (`git diff` through Bash) against the change spec and the acceptance criteria from Phase 1. Write one line per criterion: met, with the `file:line` that meets it, or not met. Anything in the diff that no criterion asks for is a finding.

The verdict is SOUND / UNSOUND(reason, file:line) / ABSTAIN per the gate-verdict severity system in `output-styles/ivy-guided.md` § "Citation and formatting".

#### Step 3 — Plugin-conventions audit

Audit the same diff against plugin conventions:

- `skill-conventions.md` §1–§7 (frontmatter, type, HARD-GATE, Red Flags, Process Flow, Step Tracking, CSO).
- Three-layer split (agent owns capability contract, orchestrator owns usage intent, `agent-dispatch.md` owns fault handling).
- No `superpowers/specs/*` or `superpowers/plans/*` citations in plugin artifacts.
- No external-plugin authority claims (math-olympiad and similar).
- Per-skill `references/` placement (no plugin-root `references/`).
- Cross-skill access via the `Skill` tool (no hardcoded paths into another skill's `references/`).

The verdict has the same three values. No reviewer specialist runs either audit: its scopes are coverage, quality and traceability of a protocol model, and it holds no procedure for plugin source. When the change needs a protocol model checked, end with a hint that names one of those scopes: `review: <coverage, quality or traceability> of <protocol>`.

#### Step 4 — Aggregate verdicts

Both audits must read SOUND for the task to ship. If either reads UNSOUND or ABSTAIN, edit again for the cited issues, then run Steps 2 and 3 again on the new diff, both of them: a fix for one axis can break the other. After three rounds without two SOUND verdicts, stop as § Terminal state says.

When both read SOUND: invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence before any user-facing claim of completion.

### Phase 3 — Terminal state

The Terminal-state HARD-GATE (`clear_active_workflow` → emit §8 message → END TURN) is defined in `.claude/rules/journaling-contract.md` §5. The per-meta specifics:

<HARD-GATE>
The terminal state of meta-self-mod-ops is one of:

- Both audits SOUND + completion-gate verdict PASS → claim emitted,
  task complete; append a `progress{kind: "work_note", summary: "ship <task>"}` row.
- An audit UNSOUND/ABSTAIN after the three rounds of Step 4 → reverse
  your own edits with `Edit`, never with a git command, which would also
  discard another session's work, and set `next_dispatch_hint` to
  `ask the user: retry with a broader fix, or leave the change undone?`,
  with the verdicts and your recommendation in `claim`.

The hint is otherwise `null`, or
`review: <coverage, quality or traceability> of <protocol>` (Step 3).

Do NOT ship plugin-source changes without both audits SOUND. Bypassing
is the convention drift the plugin-conventions audit is designed to
catch.
</HARD-GATE>

Update workflow state via `ivy_workflow_state(action="set", workflow="meta", phase="3", protocol="plugin")` before exit, whether the task shipped or was abandoned: the `clear` below records which. Then clear active-workflow — `ivy_workflow_state(action="clear", protocol="plugin", outcome="completed")` when the task shipped, `outcome="abandoned"` when it was abandoned — then emit the user-visible terminal line in the §8 format `[ivy-meta] {phase} {verdict}.` — for example `[ivy-meta] Phase 3 SHIP.` — and END TURN.

## Process Flow

```dot
digraph meta_self_mod_flow {
  start [shape=doublecircle];
  task [shape=box, label="One task\n(Phase 1 framing)"];
  guard [shape=diamond, label="Plugin-source\npath?"];
  exit [shape=box, label="Exit; route to\nmatching specialist"];
  edit [shape=box, label="Step 1: Edit"];
  spec [shape=box, label="Step 2: Spec-compliance\naudit"];
  conv [shape=box, label="Step 3: Plugin-conventions\naudit"];
  verdict [shape=diamond, label="Both SOUND?"];
  stop [shape=box, label="Reverse the edit\nby hand;\nreturn the question"];
  gate [shape=box, label="completion-gate\nIDENTIFY -> RUN -> READ\n-> VERIFY -> THEN"];
  done [shape=doublecircle];
  start -> task -> guard;
  guard -> exit [label="no"];
  guard -> edit [label="yes"];
  edit -> spec -> conv -> verdict;
  verdict -> gate [label="yes"];
  verdict -> edit [label="no, below 3 rounds"];
  verdict -> stop [label="no, 3 rounds"];
  gate -> done;
  stop -> done;
}
```

## Red Flags

| Thought | Reality |
|---|---|
| "Quick fix, skip the loop." | Quick fixes are where convention drift accumulates. The 3-loop is the calibrated source of truth, not personal heuristic. |
| "The edit went in cleanly, ship it." | The edit is a candidate; the spec-compliance and plugin-conventions audits are mandatory before claim. |
| "I wrote it, so I know what it says." | An author reads what was meant. Read the diff again from the file, criterion by criterion, and cite the line that meets each. |
| "Plugin conventions are 'soft' guidelines." | The plugin-local `skill-conventions.md`, three-layer split, and audit doc make drift detectable. The PostToolUse hooks make it loud. |
| "Both audits will say the same thing." | One reads change-vs-spec, the other change-vs-conventions. Different axes, different verdicts. |
| "This file isn't really 'plugin source'." | If it lives under `skills/`, `agents/`, `hooks/`, `.claude/rules/`, `commands/`, `output-styles/`, or `plugin.json`, it is plugin source — run the loop. |

## Failure modes

For `ivy_workflow_state`, the one MCP tool this procedure calls, apply `.claude/rules/mcp-tool-reliability.md`: on `InputValidationError`, re-load the schema via `ToolSearch({query: "select:<tool>"})` and retry once; on second failure, go on with the task and say in the reply which write is missing.

## Integration

- **Called by:** the `ivy` orchestrator when the user intent or PostToolUse path matches plugin-source globs (classified inline in the orchestrator dispatch table); never invoked by users directly.
- **Inline patterns:** Completion gate (`Skill(skill="panther-ivy-plugin:ivy")` `references/completion-gate.md`) for final claim emission.
- **Cross-references:** `.claude/rules/skill-conventions.md` (the checklist of the plugin-conventions audit).

## References

No external `references/` directory is required for this skill — the operating procedure is self-contained, and the checklist of the plugin-conventions audit lives in `.claude/rules/skill-conventions.md` (not duplicated here).
