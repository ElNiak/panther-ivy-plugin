# Scaffold Workflow — Blueprint Methodology Choices

Detailed per-methodology layer selection for Phase 2 Step 3 of the build workflow. This reference documents which layers each methodology requires, what choices the user makes, and how those choices become work tickets in the build effort.

---

## NCT — Network-Centric Compositional Testing

Use the 14-layer template from the `specification-patterns` skill. Propose which layers apply to the target protocol and aspect:

- Which of the 14 layers are needed for the target protocol.
- Dependency order for construction (Types → Frame → Packet → Connection → …).
- Minimum viable set: typically 7 layers (Types, Frame, Packet, Connection, Entity Defs, Entity Behavior, Shims).
- Which layers already exist and can be reused.

Each chosen layer is one planned file. Once the blueprint is approved, `SKILL.md` Phase 2 Step 4 opens a work ticket for each in the build effort, blocked by the files it includes; Phase 3 closes each done as it compiles.

## NACT — Network-Attack Compositional Testing

Start from the NCT 7-layer minimum (always included as a prefix), then add the NACT additions that the dispatch prompt or the build effort's goal names, as documented in `comprehensive-methodology-detail.md`'s NACT section (the canonical list of APT lifecycle files, attack entities, and cross-cutting patterns).

**The additions** (at least 1 required; the prefix 7 NCT layers are assumed). When neither the prompt nor the goal names one, end the run with the hint `ask the user: which NACT additions, the APT lifecycle, white noise, attack entities?` and put the three, the one you recommend first, in `claim`. The user may pick several:

1. **Full APT lifecycle** — the 6 attack-lifecycle stages from `attack_reconnaissance.ivy` through `attack_exfiltration.ivy`, composed via `attack_life_cycle.ivy`. Includes: reconnaissance, infiltration, C2 communication, privilege escalation, persistence, exfiltration.
2. **Cross-cutting white_noise** — `attack_white_noise.ivy` for distraction attacks that cover the primary attack operation. Independent of the 6-stage lifecycle; can be included alone or alongside it.
3. **Attack entities package** — entity definitions under `apt_entities/` for the additional roles NACT requires (Attacker, Bot, C2 Server, Target, MIM), plus behavioral constraints under `apt_entities_behavior/`.

Each file of the chosen subset is one more planned file, and gets its own work ticket in the build effort at Phase 2 Step 4; the ticket stays open until Phase 3 writes and compiles the file.

## NSCT — Network-Simulator Centric Compositional Testing

Use the NCT 7-layer minimum verbatim — NSCT does not require new `.ivy` files relative to NCT.

**Inform the user**: "NSCT adds a Shadow-NS experiment-config YAML at Phase 6 Wrap-up; the `.ivy` blueprint is identical to NCT."

The NSCT-specific artifact is emitted by Phase 6 Step 1b, not by Phase 2. See `methodology` skill's `references/nsct-experiment-template.md` for the template and the emission substituter.

## Methodology drift note

If `methodology`'s canonical lists change (new NACT lifecycle file, renamed attack entity), update this reference together with `comprehensive-methodology-detail.md` so the additions stay consistent with the canonical methodology text.
