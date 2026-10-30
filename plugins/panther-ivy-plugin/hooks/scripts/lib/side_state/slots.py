"""The catalogue. This is the only file that declares a Slot.

The seam-guard test asserts no ``Slot(`` appears anywhere else under
hooks/scripts. Every attribute defaults, so most lines carry none.
"""

from ._store import Kind, Slot

SESSION_ACTIVITY = Slot("session-activity", Kind.FLAG)
# The opt-in log of activity signals. No hook reads it back and a person may,
# long after the session: a record, bounded like the other record logs.
ACTIVITY_SIGNALS = Slot(
    "signals.log", Kind.APPEND_LOG, durability="record", rotate=(5 * 1024 * 1024, 5)
)
# Two slots describe a launch's servers, not the conversation's work, so a new
# launch of the session starts without them: this counter, and MCP_HEALTH.
INDEXING_DENY = Slot("indexing-deny-count", Kind.COUNTER, per_launch=True)
DRIFT_ANNOUNCED = Slot("drift-advisory.json", Kind.DOCUMENT)
CRASH_NOTICED = Slot("crash-noticed.json", Kind.DOCUMENT)
RECONCILE_ANCHOR = Slot("reconcile-anchor.json", Kind.DOCUMENT)
RETURN_SHAPE_REPORTED = Slot("return-shape-reported.json", Kind.DOCUMENT)
HOOK_DEDUP = Slot("hook-dedup.json", Kind.DOCUMENT)
MCP_HEALTH = Slot("mcp-health-state.json", Kind.DOCUMENT, read_ttl_s=300, per_launch=True)
PLAN_APPROVED = Slot("plan-approved-watermark.json", Kind.DOCUMENT)
INFERRED_PROTOCOL = Slot("inferred-protocol.json", Kind.DOCUMENT)
DISPATCH_REGISTRY = Slot("agent-dispatch", Kind.KEYED_SET)
# Each question call's input as issued, kept by its tool_use_id at PreToolUse:
# the question recorder reads it back when the answer arrives without the
# call's metadata, as an answer given through a remote client does.
ISSUED_QUESTIONS = Slot("issued-questions", Kind.KEYED_SET)
GATE_TALLY = Slot("gate-tally", Kind.TALLY)
INJECTIONS = Slot(
    "injections.jsonl", Kind.APPEND_LOG, durability="record", rotate=(5 * 1024 * 1024, 5)
)
HOOK_EVENTS = Slot(
    "hook-events.jsonl", Kind.APPEND_LOG, durability="record", rotate=(5 * 1024 * 1024, 5)
)
HOOK_OUTCOMES = Slot(
    "hook-outcomes.jsonl", Kind.APPEND_LOG, durability="record", rotate=(5 * 1024 * 1024, 5)
)
# The SessionEnd session summary (style-composition map, ticket 10): a markdown
# document the user reads, written whole once per session by
# render/summary/main.py. A record, so it outlives the session.
SESSION_SUMMARY = Slot("session-summary.md", Kind.TEXT, durability="record")

ALL_SLOTS = (
    SESSION_ACTIVITY,
    ACTIVITY_SIGNALS,
    INDEXING_DENY,
    DRIFT_ANNOUNCED,
    CRASH_NOTICED,
    RECONCILE_ANCHOR,
    RETURN_SHAPE_REPORTED,
    HOOK_DEDUP,
    MCP_HEALTH,
    PLAN_APPROVED,
    INFERRED_PROTOCOL,
    DISPATCH_REGISTRY,
    ISSUED_QUESTIONS,
    GATE_TALLY,
    INJECTIONS,
    HOOK_EVENTS,
    HOOK_OUTCOMES,
    SESSION_SUMMARY,
)
