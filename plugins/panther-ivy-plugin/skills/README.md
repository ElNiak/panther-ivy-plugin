# Skills

## Overview

Skills provide reference material and operating procedures for Ivy protocol testing within the PANTHER framework. The plugin uses an **orchestrator + specialist-agent** layout. The 15 skills under this directory split into four roles:

- **Orchestrator (1)** — `ivy/` is the entry point for all protocol work. It routes user intent to a specialist agent or answers knowledge questions inline by reading a knowledge skill on demand.
- **Ops skills (6)** — `scaffold-ops/`, `refine-ops/`, `experiment-ops/`, `review-ops/`, `triage-ops/`, `meta-self-mod-ops/` carry the operating procedures for the mode-first NCT pipeline (build → refine → experiment → review). They are preloaded into their owning specialist agent via the agent's `skills:` frontmatter chain at spawn time and are not user-invocable directly.
- **Knowledge skills (7)** — `apt-attack-patterns/`, `ivy-toolkit/`, `ivy-syntax/`, `methodology/`, `propagation-patterns/`, `specification-patterns/`, `verification-failures/` carry on-demand reference material loaded by the orchestrator and by specialist agents.
- **Maintainer audit (1)** — `reference-drift/` is the plugin's self-audit procedure: it walks every documentation surface and reports where the docs have drifted from what the code does. User-invocable, writes nothing, and reached from the meta workflow. It is the plugin's one **technique** skill (`.claude/rules/skill-conventions.md` §2) — a procedure whose surface-inventory step must be followed exactly, but which no iron law or gate binds.

Specialist execution happens in six sibling agent files under `agents/` (`ivy-builder-agent`, `ivy-refiner-agent`, `ivy-experimenter-agent`, `ivy-reviewer-agent`, `ivy-triage-agent`, `ivy-meta-agent`). Three gate-critic agents (`g-plan-critic`, `g-fidelity-critic`, `g-knowledge-critic`) live alongside them. A tenth agent, `ivy-readback-auditor`, renders blind read-backs of tagged assertions. Each agent is documented in its own file under `agents/`; this file indexes the skills only.

## Runtime composition (at a glance)

