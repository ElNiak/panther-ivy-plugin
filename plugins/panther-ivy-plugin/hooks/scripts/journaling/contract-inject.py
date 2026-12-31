#!/usr/bin/env python3
"""SubagentStart hook: inject the journaling-contract directive into dispatched plugin specialists.

Uses the shared ``lib.hook_utils.agent_identity.resolve_agent`` resolver (as
the two SubagentStop hooks do) instead of reading ``subagent_type``
directly: live SubagentStart payloads carry ``agent_type`` and ``agent_id``,
never ``subagent_type`` (verified 2026-09-04), and matching is done on the
short (unprefixed) name so both the bare and ``panther-ivy-plugin:``-prefixed
spellings inject identically. Before this fix the hook read only
``subagent_type`` and matched only prefixed names, so it never fired on a
real dispatch since the file was written on 2026-04-30.

The ``[ivy-journal]`` line names plugin agents only. A specialist, a critic or
the read-back auditor gets its directive or stub and a line naming it. A start
the hook cannot identify as one of them gets an ``[ivy-journal] ERROR`` line
and nothing injected: a prefixed name off the roster, a value with no
dispatch-registry entry, or a payload with no agent identity. A non-plugin
agent gets no contract and no ``[ivy-journal]`` line, only an ``[ivy-noop]``
line naming its type.

This hook never exits non-zero by design: a missing or malformed contract
degrades gracefully here and relies on the dispatched specialist's mandatory
first-action Read of the contract file for full delivery. Fail-loud on a
missing contract lives in the SessionStart precondition hook
(journaling/contract-check.py), not here.
"""

import sys

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    PLUGIN_PREFIX,
    read_stdin,
    resolve_agent,
    run_hook_main,
)
from lib.style_utils import resolve_plugin_root
from lib.workflow_state import journal_path_template


CONTRACT_REL_PATH = ".claude/rules/journaling-contract.md"
WRITERS_REL_PATH = ".claude/rules/journaling-writers.md"

# The citation and severity rules, for subagents. An output style reaches the
# main conversation and a fork, never another subagent, so the rules the Ivy
# Guided style states would otherwise never reach a specialist or a critic --
# which is where the verdict vocabularies are actually used (style-composition
# map, ticket 05). Inlined rather than named as a file to Read: a directive to
# Read is obeyed only by an agent that chooses to, and the directive plus this
# card stay well under the ~3,000 B that SubagentStart delivers whole.
# Must stay byte-identical to the fenced block in output-styles/ivy-guided.md
# (tests/test_formatting_card_parity.py). Never given to the read-back auditor:
# it carries verdict vocabularies, and the auditor must not judge (contract §6.3).
FORMATTING_CARD = (
    "[ivy-format] Formatting rules for every reply you return:\n"
    "- Cite an RFC section inline as [rfcNNNN:X.Y] with its complete normative quote; "
    "never truncate or paraphrase it.\n"
    "- Report a finding as `ERROR: {file}:{line} -- {message}` or "
    "`WARN: {file}:{line} -- {message}`, with paths relative to protocol-testing/.\n"
    "- Three severity systems exist and never map onto each other:\n"
    "  1. Tool outcome: PASS / FAIL / WARN, for a mechanical tool run.\n"
    "  2. Gate verdict: SOUND / UNSOUND(#NN, reason, file:line) / ABSTAIN, for an "
    "adversarial gate. ABSTAIN means insufficient evidence; it is not a soft pass "
    "and not a WARN.\n"
    "  3. Finding severity: ERROR / WARNING / INFO, for a finding with a file:line "
    "locator."
)


def specialist_directive() -> str:
    """The directive for a specialist: which files of the plugin to Read first, and why.

    Each file is named by its whole path. Claude Code fills in ``${CLAUDE_PLUGIN_ROOT}`` in a
    hook's command and in a skill's text, never in what a hook prints, and an agent that works
    in the user's folder finds no file of the plugin by a relative path.

    Returns:
        The ``additionalContext`` string injected on a specialist dispatch.
    """
    root = resolve_plugin_root()
    return (
        "[ivy-journal] You are a panther-ivy-plugin specialist. Before any "
        "other tool call, Read the journaling contract at "
        f"{root}/{CONTRACT_REL_PATH}. The contract has nine "
        "sections defining your journal-write discipline:\n"
        "  §1 Surface taxonomy — which surfaces write the journal\n"
        "  §2 Per-turn lifecycle decision tree\n"
        "  §3 Event payload schemas (closed list)\n"
        "  §4 Idempotency, plan-mode, concurrency\n"
        "  §5 Terminal-state HARD-GATE — your end-of-turn discipline\n"
        "  §6 Subagent return shapes (your output format)\n"
        "  §7 Hook output prefixes\n"
        "  §8 User-facing terminal-state message format\n"
        "  §9 Failure modes\n"
        "If you will WRITE any event type other than the four the orchestrator owns, also "
        f"Read {root}/{WRITERS_REL_PATH} for the full event registry "
        "and hook-output prefix table.\n"
        "Skipping the Read is a workflow violation: nothing else puts the contract in "
        "your context.\n\n"
        f"{FORMATTING_CARD}"
    )


