# Attack-Stage File Examples

Shortened excerpts from files at `protocol-testing/apt/apt_lifecycle/` — the 6 sequential APT stages plus the cross-cutting `attack_white_noise.ivy` and top-level `attack_life_cycle.ivy` aggregator. These files are intentionally thin: they provide action-stub scaffolding plus threat-model rationale in comments. Real attack logic lives in per-protocol bindings under `apt_lifecycle/{prot}_apt_lifecycle/`.

## Stage 1 — Reconnaissance (`attack_reconnaissance.ivy`)

```ivy
#lang ivy1.7

# Reconnaissance: In this first stage, attackers collect information about the
# target organization by investigating its infrastructure, employees, partners,
# or customers. They may employ open-source intelligence (OSINT), social
# engineering tactics, or exploit known vulnerabilities in publicly accessible systems.

# 1. Passive Reconnaissance
#     Description: Gathering information without directly interacting with the target.
action launch_whois_lookup = {}
action launch_dns_query = {}

# 2. Active Reconnaissance
#     Description: Directly interacting with the target's systems to gather information.
action endpoint_scanning(src:ip.endpoint, dst:ip.endpoint) = {}
```

Notes:
- Empty action bodies (`= {}`) are the canonical stub form. Protocol-specific bindings fill them in.
- Comments carry the threat-model taxonomy (OSINT subtypes, active vs. passive scan).
- Action signatures match the underlying protocol's endpoint types (`ip.endpoint`) for later composition.

## Stage 3 — C2 Communication (`attack_c2_communication.ivy`)

```ivy
#lang ivy1.7

include apt_packet

# Stage 3: Establish a Foothold

# After breaching an IT ecosystem, cybercriminals then deploy trojan malware that
# establishes a series of backdoor connections to criminal servers (command and
# control servers) to facilitate the exfiltration of sensitive data.

action start_c2_communication = { }
action stop_c2_communication = { }
```

Notes:
- `include apt_packet` brings in the APT packet abstraction shared across stages.
- Action names are verbs in imperative form (`start_*`, `stop_*`).

## Stage 6 — Exfiltration (`attack_exfiltration.ivy`)

```ivy
#lang ivy1.7

# Stage 6: Exfiltrate Data

# When hackers discover valuable information, it's transferred through the
# backdoors established in stage 3 and into their servers. This usually transpires
# alongside legitimate network processes to mitigate suspicious network activity spikes.

action start_exfiltration = { }
action stop_exfiltration = { }
action eavedrop = { }
action covert_channel = { }
```

Notes:
- Multiple action stubs per stage are fine when the stage has distinct sub-behaviors (start / stop / passive eavesdrop / covert channel).
- The typo `eavedrop` (should be `eavesdrop`) is preserved verbatim for the pattern match — do not silently rename it; file an action-rename task instead if the typo blocks something.

## Adding a new stage file

1. Create `apt_lifecycle/attack_<stage>.ivy`.
2. Copy the `#lang ivy1.7` header and any required `include` directive.
3. Add a multi-paragraph comment block explaining the stage's threat-model role. Cite MITRE ATT&CK or the primary reference if one applies.
4. Declare one or more action stubs with empty bodies. Name them with imperative verbs.
5. Reference the new file from `attack_life_cycle.ivy` if the stage participates in the top-level lifecycle composition.
6. Run `ivy_diagnostics(mode="structural")` on the new file to confirm no structural errors before adding protocol-specific bindings.

## Four extra APT layers

APT builds on the 14-layer NCT template (see `specification-patterns`) and adds these layers:

| APT layer | Location | Purpose |
|---|---|---|
| Attack entities | `apt_entities/*.ivy` (+ per-protocol subdirs) | Attacker, Bot, C2 Server, Target, MIM definitions and parameters |
| Attack entity behavior | `apt_entities_behavior/` | Before/after monitors applied to attack entities |
| Attack lifecycle | `apt_lifecycle/attack_*.ivy` + per-protocol `apt_lifecycle/{prot}_apt_lifecycle/` | 6 lifecycle stages + `attack_white_noise.ivy` (cross-cutting) + `attack_life_cycle.ivy` (top-level aggregator), plus protocol-specific malicious variants |
| Attack-aware application protocols | `apt_protocols/{tls,http,smtp,dns,quic,minip}/` | Attack-context bindings for application-layer protocols |

Each layer follows one core invariant: attack behavior extends, never replaces, the underlying NCT protocol model. A malicious packet is still a packet; the attack layer adds guards and generator bias, not new types.

## 6-stage attack-lifecycle scaffolding

The APT lifecycle in `skills/methodology/references/comprehensive-methodology-detail.md` defines **six sequential stages** (Reconnaissance → Infiltration → C2 Communication → Privilege Escalation → Maintain Persistence → Exfiltration). `apt_lifecycle/` holds one file per stage plus two supporting files: `attack_white_noise.ivy` for cross-cutting background traffic (not a stage; runs alongside any stage), and `attack_life_cycle.ivy` as the top-level aggregator. All are deliberately thin — action stubs plus rationale comments — with real behavior in per-protocol bindings under `apt_lifecycle/{prot}_apt_lifecycle/`.

| # | Role | File | Canonical content |
|---|---|---|---|
| 1 | Stage — Reconnaissance | `attack_reconnaissance.ivy` | `action launch_whois_lookup`, `action launch_dns_query`, `action endpoint_scanning` |
| 2 | Stage — Infiltration | `attack_infiltration.ivy` | Infiltration-stage action stubs |
| 3 | Stage — C2 Communication | `attack_c2_communication.ivy` | `action start_c2_communication`, `action stop_c2_communication` |
| 4 | Stage — Privilege Escalation | `attack_privilege_escalation.ivy` | Privilege-escalation stubs |
| 5 | Stage — Maintain Persistence | `attack_maintain_persistence.ivy` | Persistence stubs |
| 6 | Stage — Exfiltration | `attack_exfiltration.ivy` | Exfiltration stubs |
| — | Cross-cutting | `attack_white_noise.ivy` | Background-traffic generation |
| — | Aggregator | `attack_life_cycle.ivy` | Top-level lifecycle composition |

**Rule.** When adding a new attack-stage file, follow the existing pattern: include `#lang ivy1.7`, include any required apt-layer files at the top, define action stubs with one-line docstrings, and leave protocol-specific implementation to the per-protocol bindings.

**Why:** Thin stage files keep per-protocol attack variants composable; if stages held protocol logic, adding a new protocol would force edits across every stage and break the lifecycle aggregator's contract.

## How NACT diverges from NCT

Three operational differences to keep in mind:

1. **Generator bias.** NACT test generation uses the same `_generating` guard pattern as NCT but weights generator actions toward attacker behavior (spoofed packets, malicious frames, coalesced deliveries). Weight attributes on attack actions typically sit much higher than on legitimate actions.
2. **Role inversion still applies.** Testing an IUT server means Ivy plays a malicious client (or MIM, depending on the attack stage). File naming convention is the same: `{prot}_server_attack_*.ivy` tests an IUT server from the attacker's perspective.
3. **Verification scope.** `ivy_verify` on attack specs verifies attacker-side invariants (what an attacker *can* send while staying within the spec), not IUT defender invariants. Counterexamples here mean the attacker is *unable* to reach a state the model claims should be reachable.
