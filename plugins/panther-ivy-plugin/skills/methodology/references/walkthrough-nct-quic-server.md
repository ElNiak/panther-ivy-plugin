# Walkthrough — NCT path for a QUIC server IUT

A concrete end-to-end walkthrough showing how the NCT methodology drives
the `build` + `refine` + `experiment` workflows from RFC selection to a
SOUND model with IUT testing. The example assumes a fresh workspace and an
IUT that implements the protocol.

## Goal

Test an FRR-Picoquic QUIC server against RFC 9000 §17.2 (long header
packets) and §19.6 (CRYPTO frame) compliance.

## Step 1 — Workspace setup

```text
/set-workspace quic
```

The choice is saved in this session's folder, where the hooks and the servers read it.
The PreToolUse `workspace/scope.py` hook now warns on any
`Write`/`Edit` outside the quic workspace. It never blocks; until 2026-09-22
this walkthrough said it did. Reads across protocols remain free.

## Step 2 — Routing

User prompt: *"create a QUIC server compliance model from RFC 9000 §17"*.

The orchestrator skill `panther-ivy-plugin:ivy` classifies the intent
("create / build a model") and routes to the build workflow per its
Dispatch table. The post-Phase-E orchestrator replaces the pre-Phase-C
`route-user-prompt.py` hook + `routing-rules.json` regex matcher; the
semantics (intent → workflow target) survive but the surface is now a
prose dispatch table in `skills/ivy/SKILL.md` rather than a JSON file.

## Step 3 — Scaffold Phase 1 (Methodology detection)

`build` workflow reads RFC 9000 keywords, finds no `attack` / `attacker`
keywords, no `network simulation` mentions, classifies `methodology=nct`,
and writes `build-state.yaml`:

```yaml
methodology: nct
target_protocol: quic
rfc_source: rfc9000
target_role: server
iut_layer: picoquic
effort: e-<12 hex>   # the build effort, named before the build was dispatched
```

## Step 4 — Scaffold Phase 2 (Blueprint)

Loads `Skill(panther-ivy-plugin:specification-patterns)` and
applies the 14-layer template. For QUIC server NCT the relevant subset:

| Layer | File | Status |
|---|---|---|
| 1 — Types | `quic_stack/quic_types.ivy` | exists |
| 2 — Network | `quic_stack/quic_packet.ivy` | exists |
| 3 — Frame | `quic_stack/quic_frame.ivy` | exists |
| 4 — Connection | `quic_stack/quic_connection.ivy` | exists |
| 7 — Test spec | `quic_tests/server_tests/quic_server_test_handshake.ivy` | NEW |

Only layer 7 will be authored in this run, so it is the one planned file:
Phase 2 opens one work ticket for it in the build effort, which the
orchestrator opened with the user's answer before it dispatched the build.
Its includes already exist, so the ticket has no blockers. Phase 3 claims
the ticket before writing the file and closes it done, citing the compile,
once the file compiles.

## Step 5 — Scaffold Phase 3 (Implement layer 7)

Iron law `NO_LAYER_WITHOUT_SCAFFOLD` binds: before writing
`quic_server_test_handshake.ivy`, run
`ivy_diagnostics(mode="structural")` on the predecessor stack
(layers 1-4). All return SOUND. Layer 7 is authored.

PostToolUse hooks fire on the Write:
- `posttooluse/lint/ivy.py` — fast structural check (passes).
- `posttooluse/gates/run-gate.py --id g3` — makes the G3 test-spec gate owed. The
  builder ends this dispatch, the loop's three critics vote SOUND, and the next dispatch
  compiles the test.

The role-inversion rule applies: testing a QUIC *server* means Ivy plays
the *client* (`quic_server_test_*` files contain client-side
test-traffic generators).

## Step 6 — Scaffold Phase 4 (return for verification)

The builder records phase `"3"`, clears `active-workflow`, ends on
`[ivy-build] Phase 3 PASS.`, and sets `next_dispatch_hint` to
`refine: verify the layers just written`.

## Step 7 — Refine cycle (same turn)

The orchestrator skill `panther-ivy-plugin:ivy` reads the builder's reply,
sets the active-workflow YAML to `refine`, and dispatches
`ivy-refiner-agent` in the same turn.
Refine Phase 3 (compile) → Phase 4 (verify) runs, and the refiner's reply
says that G4 is owed. The loop's G4 critics vote SOUND, 3-of-3, before it
relays the pass.

## Step 8 — Experiment (IUT testing)

Phase 5 dispatches `ivy_iut_test(protocol="quic",
test_name="quic_server_test_handshake", iut_name="picoquic")`. The
run makes the G5 trace-analysis gate owed; when the experimenter returns,
its critics read results.json → tester log →
IUT log → pcap and apply catalog patterns `#100-107` + `#500-559`.
Catalog `#501` (Ivy trace claims event, pcap shows nothing) is the
primary check; `#505` (model bug misattributed to IUT) is the
asymmetry check. Verdict SOUND.

## Step 9 — Back to build (quality gate)

With verification done, the orchestrator dispatches `ivy-reviewer-agent`,
then the builder again, with Phase 5 and the reviewer's findings in the
prompt. Build sorts them as ERROR/WARNING/INFO per `output-styles/ivy-guided.md` § "Citation and formatting" severity.

## What this walkthrough exercised

| Concept | Where |
|---|---|
| `/set-workspace` (an edit outside the workspace draws a warning) | Step 1 |
| Orchestrator dispatch-table intent classification | Step 2 |
| `build-state.yaml` methodology field | Step 3 |
| 14-layer template selection | Step 4 |
| Iron law `NO_LAYER_WITHOUT_SCAFFOLD` | Step 5 |
| Role inversion (Ivy plays client when testing a server) | Step 5 |
| G3 test-spec adversarial gate | Step 5 |
| The specialist's reply and the loop's same-turn dispatch | Steps 6, 7, 9 |
| G4 verification gate | Step 7 |
| G5 trace-analysis gate (catalog `#501`, `#505`) | Step 8 |
| Phase 5 quality gate (on the findings of ivy-reviewer-agent) | Step 9 |
