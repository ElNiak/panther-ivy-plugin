# NSCT Shadow-NS Experiment-Config Template

Consumed by the `build` workflow's Phase 6 Step 1b NSCT sidecar emission. The template is plain YAML wrapped in a fenced code block below; the build workflow's substituter replaces the two placeholder tokens, `mkdir -p`s the target directory under `experiment-config/protocols/{protocol}/`, and writes the substituted content to `experiment_config_{protocol}_shadow.yaml`.

## Placeholders

| Token | Source in `build-state.yaml` | Fallback if absent |
|-------|------------------------------|--------------------|
| `{{protocol}}` | `protocol` | no fallback — this is required |
| `{{version}}` | `decisions['version']` | literal `<fill-in>` |

## Template (YAML content to write)

```yaml
# NSCT Shadow-NS simulation experiment (scaffold emitted by build Phase 6)
#
# Edit network conditions, services, and IUT plugin names to your scenario.
# This file is a template intended to be customized; it is not ready-to-run.
#
# Source of truth for canonical experiment-config fields:
# experiment-config/base/experiment_config_example_minimal.yaml

logging:
  level: INFO

tests:
  - name: "{{protocol}} NSCT simulation scaffold"
    network_environment:
      type: shadow_ns
      general:
        stop_time: "300s"  # simulated time, in whole seconds
      network:
        latency: 10        # milliseconds
        jitter: 10         # milliseconds
        packet_loss: 0.0   # a rate: 0.001 is 0.1 %
    services:
      client:
        implementation:
          name: <fill-in-iut-plugin-name>
          type: iut
        protocol:
          name: {{protocol}}
          version: {{version}}
          role: client
          target: server
      server:
        implementation:
          name: <fill-in-iut-plugin-name>
          type: iut
        protocol:
          name: {{protocol}}
          version: {{version}}
          role: server
```

## Post-emission checklist

The scaffold is intentionally minimal. Before invoking `panther run` or `/nct-iut-test` against the emitted file:

1. Replace every `<fill-in-iut-plugin-name>` with a real IUT plugin directory name (e.g., `picoquic_shadow`, `ping_pong`; not every implementation runs under Shadow).
2. If the build's target version is known, the substituter already filled `{{version}}`; otherwise replace the literal `<fill-in>` with the protocol version.
3. Adjust `general.stop_time`, `network.latency`, `network.jitter` and `network.packet_loss` to the scenario. The scaffold holds PANTHER's defaults, without loss: a smoke-test configuration, not a meaningful NSCT simulation. PANTHER's Ivy QUIC tester does not send lost data again, so a test with loss can fail for that reason alone.
4. To check the specification, make one of the two services the Ivy tester: `name: panther_ivy`, `type: testers`, `test: <a test of the protocol>`.
5. For multi-role scenarios (man-in-the-middle, bot-net), extend the `services` block per the canonical example at `experiment-config/base/experiment_config_example_minimal.yaml` and the NACT-specific entries in `experiment-config/protocols/*/`.

## Drift note

If PANTHER's config schema evolves (new top-level keys, renamed fields, different network-environment type for Shadow-NS), update this template together with `experiment-config/base/experiment_config_example_minimal.yaml` so the scaffold stays consistent with the canonical example.
