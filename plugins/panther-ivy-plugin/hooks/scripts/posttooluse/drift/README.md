# posttooluse/drift/

PostToolUse drift reporting: say when an edit has just made a recorded verdict stale.

| File | Event | Matcher | Purpose |
|---|---|---|---|
| `ivy-edit.py` | PostToolUse | `Write\|Edit` | After a `.ivy` edit, say whether it has just invalidated the last recorded tool result for that file's protocol. The protocol is derived from the edited path, not from the active workspace. Warns, never blocks; exits 0 on every path. |

It is one of three drift surfaces, with `workspace/detect.py`'s SessionStart card and
`pretooluse/drift-advisory.py` before `ivy_verify` / `ivy_compile`. It shares its event and matcher
with `lint/ivy.py` but stays a separate script because the two answer unrelated questions: that one
asks whether the file is structurally sound, this one whether your last verdict still holds.
Keeping them apart lets the injection ledger show which of the two fired. Freshness is computed by
`lib/freshness.py`.

This directory had no README until 2026-09-22 (hook-review ticket 21).
