"""What kind of agent a hook event is about.

Several hook scripts need to know which agent an event concerns. Four of them
follow a dispatch from its call to its report: ``record/agent-dispatch.py`` at
PreToolUse on the ``Agent`` tool and at SubagentStop,
``journaling/contract-inject.py`` at SubagentStart, ``pretooluse/report-object.py``
at PreToolUse on a subagent's hand-back, and ``record/return-shape.py`` at
SubagentStop and on the ``Agent`` tool's result. The others ask it of one tool
call. That is decided here, so they cannot disagree.

Two questions, two entry points:

* :func:`classify_type` is handed a value known to be a type: the ``Agent``
  tool's ``subagent_type``, or a type the dispatch registry gave back.
* :func:`resolve_agent` is handed a SubagentStart or SubagentStop payload, or
  that of a tool call a subagent makes, such as its hand-back. The payload's
  one value can be a type or, for a dispatch made with ``Agent(name=...)``, the
  label. It reads the value by shape (:func:`classify`) and, for a value that
  may be a label, reads the type back from the dispatch registry.

Kinds. A name on the plugin's roster is a ``specialist``, a ``critic`` or the
``auditor``. The meta agent is not a specialist (it edits the plugin, and
``meta`` is never routed), but it is given the specialist's kind, so every
hook that branches on that kind treats it as one. Any other agent is a
**non-plugin agent**: another plugin's, one
of Claude Code's own, or one the Workflow tool starts. The hooks owe it no
contract and no line of its own. Which non-plugin types exist depends on what
a session has installed, so a type is known to be one by rule
(:func:`classify_type`) and not from a list. A start or a stop cannot apply
that rule to a bare value, because the value may be a label: there the
dispatch registry says what was dispatched under it. Every ``Agent`` call
leaves an entry under each bare value its start may carry, so a bare value
with no entry is one no dispatch of the session filed.
:data:`WORKFLOW_AGENT_TYPE` is the one bare value known without an entry,
because no ``Agent`` call starts such an agent. A value that holds a colon is
not bare. A label cannot hold a colon, so such a value is a type, and without
the plugin's prefix it is another plugin's.

Field names. A SubagentStart or SubagentStop payload carries top-level
``agent_type`` and ``agent_id``. ``subagent_type`` is the ``Agent`` tool's own
parameter name and not a field those events send;
:func:`resolve_agent_type` still reads it after ``agent_type``, as a
defensive read.

Short names. A plugin agent can arrive bare or with the
``panther-ivy-plugin:`` prefix; :func:`short_name` accepts either.

The ``unrecorded`` kind. An unprefixed value with no colon that is off the
roster and is not the Workflow tool's type, carried with an ``agent_id``, may
be a type or the label of an ``Agent(name=...)`` dispatch: for such a dispatch
the start and the stop can carry the label, and the type is then nowhere in
the payload. Its shape does not say which, so :func:`classify` reports the
value as ``unrecorded`` and not ``unknown``, and :func:`resolve_agent` settles
it from the dispatch registry. An ``unrecorded`` identity that comes back from
the resolver means the registry holds no entry for the value: no dispatch of
the session filed it.

The ``auditor`` kind. ``ivy-readback-auditor`` is a blind read-back auditor:
it is handed comment-masked Ivy source, renders in prose what a predicate
literally asserts, and never returns a verdict. It is neither a specialist
nor a critic. As a specialist it would get a directive ordering it to ``Read``
a file path, which dismantles the control its blindness rests on (its
dispatch deliberately carries no paths); as a critic it would be told to
return verdicts. Hence a set of its own.

Prefix precedence. A value that starts with ``panther-ivy-plugin:`` and is
off the roster is always ``unknown``, whatever its ``agent_id``: the prefix
says it is meant to be a plugin agent, not a label. The start hook answers it
with an ERROR and injects nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, Mapping

from .dispatch_registry import lookup_dispatch

PLUGIN_PREFIX = "panther-ivy-plugin:"

SPECIALISTS = frozenset(
    {
        "ivy-refiner-agent",
        "ivy-experimenter-agent",
        "ivy-builder-agent",
        "ivy-reviewer-agent",
        "ivy-triage-agent",
    }
)
#: The specialists whose dispatch waits on an owed or held gate: the four that do
#: protocol work a gate audits. Named rather than derived from ``SPECIALISTS``,
#: whose membership may change. Triage repairs the tool stack and meta edits the
#: plugin, so neither is gated: a held gate must not stop the repair of the tools
#: that would answer it.
GATED_SPECIALISTS = frozenset(
    {
        "ivy-refiner-agent",
        "ivy-builder-agent",
        "ivy-reviewer-agent",
        "ivy-experimenter-agent",
    }
)
CRITICS = frozenset(
    {
        "g-plan-critic",
        "g-fidelity-critic",
        "g-knowledge-critic",
    }
)
AUDITORS = frozenset({"ivy-readback-auditor"})
#: The agent that edits the plugin itself. ``meta`` is a reserved value that
#: is never routed, so it is not a specialist; it is given the specialist's
#: kind all the same, and every hook treats it as one.
META_AGENTS = frozenset({"ivy-meta-agent"})

#: The type name Claude Code gives an agent the Workflow tool starts. Such an
#: agent never passes the ``Agent`` tool, so the dispatch registry can hold no
#: entry for it and its start and stop must not be read as a label whose entry
#: is missing. Hand-kept: the runtime publishes no list to hold it against.
WORKFLOW_AGENT_TYPE = "workflow-subagent"

#: The type name Claude Code starts an ``Agent`` call under when the call
#: names no ``subagent_type``. The dispatch hook cannot read it off such a
#: call, so it is spelled here, for the registry entry that call's start and
#: stop are resolved through. Hand-kept: the runtime publishes no list to hold
#: it against.
DEFAULT_AGENT_TYPE = "general-purpose"

AgentKind = Literal[
    "specialist",
    "critic",
    "auditor",
    "non-plugin",
    "unrecorded",
    "unknown",
    "absent",
]


def called_agent_type(call: Mapping[str, object]) -> str:
    """The type of the agent an ``Agent`` call starts.

    A call that names no ``subagent_type`` starts the default agent, so a
    line about that call names it by :data:`DEFAULT_AGENT_TYPE`. The default
    is applied here, before the type is classified, and never inside
    :func:`classify_type`: a start or a stop that names no agent is not a
    call, and its readers need ``absent`` for it.

    Args:
        call: A mapping that carries ``subagent_type``: an ``Agent`` call's
            ``tool_input``, or a recorded row of one.

    Returns:
        The stripped ``subagent_type``, or :data:`DEFAULT_AGENT_TYPE` when it
        is missing, ``None`` or blank.
    """
    return str(call.get("subagent_type") or "").strip() or DEFAULT_AGENT_TYPE


def short_name(agent_type: str) -> str:
    """Strip the ``panther-ivy-plugin:`` prefix, if present.

    A no-op passthrough when the prefix is absent, so callers can normalize
    either spelling without knowing in advance which one arrived.

    Args:
        agent_type: The resolved identity value, bare or prefixed.

    Returns:
        ``agent_type`` with the leading ``panther-ivy-plugin:`` removed, or
        unchanged if it did not have that prefix.
    """
    if agent_type.startswith(PLUGIN_PREFIX):
        return agent_type[len(PLUGIN_PREFIX) :]
    return agent_type


def resolve_agent_type(data: dict) -> tuple[str, str]:
    """Return ``(value, field_name)``, preferring ``agent_type`` over ``subagent_type``.

    See the module docstring's "Field-name hedge" section. ``field_name`` is
    surfaced in diagnostics so a contributor can tell which spelling
    actually arrived on a real dispatch.

    Args:
        data: The parsed hook stdin payload.

    Returns:
        A ``(value, field_name)`` tuple. ``value`` is the stripped,
        non-empty string found under ``agent_type`` if present, else under
        ``subagent_type`` if present, else ``""``. ``field_name`` is
        ``"agent_type"`` or ``"subagent_type"`` naming which field ``value``
        came from -- always ``"agent_type"`` when ``value`` is ``""``,
        since neither field contributed a value.
    """
    agent_type = data.get("agent_type", "")
    if isinstance(agent_type, str) and agent_type.strip():
        return agent_type.strip(), "agent_type"
    subagent_type = data.get("subagent_type", "")
    if isinstance(subagent_type, str) and subagent_type.strip():
        return subagent_type.strip(), "subagent_type"
    return "", "agent_type"


@dataclass(frozen=True)
class AgentIdentity:
    """Classified agent identity from a SubagentStart (or similar) payload.

    Attributes:
        raw: The resolved identity value verbatim (bare or
            ``panther-ivy-plugin:``-prefixed, whichever arrived), or ``""``
            when neither field was populated.
        short: ``raw`` with the ``panther-ivy-plugin:`` prefix stripped.
        field: Which stdin field ``raw`` came from -- ``"agent_type"`` or
            ``"subagent_type"``.
        kind: ``"specialist"``, ``"critic"``, ``"auditor"`` (the blind
            read-back auditor -- see the module docstring), ``"non-plugin"``,
            ``"unrecorded"`` (an unprefixed value with no colon, off the roster and
            not the Workflow tool's type, carried with an agent id: the label of an
            ``Agent(name=...)`` dispatch, or a type nothing was recorded for;
            from :func:`resolve_agent` it means the dispatch registry holds
            no entry for the value), ``"unknown"``, or ``"absent"`` (neither
            field populated).
        label: The value the event carried, when the type came from the
            dispatch registry and is another string than that value (see
            :func:`resolve_agent`); ``""`` otherwise.
    """

    raw: str
    short: str
    field: str
    kind: AgentKind
    label: str = ""


def _roster_kind(short: str) -> AgentKind | None:
    """Return the kind of a name on the plugin's roster, or ``None`` off it."""
    if short in SPECIALISTS or short in META_AGENTS:
        return "specialist"
    if short in CRITICS:
        return "critic"
    if short in AUDITORS:
        return "auditor"
    return None


