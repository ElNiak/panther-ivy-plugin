# Worked example — QUIC handshake verification (FAIL → SOUND)

A full end-to-end walkthrough of one verify cycle: compile, fail, inline counterexample interpretation, fix, re-verify, completion-gate. The example is illustrative — the exact replies (each opens with its reply header, the `**Outcome**` line first) and trace formats may evolve with the verifier; refresh this page whenever a verifier-pattern is added to `skills/verification-failures/references/verifier_patterns.md`.

## Setup

- Workspace: `quic` (active via `/set-workspace quic`).
- Target spec: `protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy`.
- IUT: `picoquic` (selected at Phase 5 step 2).
- Methodology: NCT.

## Phase 3 — Compile (success)

```text
ivy_compile(relative_path="protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy", protocol="quic")
→
**Outcome**: PASS
**Evidence**: none, 1 evaluated, 1 discharged, 0 refuted, 0 skipped
**Contract**: 1.0.0
**Preserved**: `protocol-testing/quic/.panther-ivy/preserved/tool_output/<digest>` (digest <digest>, 2048 bytes, tool_output, protocol quic)
**Success**: true
**Duration**: 18.40s
**Target**: test

## Compilation: PASS
```

The structural-check + Ivy → C++ compile completed in 18 s (the header's `**Duration**`; the body states no header value again). Phase 3 advances.

## Phase 4 — Verify (FAIL with counterexample)

```text
ivy_verify(relative_path="protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy", protocol="quic")
→
**Outcome**: FAIL
**Reason**: check_failed
**Detail**: 1 of 5 check(s) refuted
**Evidence**: checks, 5 evaluated, 4 discharged, 1 refuted, 0 skipped
**Subjects**: `this`
**Contract**: 1.0.0
**Preserved**: `protocol-testing/quic/.panther-ivy/preserved/tool_output/<digest>` (digest <digest>, 9312 bytes, tool_output, protocol quic)
**Success**: false
**Duration**: 41.70s
**Failed checks**: 1 of 5: `this`

## Verification: FAIL

### Failed Checks
| Isolate | Context | Location | Type |
| --- | --- | --- | --- |
| this | frame.crypto.handle | `quic_server_test_handshake.ivy:142` | assertion |

### Counterexample
    Violated assertion (Line 142):
      require conn_seen(C)
    Execution trace (2 steps):
      Step 1: quic_packet.handle
        conn_seen(0x4c) = false
        scid = 0x4c
      Step 2: frame.crypto.handle
        conn_seen(0x4c) = false
        data_len = 528
```

(The reply's counterexample is a fenced code block; it is indented here only because this example is itself inside one.)

The verify made G4 owed. The refiner fans nothing out: it goes on to the diagnosis, and the loop votes on G4 when it returns.

## Phase 6 — Diagnose (inline counterexample interpretation)

Verify-ops Phase 6 owns counterexample interpretation in-place because `verification-failures` is preloaded at agent spawn. The verifier agent walks the trace step-by-step and matches against the catalog:

```text
Diagnosis (inline against verification-failures catalog):
  Pattern: Missing guard (catalog #410).
  Site: protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy:140
        before frame.crypto.handle(f:frame.crypto, scid:cid, dcid:cid)
  Root cause: the `before frame.crypto.handle` block lacks
              `require initial_received(scid)`. Without this guard, the
              solver finds a path where a CRYPTO frame is processed before
              the matching Initial packet has been seen, leaving
              `conn_seen(scid) = false`.
  Proposed fix:
    @@ -139,3 +139,4 @@
       before frame.crypto.handle(f:frame.crypto, scid:cid, dcid:cid) {
    +    require initial_received(scid);
         require ~conn_closed(scid);
         require crypto_offset(scid) = f.offset;
       }
```

This is an inline interpretation by the verifier agent — no separate diagnostic-agent dispatch. MPE was not needed because catalog `#410` matched cleanly on the first walk.

## Phase 7 — Fix (apply diff)

Attempt counter is at 0 (first fix on this file this session), well below the cap of 3. The refiner appends `progress{kind: "fix_attempt", key: "quic_server_test_handshake.ivy", attempt: 1}` and ends its run with the unified diff in its reply and the hint `build: apply the fix at quic_server_test_handshake.ivy:142`. The loop dispatches the builder, which applies the diff. The edit is to a test spec (`*_test_*.ivy`), so the PostToolUse `posttooluse/gates/run-gate.py --id g3` hook makes the G3 test-spec gate owed. Once G3 votes SOUND, the loop dispatches the refiner again.

## Phase 4 — Re-verify (SOUND)

`NO_FIX_WITHOUT_VERIFY` binds: the claim of resolution is not licensed until a fresh `ivy_verify` reply reads `**Outcome**: PASS` on the edited spec.

```text
ivy_verify(relative_path="protocol-testing/quic/quic_tests/server_tests/quic_server_test_handshake.ivy", protocol="quic")
→
**Outcome**: PASS
**Evidence**: checks, 5 evaluated, 5 discharged, 0 refuted, 0 skipped
**Subjects**: `this`
**Contract**: 1.0.0
**Preserved**: `protocol-testing/quic/.panther-ivy/preserved/tool_output/<digest>` (digest <digest>, 8790 bytes, tool_output, protocol quic)
**Success**: true
**Duration**: 39.90s

## Verification: PASS
```

This verify makes G4 owed on the new result, and only that newest dispatch counts for the file. The refiner ends on `[ivy-refine] Phase 4 PASS (G4 owed).` with `gate_status` `OWED`. The loop fans out three context-isolated G4 critics, which vote `SOUND` (3-of-3), and then relays the pass.

## Completion gate

Invoke `Skill(skill="panther-ivy-plugin:ivy")` and read `references/completion-gate.md` for the 5-step IDENTIFY → RUN → READ → VERIFY → THEN-claim sequence. With the fresh PASS and the journal showing the fix and re-verify in the same run, the gate passes. The user-facing "verification passed" claim is licensed once the loop's G4 vote is SOUND.

## What this example exercised

| Concept | Where it appeared |
|---|---|
| Iron law `NO_FIX_WITHOUT_VERIFY` | Re-verify at Phase 4 before the SOUND claim. |
| G4 is owed by the verify and voted by the loop | Three critics when the refiner returns, before its pass is relayed. |
| Inline counterexample interpretation | Phase 6 catalog walk with no separate diagnostic-agent dispatch. |
| Counterexample interpretation pattern `#410` | Cited by the Phase 6 diagnosis. |
| Phase 7 attempt-counter accountability | `progress{kind: "fix_attempt", attempt: 1}` journal event. |
| `skills/ivy/references/completion-gate.md` | Final IDENTIFY → THEN-claim. |
| G2/G3 follow the edit | The Phase 7 fix is a test-spec edit under refine, so G3 fires on it. |

Refresh trigger: when a new verifier-pattern is added to `verification-failures/references/verifier_patterns.md`, re-render the three replies here with the engine's own `_format_result` (header, body and trace) so the example stays representative of current verifier output.
