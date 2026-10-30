# Refine-ops — glossary

Five terms `refine-ops` uses without further definition. Each is a calibrated word with a fixed meaning in the plugin; do not paraphrase.

| Term | Definition |
|---|---|
| `SOUND` | Calibrated verdict from a quality gate (G0-G6) — the tool result and the critic vote agree the property holds. Matches the gate-verdict severity system (see `output-styles/ivy-guided.md` § "Citation and formatting" for the three orthogonal severity systems and how SOUND fits the gate-verdict one). |
| `ABSTAIN` | First-class gate-verdict output: insufficient evidence. NOT a synonym for WARN, UNSURE, or "proceed cautiously." On ABSTAIN, the workflow proceeds to its diagnose phase using `abstain_reason` as the starting hypothesis; it does not treat the upstream tool result as authoritative. |
| MPE | Multi-Perspective Exploration: dispatch N parallel `Explore` agents (Conservative Architect / Pragmatic Engineer / Adversarial Auditor or similar role split) on independent slices of the same context, then aggregate findings. The pattern is inlined into the agent bodies that use it (there is no reflection-patterns skill); the fan-out mechanics are in `skills/ivy/references/parallel-dispatch.md`. |
| Iron law | A binding constraint with a deterministic enforcement site (a hook, a precondition, or a gate-citation requirement). The four iron laws are documented canonically in `.claude/rules/iron-laws.md`; each rigid ops-skill inlines a 1-2 sentence summary plus a pointer to the canonical wording. |
| Knowledge gate | A phase-boundary checkpoint where a specialist records what the phase taught as a candidate learning: one `progress` row of kind `candidate_learning` in the journal, appended without pausing. Knowledge capture judges the candidates later, and its vote is the loop's. |