def classify_type(agent_type: str) -> AgentIdentity:
    """Classify a value known to be a type, never a label.

    The ``Agent`` tool's ``subagent_type`` and a type the dispatch registry
    gave back are types by construction, so nothing here asks whether the
    value might be a label, as :func:`classify` must for a start or a stop.
    A type that is off the plugin's roster and does not carry the plugin's
    prefix belongs to another plugin or to Claude Code itself. Which such
    types exist depends on what a session has installed, so they are known
    by this rule and never from a list.

    Args:
        agent_type: The type, bare or ``panther-ivy-plugin:``-prefixed.

    Returns:
        An :class:`AgentIdentity` whose ``field`` is ``"agent_type"``:
        ``"absent"`` for an empty value, the roster kind for a roster name,
        ``"unknown"`` for a prefixed name off the roster, else ``"non-plugin"``.
    """
    raw = agent_type.strip()
    if not raw:
        return AgentIdentity(raw="", short="", field="agent_type", kind="absent")

    short = short_name(raw)
    kind = _roster_kind(short)
    if kind is None:
        kind = "unknown" if raw.startswith(PLUGIN_PREFIX) else "non-plugin"
    return AgentIdentity(raw=raw, short=short, field="agent_type", kind=kind)


def classify(data: dict) -> AgentIdentity:
    """Classify a SubagentStart-style payload's agent identity.

    Args:
        data: The parsed hook stdin payload.

    Returns:
        An :class:`AgentIdentity` describing what was found. For a value
        that matches no known bucket: ``"unknown"`` if it is
        ``panther-ivy-plugin:``-prefixed (the prefix outranks the
        ``agent_id`` heuristic below -- see the module docstring's "Prefix
        precedence" note) or if ``agent_id`` is absent/blank;
        ``"non-plugin"`` if it holds a colon without that prefix, because a
        label cannot hold one and the value is then another plugin's type;
        ``"unrecorded"`` only for an unprefixed value with no colon and a
        non-empty ``agent_id``.
    """
    raw, field = resolve_agent_type(data)
    if not raw:
        return AgentIdentity(raw="", short="", field=field, kind="absent")

    short = short_name(raw)
    kind = _roster_kind(short)
    if kind is None:
        if short == WORKFLOW_AGENT_TYPE:
            kind = "non-plugin"
        elif raw.startswith(PLUGIN_PREFIX):
            kind = "unknown"
        elif ":" in raw:
            kind = "non-plugin"
        else:
            agent_id = data.get("agent_id", "")
            has_agent_id = isinstance(agent_id, str) and bool(agent_id.strip())
            kind = "unrecorded" if has_agent_id else "unknown"

    return AgentIdentity(raw=raw, short=short, field=field, kind=kind)


