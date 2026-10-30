#!/usr/bin/env python3
"""Keep the prompt a model was given, whole, as a preserved output.

A determination that cites an AI output cites, beside it, the prompt that
produced it. The prompt is the text a hook sees, and no other: the user's
prompt for the turn, which ``UserPromptSubmit`` carries, and the dispatch
prompt of a plugin specialist or critic, which the ``Agent`` call's
``PreToolUse`` carries as ``tool_input.prompt``. The system prompt, the skills
and the rules are not copied, because the plugin's commit reproduces them, and
neither are a dispatch's ``description`` and ``subagent_type``, which never
reach the dispatched model.

Each prompt is kept as UTF-8 under the ``prompt`` sub-kind, named by its
SHA-256 (``lib/workflow_state/preserved.py``), so a writer that later cites it
finds it again by hashing the same bytes. Identical prompts, such as the three
of a gate's fan-out, are one file.

**Home.** The one home whose workflow flag the payload's session owns
(``journal_destination``), and no other: a prompt names no protocol, and a
record is never filed by the workspace's selection or by a path. A session
that owns no flag keeps nothing, and the line says so; that includes the
prompt that starts a workflow, which arrives before its flag is set. A
payload naming no session keeps nothing either.

**Which dispatches.** A specialist's or a critic's, by the agent's roster kind.
The read-back auditor, generic agents and other plugins' agents keep nothing,
and the line names the kind.

Registered on ``UserPromptSubmit`` and on ``PreToolUse`` for ``Agent``. On the
latter it runs beside ``record/agent-dispatch.py``, so a prompt can be kept
for a dispatch that hook then refuses; the file is named by its bytes and is
harmless. A separate script, so the outcome record says which effect ran. It
never denies and never speaks to the model; every exit path emits a line.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.agent_identity import (  # noqa: E402
    called_agent_type,
    classify_type,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import journal_destination  # noqa: E402
from lib.workflow_state.preserved import preserve, store_path  # noqa: E402

_EVENTS = ("UserPromptSubmit", "PreToolUse")
_SUB_KIND = "prompt"
#: The roster kinds whose dispatch prompt is kept.
_KEPT_KINDS = frozenset({"specialist", "critic"})
_MARKER = "[ivy-prompt]"


def _prompt(hook_input: dict, event: str) -> tuple[object, str | None]:
    """The prompt the payload carries, or why this dispatch keeps none.

    Args:
        hook_input: The parsed payload.
        event: The event this run is registered for.

    Returns:
        ``(prompt, None)``, or ``(None, reason)`` for a dispatch whose agent
        is not a specialist or a critic.
    """
    if event == "UserPromptSubmit":
        return hook_input.get("prompt"), None
    tool_input = hook_input.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    identity = classify_type(called_agent_type(tool_input))
    if identity.kind not in _KEPT_KINDS:
        return None, (
            f"{identity.raw} is a {identity.kind} agent; only a "
            "specialist's or a critic's dispatch prompt is kept"
        )
    return tool_input.get("prompt"), None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, choices=_EVENTS)
    event = parser.parse_args().event
    hook_input = read_stdin()

    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop(event, "the hook input names no session — prompt not preserved")
        return 0

    prompt, refusal = _prompt(hook_input, event)
    if refusal is not None:
        emit_noop(event, f"prompt not preserved ({refusal})")
        return 0
    if not isinstance(prompt, str) or not prompt:
        emit_noop(event, "prompt not preserved (the prompt is empty)")
        return 0

    home = journal_destination(None, session_id)
    if home is None:
        emit_noop(event, "prompt not preserved (this session owns no workflow flag)")
        return 0

    pointer = preserve(home, _SUB_KIND, prompt.encode("utf-8"))
    if isinstance(pointer, str):
        emit_hook_output(event, system_message=f"{_MARKER} prompt {pointer}")
        return 0
    path = store_path(home, _SUB_KIND, pointer["digest"])
    emit_hook_output(
        event,
        system_message=(
            f"{_MARKER} recorded 1 prompt ({pointer['size']} B) to {path}"
        ),
    )
    return 0


def _event_from_argv() -> str:
    """Resolve the registered event for the crash guard, before argparse runs.

    Validated against the two registrations so a malformed argv cannot hand
    ``emit_hook_output`` a bad event name from inside the guard.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _EVENTS:
            return arg[8:]
    return "UserPromptSubmit"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