A user prompt becomes a workflow run via three layered control-flow steps. The full dispatch contract lives in `ivy/SKILL.md` (the orchestrator's "Dispatch" sections); the diagram below summarises it.

```dot
digraph plugin_runtime {
  rankdir=LR;
  node [shape=box, style=rounded, fontsize=10];

  start    [label="SessionStart\n(workspace/detect.py\n+ prompt/using-plugin.py)"];
  prompt   [label="UserPromptSubmit", style="rounded,filled", fillcolor="#e3f2fd"];
  ivy      [label="ivy orchestrator\n(intent routing, knowledge\nQ&A, active-workflow YAML)"];
  agents   [label="specialist agents\n(refiner, experimenter, builder,\nreviewer, triage, meta)\n+ preloaded *-ops skills",
            style="rounded,filled", fillcolor="#fff3e0"];
  critics  [label="gate critics\n(g-plan-critic,\ng-fidelity-critic,\ng-knowledge-critic)"];
  hooks    [label="PostToolUse adversarial gates\nG0b/G2/G3/G5\n(posttooluse/gates/run-gate.py)"];
  reply    [label="reply to the loop\n(next_dispatch_hint)\n+ clear active-workflow",
            style="rounded,filled", fillcolor="#f3e5f5"];

  start    -> prompt;
  prompt   -> ivy;
  ivy      -> agents  [label="Agent(subagent_type=...)"];
  ivy      -> critics [label="Agent(critic) ×3 parallel"];
  agents   -> hooks   [style=dotted, label="tool result"];
  hooks    -> critics [style=dashed];
  agents   -> reply   [label="phase done"];
  reply    -> ivy     [label="same turn"];
}
```

The three layers each own a unique capability: the ivy orchestrator (intent classification + same-turn routing), `Agent(subagent_type=...)` dispatch (forked-context specialist execution, agent owns its `*-ops` operating procedure), and the specialist's reply (it clears its flag, ends on its terminal-state line, and names what should run next in `next_dispatch_hint`, which the orchestrator reads to dispatch in the same turn). The plan gate dispatches the same way: on a SOUND verdict the orchestrator sets the plan's workflow and dispatches its specialist in that turn. For the rule that specialist agents never invoke each other directly — they always return to the orchestrator first — see each agent file's `<role>` and the orchestrator's `## Dispatch` section.

## Reading order for new contributors

1. **`ivy/SKILL.md`** — the orchestrator. Iron-law primer, methodology routing (NCT/NACT/NSCT), workspace control, dispatch tables for specialist agents and gate critics, post-dispatch sample-verify gate, and the knowledge-question routing table. Read this first; everything else is reached through it.
2. **`.claude/rules/iron-laws.md`** — the four laws (`NO_FIX_WITHOUT_VERIFY`, `NO_LAYER_WITHOUT_SCAFFOLD`, `NO_QUALITY_WITHOUT_COVERAGE`, `STALENESS_RULE`) cited by every ops skill.
3. **One ops skill that interests you** (`scaffold-ops`, `refine-ops`, `experiment-ops`, `review-ops`, `triage-ops`, or `meta-self-mod-ops`) plus its owning agent file under `../agents/` — read them as a pair, since the agent file owns the capability contract and the ops skill owns the procedure.
4. **The knowledge skills cited by that ops skill's phase headers** (e.g. `refine-ops` cites `verification-failures` and `ivy-toolkit`; `experiment-ops` cites `apt-attack-patterns` for NACT and `ivy-toolkit`).

## Orchestrator (1)

| Skill | Type | Iron laws bound | Dispatches | Purpose |
|-------|------|-----------------|------------|---------|
| [ivy](ivy/) | rigid | all four (delegates enforcement to specialist agents) | `ivy-{builder,refiner,experimenter,reviewer,triage,meta}-agent`; `g-{plan,fidelity,knowledge}-critic` | Single session entry point — detect intent, run the iron-law primer, set the active-workflow YAML, dispatch the matching specialist agent or read a knowledge skill inline. Owns the post-dispatch sample-verify gate. |

## Ops Skills (6)

Operating procedures preloaded into a specialist agent via the agent's `skills:` frontmatter. Each `*-ops` skill is the procedure body for one mode of the NCT pipeline; the agent file under `../agents/` owns the capability contract (tools, model tier, `<dispatch-context>` schema, output schema). Not user-invocable.

| Skill | Type | Iron laws bound | Preloaded into | Purpose |
|-------|------|-----------------|----------------|---------|
| [scaffold-ops](scaffold-ops/) | rigid | `NO_LAYER_WITHOUT_SCAFFOLD`, `STALENESS_RULE` | `ivy-builder-agent` | Scaffold and extend protocol models (NCT 14-layer template, NACT 6-stage attack template, NSCT simulation), propagate field/variant changes across layers. NCT phases 2-7. |
| [refine-ops](refine-ops/) | rigid | `NO_FIX_WITHOUT_VERIFY`, `STALENESS_RULE` | `ivy-refiner-agent` | Compile, run `ivy_verify`, interpret counterexamples, drive the Phase 7 fix loop under attempt-counter cap. NCT phases 8-9. |
| [experiment-ops](experiment-ops/) | rigid | `STALENESS_RULE` | `ivy-experimenter-agent` | Configure and run IUT experiments (`ivy_iut_test`), collect logs/pcap, apply the 9-step trace analysis, classify outcome. NCT phase 10. |
| [review-ops](review-ops/) | rigid | `NO_QUALITY_WITHOUT_COVERAGE`, `STALENESS_RULE` | `ivy-reviewer-agent` | Audit RFC coverage, extract requirement manifests, score model quality, analyse IUT traces. |
| [triage-ops](triage-ops/) | rigid | (none — diagnostic) | `ivy-triage-agent` | 9-step MCP / LSP / Serena health-check runbook and repair flow. |
| [meta-self-mod-ops](meta-self-mod-ops/) | rigid | (none — editorial) | `ivy-meta-agent` | Plugin source modification flow (skills, agents, hooks, `.claude/rules/`, commands, output-styles) with self-audit against plugin conventions. |

## Knowledge Skills (7)

On-demand reference material. Loaded by the orchestrator (for "explain X" prompts) or by a specialist agent through its `skills:` frontmatter chain. Flexible (not rigid) — they answer questions, they do not run procedures.

| Skill | Type | Loaded by | Purpose |
|-------|------|-----------|---------|
| [apt-attack-patterns](apt-attack-patterns/) | flexible | `ivy-reviewer-agent`; `ivy-builder-agent` (NACT methodology); `ivy` orchestrator (knowledge questions) | APT 6-stage attack lifecycle, attacker entities, around-block monitor patterns. |
| [ivy-toolkit](ivy-toolkit/) | flexible | `ivy-{refiner,experimenter,builder,reviewer,triage}-agent`; `ivy` orchestrator (knowledge questions) | MCP tool catalogue (19 ivy-tools tools + Serena), parameter matrix, mode map, selection guide. |
| [ivy-syntax](ivy-syntax/) | flexible | `ivy-refiner-agent`; `ivy-builder-agent`; `ivy` orchestrator (knowledge questions) | Ivy 1.7 syntax reference, module system, RFC annotation conventions, test-spec patterns. |
| [methodology](methodology/) | flexible | `ivy` orchestrator (NCT/NACT/NSCT selection and knowledge questions) | NCT (compliance) / NACT (security) / NSCT (simulation) selection and workflow guidance, 14-layer template overview. |
| [propagation-patterns](propagation-patterns/) | flexible | `ivy-builder-agent` (on type change in scaffold-ops); `ivy` orchestrator (knowledge questions) | Field/variant propagation patterns across stack/entities/shims/utils with Ivy-to-C++ encoding tables. |
| [specification-patterns](specification-patterns/) | flexible | `ivy-builder-agent` (layer scaffolding in scaffold-ops); `ivy` orchestrator (knowledge questions) | 14-layer structural template reference and formal-model pattern scaffolding. |
| [verification-failures](verification-failures/) | flexible | `ivy-refiner-agent` (diagnose phase in refine-ops); `ivy-reviewer-agent` (contested findings); G4 / G5 gate critics; `ivy` orchestrator (knowledge questions) | Numbered verifier-pattern catalogue (#100–#599), counterexample interpretation, claim-resolution gate. |

## Maintainer audit (1)

The plugin's self-audit procedure. Unlike every skill above, its subject is the plugin itself rather than an Ivy model, and it is invoked by a maintainer rather than reached through a workflow.

| Skill | Type | Loaded by | Purpose |
|-------|------|-----------|---------|
| [reference-drift](reference-drift/) | technique | the maintainer directly (`user-invocable: true`); routed from `ivy/SKILL.md`'s knowledge-routing table; cited by the meta output-style overlay | Find every string identifier that names a skill, agent, workflow or rule which no longer exists — `Skill()` / `Agent()` calls, names cited in `.claude/rules/`, `_KNOWN_*` sets, tests, evals, hook imports. Eight grep patterns, five drift classes, and the judgment call separating a reserved name from an orphan. |

Run it after any refactor that renamed a skill, agent, workflow or rule, and after any CHANGELOG entry saying "renamed", "moved", "consolidated", "deprecated" or "removed" — that is when the plugin imports cleanly and breaks only on the dispatch path nobody exercised.

## Cross-cutting content (no longer discrete skills)

The four former `cross-cutting-*` skills now live in the surfaces that need them, so there is no separate "cross-cutting" tier:

- **Completion gate** (5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim) — `ivy/references/completion-gate.md` is the **sole** specification. This entry previously said the gate was split between `.claude/rules/iron-laws.md` and each agent file's `## Completion gate` section; both are false — `iron-laws.md` contains no 5-step sequence, and no file under `../agents/` has such a section at all.

  Each ops-skill's *"Before completing, invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md`…"* sentence is **the delivery mechanism, not a restatement of one**, so do not normalise those six sentences away. A specialist agent receives its ops-skill through `skills:` frontmatter at spawn, which is not a tool invocation and fires no hook. The pointer sentence is what makes the agent call `Skill(ivy)`; that call fires the PostToolUse `Skill` hook (`record/skill-invocation.py`), which inlines `ivy/references/*.md` smallest-first under an 8,000-byte / 5-file budget — and `completion-gate.md`, the smallest of them, is always inlined first. That holds for a specialist's load, a subagent's, which is the one these sentences make. A main-thread load of the orchestrator carries no preload: the hook sends its load line in the preload's place, and `references/completion-gate.md` is read there at claim time, as the orchestrator's § References says. `triage-ops`' carve-out and `meta-self-mod-ops`' different trigger clause are deliberate variants, not drift.
- **Knowledge capture** — graduated into the `g-knowledge-critic` agent (G6 adversarial gate), dispatched by the orchestrator at session end via the Knowledge Gate.
- **Parallel dispatch** — graduated into `.claude/rules/agent-dispatch.md` and into the orchestrator's `references/parallel-dispatch.md`.
- **Reflection patterns** — inlined into **ops-skill** bodies as named phase-level gates (`scaffold-ops` every 3 layers, `triage-ops` recovery-failed); there is no replacement skill. No file under `../agents/` mentions them. There are no *completion-tail* Reflection Gate sentences any more: they asked six Opus agents to re-check their own acceptance criteria, and Opus 5 does that unprompted — the instruction bought over-verification, not quality. The phase-level gates stay because they redirect the workflow rather than re-check the model.

## Naming convention

Skills use the **flat-with-prefix layout** — each skill lives at `skills/<name>/SKILL.md` with `name: <name>` matching the leaf directory. The 2026-04-27 audit confirmed empirically that nested layouts with slash-named skills (`skills/<category>/<name>/` with `name: <category>/<name>`) are not registered by the Claude Code harness, so the plugin encodes the orchestrator/ops/knowledge taxonomy by directory name suffix (`-ops`) and by description rather than by nesting. See `.claude/rules/skill-conventions.md` for the canonical rule.