def resolve_agent(data: dict) -> AgentIdentity:
    """Say what was dispatched under the value a subagent's event carries.

    A SubagentStart or SubagentStop payload carries one value, and so does the
    PreToolUse or PostToolUse payload of a tool call a subagent makes, its
    hand-back among them. For a dispatch made with ``Agent(name=...)`` that
    value can be the label, and the type is then nowhere in the payload: the
    dispatch hook filed it in the dispatch registry while it held both. This is
    the one place that reads the registry back, so every hook that asks what an
    agent is gets the same answer.

    Args:
        data: The parsed hook stdin payload.

    Returns:
        The :class:`AgentIdentity` of the recorded type, when :func:`classify`
        reads the value the event carried as ``"unrecorded"`` and the registry
        holds an entry for it. Its ``label`` is that value when the recorded
        type is another string, and ``""`` when the value was the type itself,
        as it is for a dispatch made without a name. Otherwise what
        :func:`classify` returns, unchanged: a ``"unrecorded"`` identity then means
        the registry holds no entry for the value.
    """
    identity = classify(data)
    if identity.kind != "unrecorded":
        return identity
    recovered = lookup_dispatch(identity.raw, data)
    if not recovered:
        return identity
    label = identity.raw if recovered != identity.raw else ""
    return replace(classify_type(recovered), label=label)
