---
status: accepted
date: 2026-09-16
---

# Hooks never import the engine

The plugin's hook scripts run as separate Python processes under a per-hook budget of about ten
seconds, and the Ivy language server (`ivy_lsp`) is a separate package that is not guaranteed to
be on that interpreter's path. We decided that no hook script and no hook library imports
`ivy_lsp`, not even optionally: the plugin re-implements what it needs as stdlib-only code, and
anything the engine owns reaches the hooks as data the engine writes to disk — the fingerprint
ledger, the index manifest, the journal. This was ruled while deepening the hooks' per-session
side-state, whose every slot is keyed by a session id that the optional import made
interpreter-dependent.

## Considered options

**Import the engine when it is available, fall back when it is not.** This is what
`lib/hook_utils/session.py` did for session-id resolution. Rejected: a hook's behaviour then
depends on which interpreter happened to spawn it, and the key every per-session file is stored
under is exactly the value that must not vary that way.

**Import the engine unconditionally and make it a hard dependency.** Rejected on a measurement:
`workspace/detect.py`'s `WorkspaceContext` delegation cost 7.6 s of a 10 s hook budget
(`lib/freshness.py` records it), and a hook that times out reports nothing at all.

**Vendor engine modules byte-for-byte.** Accepted only for the outcome contract
(`lib/outcome_contract.py`, SHA-pinned), and only because its content must be identical on both
sides. It is the exception, not the pattern; six re-vendor commits show what it costs.

## Consequences

- A cross-repo deepening has one shape: the engine owns the knowledge and emits it as data; the
  plugin reads the data. Never a shared import, never a second implementation without a pin.
- The workspace-scoped session file the engine writes (`/tmp/ivy-session-<hash>.id`) is read by
  the plugin with a plain file read whose hash rule is pinned by a parity test, not by importing
  the engine's resolver.
- Any `from ivy_lsp` or `import ivy_lsp` under `hooks/` is a defect, and a test asserts there are
  none. Tests under `tests/` may still import the engine to pin parity.