def critic_stub() -> str:
    return (
        "[ivy-journal] You are a panther-ivy-plugin critic. Return verdicts "
        f"only. Do not write to {journal_path_template()}. A hook "
        "writes gate_verdict after tallying your fan-out per "
        "the journaling contract §6.2.\n\n"
        f"{FORMATTING_CARD}"
    )


def auditor_stub() -> str:
    """The stub for the blind read-back auditor.

    Deliberately unlike both siblings above. It must not say "verdict" --
    the auditor renders what a predicate literally asserts and a human, not
    the auditor, compares that against the requirement. It must also carry
    no file path and no order to ``Read`` one: the auditor holds a
    ``["Read"]`` tool grant (an empty grant was rejected as unsafe, since an
    empty list may collapse to "inherit everything"), and the compensating
    control is that its dispatch hands it nothing to open.
    ``specialist_directive()`` would name a path and demand a Read of it,
    which is why membership in ``SPECIALISTS`` is the wrong fix.

    Returns:
        The ``additionalContext`` string injected on an auditor dispatch.
    """
    return (
        "[ivy-journal] You are a panther-ivy-plugin auditor. Return a "
        "literal rendering, never a judgment. You write nothing to the "
        "journal; the orchestrator records what you return."
    )


def main() -> int:
    data = read_stdin()
    # A start can carry the label of an Agent(name=...) dispatch in place of
    # the specialist type; the resolver reads the type back from the dispatch
    # registry. With no entry the identity stays `unrecorded`, and the
    # `unrecorded` ERROR branch below reports it.
    identity = resolve_agent(data)

    if identity.kind == "specialist":
        emit_hook_output(
            "SubagentStart",
            additional_context=specialist_directive(),
            system_message=(
                f"[ivy-journal] contract directive injected for {identity.short}"
            ),
        )
    elif identity.kind == "critic":
        emit_hook_output(
            "SubagentStart",
            additional_context=critic_stub(),
            system_message=f"[ivy-journal] critic stub injected for {identity.short}",
        )
    elif identity.kind == "auditor":
        emit_hook_output(
            "SubagentStart",
            additional_context=auditor_stub(),
            system_message=f"[ivy-journal] auditor stub injected for {identity.short}",
        )
    elif identity.kind == "unknown" and identity.raw.startswith(PLUGIN_PREFIX):
        # R13 (fix round 2): "unknown" alone is not proof of a plugin
        # prefix -- classify() also reports "unknown" for an unprefixed
        # value with no agent_id (see agent_identity.py). This check still
        # discriminates the two: only the prefixed sub-case is an ERROR; the
        # unprefixed sub-case falls through to the no-op below, matching a
        # genuinely non-plugin unrecognized value.
        #
        # Hook-review ticket 27, R3: this branch used to inject the critic
        # stub as a "fail-safe", which told a mis-named specialist to return
        # verdicts only. Nothing is well-founded to inject for an agent the
        # registry does not know, so it mirrors the Agent(name=...) branch
        # below: an ERROR on the envelope and no context. The roster test
        # (agents/*.md == SPECIALISTS | CRITICS | AUDITORS | META_AGENTS) keeps it
        # unreachable for every real agent file.
        sys.stderr.write(
            f"inject-journaling-contract: unknown panther-ivy-plugin agent "
            f"'{identity.raw}'; contract NOT injected\n"
        )
        emit_hook_output(
            "SubagentStart",
            system_message=(
                f"[ivy-journal] ERROR: unknown panther-ivy-plugin agent "
                f"{identity.raw}; contract NOT injected"
            ),
        )
    elif identity.kind == "unrecorded":
        # The value is off the roster and off the known names, it came with an
        # agent id, and the dispatch registry holds no entry for it. That is
        # all this event shows: the value may be the label of a specialist
        # dispatched by name, which then started without its contract, or a
        # type nothing was recorded for. Nothing is injected, because nothing
        # here says what to inject, and the line must not be silent or it is
        # indistinguishable from an agent the plugin owes nothing.
        # An entry can be missing for a dispatch that did pass the dispatch
        # hook; this line is the report of that, and nothing looks for why.
        sys.stderr.write(
            "inject-journaling-contract: no dispatch-registry entry for "
            f"{identity.field}={identity.raw!r}\n"
        )
        emit_hook_output(
            "SubagentStart",
            system_message=(
                "[ivy-journal] ERROR no dispatch-registry entry for "
                f"{identity.field}={identity.raw!r}; if it is a specialist "
                "dispatched by name, it started without its contract"
            ),
        )
    elif identity.kind == "absent":
        # Neither agent_type nor subagent_type populated. Keys only, never
        # values -- a payload may carry prompt text.
        sys.stderr.write(
            "inject-journaling-contract: no agent identity on SubagentStart; "
            f"payload keys: {sorted(data.keys())}\n"
        )
        emit_hook_output(
            "SubagentStart",
            system_message=(
                "[ivy-journal] ERROR no agent identity on SubagentStart; "
                "contract NOT injected"
            ),
        )
    else:
        # A non-plugin agent, or a bare value with no agent id (`unknown`
        # without the prefix): a genuine no-action, so it takes the filterable
        # marker rather than the ERROR wording above.
        emit_noop(
            "SubagentStart",
            f"no contract to inject for {identity.kind} agent "
            f"({identity.raw or 'unknown'})",
        )

    return 0


if __name__ == "__main__":
    run_hook_main("SubagentStart", main)
