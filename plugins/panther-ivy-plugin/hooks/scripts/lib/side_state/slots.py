"""The catalogue. This is the only file that declares a Slot.

The seam-guard test asserts no ``Slot(`` appears anywhere else under
hooks/scripts. Every attribute defaults, so most lines carry none.
"""

from ._store import Kind, Slot

SESSION_ACTIVITY = Slot("session-activity", Kind.FLAG)
# Orchestrator entry (Workflow Navigation Landing 34): set when the main thread
# loads panther-ivy-plugin:ivy, cleared by the primer at SessionStart compact.
# Not per-launch: a resumed launch restores the transcript, so the load stands.
ORCHESTRATOR_ENTERED = Slot("orchestrator-entered", Kind.FLAG)
# Set at a prompt the user opened by typing set-workspace or clear-workspace,
# removed at the next prompt that is no delivered notice: the turn whose
# ivy-tools calls the backstop lifts.
SCOPE_COMMAND_TURN = Slot("scope-command-turn", Kind.FLAG)
# Set at a prompt the user opened by typing another of the plugin's commands,
# removed at the next prompt that is no delivered notice: the turn whose
# orchestrator load gets no twin line (Workflow Navigation Landing 36). It lifts
# no backstop.
PLUGIN_COMMAND_TURN = Slot("plugin-command-turn", Kind.FLAG)
# Set at a prose prompt, removed by that turn's accepted classification append
# or by the next typed prompt: the turn whose other ivy-tools calls, .ivy writes
# and plugin agent dispatches the backstop holds (Workflow Navigation Landing 39).
# A delivered notice (``is_delivered_notice``: a background task's end, an agent's
# hand-back, another session's idle notice, what became of a message to another
# session) sets and removes none of these three turn slots.
CLASSIFICATION_OWED = Slot("classification-owed", Kind.FLAG)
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
# One gate's open round of three critics: what ``lib.gate_tally.opened_tally``
# gives; ``dispatched``, the ``tool_use_id`` of each critic's dispatch with its
# number or None, which record/agent-dispatch.py writes and which says whose
# returns count; ``dispatched_at``, the time of the last of those dispatches;
# ``launched``, the critics of the round that run in the background, by agent id,
# ``ended``, the critics that have stopped, and ``resumed``, when each critic that a
# message has started again was resumed, by agent id, all three written by
# record/return-shape.py; and ``after_notice``, which prompt/style.py sets at a
# delivered notice and at a prompt that keeps the round.
GATE_TALLY = Slot("gate-tally", Kind.TALLY)
# The gate fan-outs that have closed, newest last: a critic resumed with
# SendMessage fills its own unreadable vote there. Kept apart from GATE_TALLY,
# whose every value is an open tally that prompt/style.py may discard. Its one
# writer, record/return-shape.py, bounds the list in number and age.
CLOSED_ROUNDS = Slot("closed-rounds.json", Kind.DOCUMENT)
# The specialists asked once for the JSON object their report lacked, by agent id;
# the value is the event it was asked at. Both hooks that ask read it, so an agent
# refused at its hand-back is not also continued at its stop. Text rather than
# JSON, so a mark that holds any other text still reads as one. An empty mark, or
# one whose bytes are no text, reads as absent: that agent is asked once more,
# which writes the mark again.
REPORT_ASKED = Slot("report-asked", Kind.KEYED_SET)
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
    ORCHESTRATOR_ENTERED,
    SCOPE_COMMAND_TURN,
    PLUGIN_COMMAND_TURN,
    CLASSIFICATION_OWED,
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
    CLOSED_ROUNDS,
    REPORT_ASKED,
    INJECTIONS,
    HOOK_EVENTS,
    HOOK_OUTCOMES,
    SESSION_SUMMARY,
)
