"""Session-scoped bridge from the value a start or a stop carries to its subagent_type.

The SubagentStart / SubagentStop events do not carry the dispatched
specialist's type when the caller passed ``Agent(name=..., subagent_type=...)``:
the payload's ``agent_type`` field carries the NAME instead, and the type is not
recoverable from that event at all (see the ``agent_identity`` module
docstring's F3 note). PreToolUse on the ``Agent`` tool DOES carry both, in
``tool_input``. A call made without a name starts under its type, and a bare
type cannot be told from a label by its shape, so that call is filed too.

This module is the bridge. :func:`record_dispatch` is called from the PreToolUse
hook while both values are in hand; :func:`lookup_dispatch` is called from the
later SubagentStart / SubagentStop hooks when the event itself cannot say what
was dispatched. Without it a named dispatch runs with **no journaling contract
at all**, and its journal entries are attributed to a label rather than to a
specialist.

Be precise about that absence, because this docstring said the opposite until
2026-09-10 and two rule files repeated it: a registry miss does **not** fall back
to the read-only critic stub. `journaling/contract-inject.py` emits
`[ivy-journal] ERROR no dispatch-registry entry for ...` and injects nothing — no
contract, no stub. A `panther-ivy-plugin:`-prefixed name the gating switch does
not recognise is a *different* branch; it got the critic stub until 2026-09-23
and now gets its own ERROR and no injection too (hook-review ticket 27, R3).
Expect an absence and a lone ERROR line, not a degraded-but-present injection.

Storage is the side-state slot ``DISPATCH_REGISTRY``, one file per name so
parallel dispatches never share a write.

A call is filed under each value its start may carry: the label, when it has
one, and the type itself. An interactive session starts a named call under its
label and a headless one starts it under its type, and a fork starts under
``fork`` whatever its name. A type that holds a colon is filed under no key of
its own. A label cannot hold a colon, so such a value is known to be a type by
its shape, and the store would file it under the name a label with an
underscore in the colon's place gets.

Nothing removes an entry, and it lasts as long as its session's folder. So an
entry says that some dispatch of the session filed the value, not that the
latest one did, and a label spelled exactly like a bare type shares that
type's entry: the later dispatch wins.

A missing or unreadable entry degrades to "type unknown", which is exactly the
behaviour callers had before this module existed.
"""

from __future__ import annotations


def record_dispatch(
    name: str, subagent_type: str, hook_input: dict | None = None
) -> None:
    """Remember what was dispatched, under each value its start may carry. Best-effort.

    The type is filed under the label, when the call has one, and under the
    type itself unless it holds a colon (see the module docstring).

    Args:
        name: The ``Agent(name=...)`` label, or ``""`` for a call without one.
        subagent_type: The ``subagent_type`` of the same call. No-op when empty.
        hook_input: The parsed hook stdin payload, for session resolution.
    """
    if not subagent_type:
        return
    from lib.side_state import DISPATCH_REGISTRY, side_state

    keys = [name] if name else []
    if ":" not in subagent_type and subagent_type != name:
        keys.append(subagent_type)
    store = side_state(hook_input)
    for key in keys:
        store.update(DISPATCH_REGISTRY, lambda _v: subagent_type, key=key)


def lookup_dispatch(name: str, hook_input: dict | None = None) -> str | None:
    """Return the subagent_type recorded for ``name``, or None.

    Args:
        name: The value observed in a SubagentStart / SubagentStop payload: a
            label, or a bare type.
        hook_input: The parsed hook stdin payload, for session resolution.

    Returns:
        The recorded ``subagent_type``, or None when the name is empty, was
        never recorded, or the session cannot be resolved.
    """
    if not name:
        return None
    from lib.side_state import DISPATCH_REGISTRY, side_state

    return side_state(hook_input).read(DISPATCH_REGISTRY, key=name)
